#!/usr/bin/env python3
"""Pi5 Touch Home – kameraképek háttérszálas, sorba állított letöltése és kicsinyítése (GTK nélkül).

Egyetlen háttérszál ütemezi az összes kamerakérést, így egyszerre legfeljebb egy HTTP-kérés fut
a Home Assistant felé (a H.265-ös kamerák párhuzamos kérésnél hibáznak). Több néző (előre töltés,
rács, nagy ablak, későbbi Kezdőlap-widget) esetén is egyetlen kérés szolgálja ki őket. A kulcs
kizárólag a kérés fejlécében megy; a képadat, a bájt-ujjlenyomat, a kamera neve, azonosítója és
címe soha nem kerül lemezre, gyorstárba vagy naplóba.

A következő körben ugyanez a felület (subscribe / unsubscribe) mögé valódi videóforrás is tehető.
"""
import hashlib
import http.client
import io
import socket
import ssl
import threading
import time
from collections import deque

import event_log
import ha_cameras as cams

try:
    from PIL import Image, ImageOps
except Exception:  # pragma: no cover
    Image = ImageOps = None

CHUNK_BYTES = 64 * 1024
LOG_THROTTLE_S = 60.0
POWERED_OFF_RECHECK_S = 10.0
UNAVAILABLE_TIMEOUT_S = 3.0
_EXIF_ORIENTATION_TAG = 274


class Frame:
    """Egy dekódolt, már megjelenítési méretre kicsinyített állókép (nyers RGBA bájt)."""
    __slots__ = ("width", "height", "rgba", "stride", "aspect", "wall_time", "mono_time", "seq")

    def __init__(self, width, height, rgba, aspect, wall_time, mono_time, seq):
        self.width = width
        self.height = height
        self.rgba = rgba
        self.stride = width * 4
        self.aspect = aspect
        self.wall_time = wall_time
        self.mono_time = mono_time
        self.seq = seq


def decode_and_scale(raw_bytes, max_w, max_h, mode="cover"):
    """Képbájtok dekódolása és azonnali kicsinyítése a látható méretre.

    Visszaad: (w, h, rgba_bytes, aspect) vagy None hibánál.
    A nagy eredeti kép nem marad a memóriában.
    """
    if Image is None or not raw_bytes:
        return None
    buf = io.BytesIO(raw_bytes)
    im = None
    out = None
    try:
        im = Image.open(buf)
        if im.format == "JPEG" and max_w > 0 and max_h > 0:
            im.draft("RGB", (int(max_w), int(max_h)))
        im.load()
        if ImageOps is not None:
            exif = im.getexif()
            if exif and exif.get(_EXIF_ORIENTATION_TAG, 1) != 1:
                trans = ImageOps.exif_transpose(im)
                if trans is not im:
                    im.close()
                    im = trans
        orig_w, orig_h = im.size
        if orig_w <= 0 or orig_h <= 0:
            return None
        aspect = cams.clamp_aspect(orig_w, orig_h)
        tw, th = cams.target_decode_size(orig_w, orig_h, max_w, max_h, mode=mode)
        if (tw, th) != (orig_w, orig_h):
            scaled = im.resize((tw, th), Image.Resampling.BILINEAR)
            im.close()
            im = scaled
        if im.mode != "RGBA":
            conv = im.convert("RGBA")
            im.close()
            im = conv
        out = (im.width, im.height, im.tobytes(), aspect)
    except Exception:
        return None
    finally:
        if im is not None:
            try:
                im.close()
            except Exception:
                pass
        buf.close()
    return out


def _abort_conn(conn):
    """A folyamatban lévő HTTP-kapcsolat azonnali bontása másik szálról is."""
    if conn is None:
        return
    sock = getattr(conn, "sock", None)
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    try:
        conn.close()
    except OSError:
        pass


def fetch_proxy_bytes(address, entity_id, token, cancel_event=None, on_conn=None,
                      timeout=cams.REQUEST_TIMEOUT_S, max_bytes=cams.MAX_BYTES):
    """Egyetlen GET kérés a /api/camera_proxy/<entity_id> végpontra, Bearer fejléccel.

    Átirányítást nem követ (a kulcs ne kerülhessen idegen címre). Visszaad: (bytes, None)
    vagy (None, err_code).
    """
    if cancel_event is not None and cancel_event.is_set():
        return None, "cancelled"
    target = cams.parse_proxy_url(address, entity_id)
    if target is None or not token:
        return None, "bad_addr"
    scheme, host, port, path = target
    deadline = time.monotonic() + max(0.5, float(timeout))
    conn = None
    try:
        if scheme == "https":
            ctx = ssl.create_default_context()
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        if on_conn is not None:
            on_conn(conn)
        if cancel_event is not None and cancel_event.is_set():
            return None, "cancelled"
        conn.request("GET", path, headers={
            "Authorization": f"Bearer {token}",
            "Accept": "image/*",
            "Cache-Control": "no-cache",
            "Connection": "close",
        })
        resp = conn.getresponse()
        if resp.status != 200:
            code = f"http_{resp.status}" if resp.status in (401, 403, 404) else "http_err"
            return None, code
        cl = resp.getheader("Content-Length")
        if cl is not None:
            try:
                if int(cl) > max_bytes:
                    return None, "too_large"
            except ValueError:
                pass
        chunks = []
        total = 0
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return None, "cancelled"
            rem = deadline - time.monotonic()
            if rem <= 0:
                return None, "timeout"
            sock = getattr(conn, "sock", None)
            if sock is not None:
                sock.settimeout(max(0.1, rem))
            part = resp.read(CHUNK_BYTES)
            if not part:
                break
            total += len(part)
            if total > max_bytes:
                return None, "too_large"
            chunks.append(part)
        if total == 0:
            return None, "empty"
        return b"".join(chunks), None
    except TimeoutError:
        return None, "timeout"
    except OSError as e:
        if cancel_event is not None and cancel_event.is_set():
            return None, "cancelled"
        return None, "timeout" if isinstance(e, socket.timeout) else "net_err"
    except http.client.HTTPException:
        if cancel_event is not None and cancel_event.is_set():
            return None, "cancelled"
        return None, "http_err"
    finally:
        if on_conn is not None:
            on_conn(None)
        _abort_conn(conn)


class _Sub:
    __slots__ = ("consumer_id", "max_w", "max_h", "mode", "scale_mode", "cb")

    def __init__(self, consumer_id, max_w, max_h, mode, scale_mode, cb):
        self.consumer_id = consumer_id
        self.max_w = max(1, int(max_w))
        self.max_h = max(1, int(max_h))
        self.mode = "live" if mode == "live" else "once"
        self.scale_mode = "contain" if scale_mode == "contain" else "cover"
        self.cb = cb


class _Entry:
    """Egy kamera állapota. A kéréseket a közös ütemezőszál egyesével indítja."""

    def __init__(self, entity_id, ha_state=""):
        self.entity_id = entity_id
        self.subs = {}                   # consumer_id -> _Sub
        self.frame = None
        self.aspect = cams.ASPECT_DEFAULT
        self.last_ok_wall = None         # az utolsó valóban új (eltérő) kép ideje
        self.last_ok_mono = None
        self.last_fetch_mono = None      # az utolsó sikeres letöltés ideje (30 mp-es frissítéshez)
        self.live_fresh = False
        self.started_mono = None
        self.error = None
        self.seq = 0
        self.failures = 0
        self.once_done = False
        self.once_retries = 0
        self.fetched_size = (0, 0, "cover")
        self.want_live = False
        self.next_due_mono = 0.0
        self.ha_state = str(ha_state or "")
        self.last_raw_hash = None        # csak memóriában (sha256 digest), soha nem naplózva
        self.same_hash_count = 0
        self.same_since_mono = None
        self.confirm_checked = False     # „unavailable” kameránál 1 ismételt ellenőrzés sor végén
        self.powered_off = False         # HA unavailable ÉS két egymás utáni kép bájtra azonos
        self.stale_same = False          # HA elérhető, de lejátszás közben 10 mp-ig azonos a kép
        self.fetching = False

    def snapshot(self):
        return {
            "frame": self.frame,
            "aspect": self.aspect,
            "last_ok_wall": self.last_ok_wall,
            "last_ok_mono": self.last_ok_mono,
            "last_fetch_mono": self.last_fetch_mono,
            "live_fresh": self.live_fresh,
            "started_mono": self.started_mono,
            "error": self.error,
            "mode": "live" if self.want_live else "once",
            "seq": self.seq,
            "powered_off": self.powered_off,
            "stale_same": self.stale_same,
            "fetching": self.fetching,
        }

    def desire(self):
        """(want_live, max_w, max_h, scale_mode) a jelenlegi nézők maximuma szerint."""
        if not self.subs:
            return False, 0, 0, "cover"
        live = any(s.mode == "live" for s in self.subs.values())
        mw = max(s.max_w for s in self.subs.values())
        mh = max(s.max_h for s in self.subs.values())
        sm = "contain" if any(s.scale_mode == "contain" for s in self.subs.values()) else "cover"
        return live, mw, mh, sm

    def clear_media(self):
        self.frame = None
        self.last_raw_hash = None
        self.same_hash_count = 0
        self.same_since_mono = None
        self.confirm_checked = False
        self.powered_off = False
        self.stale_same = False
        self.fetching = False
        self.want_live = False
        self.live_fresh = False
        self.started_mono = None
        self.last_fetch_mono = None
        self.once_done = False
        self.once_retries = 0


class CameraFeedHub:
    """Felülettől független kamerakép-központ: egyszerre legfeljebb egy HTTP-kérés fut."""

    def __init__(self, dispatch=None, fetcher=None, decoder=None,
                 poll_interval=cams.POLL_INTERVAL_S, timeout=cams.REQUEST_TIMEOUT_S,
                 stale_s=cams.STALE_S):
        self._dispatch = dispatch or (lambda fn: fn())
        self._fetcher = fetcher or fetch_proxy_bytes
        self._decoder = decoder or decode_and_scale
        self._poll_interval = float(poll_interval)
        self._timeout = float(timeout)
        self._stale_s = float(stale_s)
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._address = ""
        self._token = ""
        self._ha_states = {}             # entity_id -> HA állapot
        self._entries = {}               # entity_id -> _Entry
        self._once_queue = deque()       # sorba állított egyszeri / előre töltő kérések
        self._live_order = []            # lejátszott kamerák round-robin sorrendben
        self._live_idx = 0
        self._fetching_eid = None
        self._active_cancel = None
        self._active_conn = None
        self._sched_thread = None
        self._sched_running = False
        self._sched_gen = 0
        self._last_err_log = {}          # err_code -> monotonic timestamp

    def set_credentials(self, address, token):
        """Kapcsolati cím és kulcs frissítése (nem naplózza)."""
        addr = str(address or "")
        tok = str(token or "")
        abort_conn = None
        abort_ev = None
        notify_list = []
        with self._cond:
            changed = (addr != self._address or tok != self._token)
            self._address = addr
            self._token = tok
            if changed:
                abort_conn = self._active_conn
                abort_ev = self._active_cancel
                for e in self._entries.values():
                    if not addr or not tok:
                        e.frame = None
                        e.last_raw_hash = None
                        e.same_hash_count = 0
                        e.same_since_mono = None
                        e.powered_off = False
                        e.stale_same = False
                        e.live_fresh = False
                        e.error = "offline"
                        e.once_done = False
                        e.once_retries = 0
                        notify_list.append(e)
                    else:
                        e.next_due_mono = 0.0
                        if not e.want_live and not e.once_done:
                            self._enqueue_once_locked(e.entity_id)
                self._cond.notify_all()
        if abort_ev is not None:
            abort_ev.set()
        if abort_conn is not None:
            _abort_conn(abort_conn)
        for e in notify_list:
            self._notify(e, "status")

    def set_ha_states(self, state_map):
        """A Home Assistant entitásállapotok frissítése (eltűnés és visszatérés észleléséhez)."""
        if not state_map:
            return
        notify_list = []
        abort_ev = None
        abort_conn = None
        start_gen = None
        with self._cond:
            for eid, st in state_map.items():
                s = str(st or "")
                self._ha_states[eid] = s
                e = self._entries.get(eid)
                if e is None or e.ha_state == s:
                    continue
                prev = e.ha_state
                e.ha_state = s
                if s == "unavailable":
                    if (prev and prev != "unavailable") or e.same_hash_count >= 2 or e.error:
                        e.powered_off = True
                        e.live_fresh = False
                        e.stale_same = False
                        if self._fetching_eid == eid:
                            abort_ev = self._active_cancel
                            abort_conn = self._active_conn
                        notify_list.append(e)
                else:
                    if prev == "unavailable" or e.powered_off or (e.error and e.once_done):
                        e.powered_off = False
                        e.error = None
                        e.failures = 0
                        e.confirm_checked = False
                        e.once_done = False
                        e.once_retries = 0
                        e.next_due_mono = 0.0
                        if e.subs:
                            if not e.want_live:
                                self._enqueue_once_locked(eid)
                            start_gen = start_gen or self._ensure_scheduler_locked()
                        notify_list.append(e)
            self._cond.notify_all()
        if abort_ev is not None:
            abort_ev.set()
        if abort_conn is not None:
            _abort_conn(abort_conn)
        for e in notify_list:
            self._notify(e, "status")
        if start_gen is not None:
            t = threading.Thread(target=self._run_scheduler, args=(start_gen,), name="ha-cam-q", daemon=True)
            self._sched_thread = t
            t.start()

    def _enqueue_once_locked(self, eid):
        if eid not in self._once_queue and eid != self._fetching_eid:
            self._once_queue.append(eid)

    def _add_live_locked(self, eid):
        if eid not in self._live_order:
            self._live_order.append(eid)

    def _remove_live_locked(self, eid):
        if eid in self._live_order:
            idx = self._live_order.index(eid)
            self._live_order.remove(eid)
            if idx < self._live_idx:
                self._live_idx -= 1
            if self._live_order:
                self._live_idx %= len(self._live_order)
            else:
                self._live_idx = 0

    def _ensure_scheduler_locked(self):
        if self._sched_running:
            return None
        self._sched_running = True
        self._sched_gen += 1
        return self._sched_gen

    def subscribe(self, entity_id, consumer_id, max_w, max_h, mode="once",
                  scale_mode="cover", cb=None, max_age_s=None, ha_state=None):
        """Feliratkozás egy kamerára. Friss meglévő képnél azonnal jelzi új kérés nélkül."""
        if not entity_id:
            return
        notify_ev = None
        start_gen = None
        now = time.monotonic()
        with self._cond:
            e = self._entries.get(entity_id)
            if e is None:
                st = self._ha_states.get(entity_id, "") if ha_state is None else str(ha_state)
                e = self._entries[entity_id] = _Entry(entity_id, st)
            elif ha_state is not None:
                e.ha_state = str(ha_state)
                self._ha_states[entity_id] = e.ha_state

            was_live = e.want_live
            e.subs[consumer_id] = _Sub(consumer_id, max_w, max_h, mode, scale_mode, cb)
            live, mw, mh, sm = e.desire()
            e.want_live = live

            if live:
                self._add_live_locked(entity_id)
                if not was_live:
                    e.live_fresh = False
                    e.stale_same = False
                    e.started_mono = now
                    e.error = None if e.frame is not None else e.error
                    e.failures = 0
                    e.next_due_mono = 0.0
                    notify_ev = "status"
            elif was_live:
                self._remove_live_locked(entity_id)
                e.live_fresh = False
                e.stale_same = False
                e.started_mono = None
                notify_ev = "status"

            need_bigger = (
                (e.frame is not None or e.once_done)
                and (mw > e.fetched_size[0] or mh > e.fetched_size[1]
                     or (sm == "contain" and e.fetched_size[2] == "cover" and e.aspect != cams.ASPECT_DEFAULT))
            )
            expired = (
                max_age_s is not None
                and e.last_fetch_mono is not None
                and (now - e.last_fetch_mono) >= float(max_age_s)
            )
            if need_bigger or expired:
                e.once_done = False
                e.once_retries = 0
                if expired and e.last_raw_hash is None:
                    e.confirm_checked = False
            if not live and not e.once_done:
                self._enqueue_once_locked(entity_id)
            elif live and need_bigger:
                e.next_due_mono = 0.0

            need_work = live or not e.once_done or entity_id in self._once_queue
            if need_work:
                start_gen = self._ensure_scheduler_locked()
            if e.frame is not None and cb is not None:
                notify_ev = "frame"
            self._cond.notify_all()

        if notify_ev is not None:
            self._notify(e, notify_ev)
        if start_gen is not None:
            t = threading.Thread(target=self._run_scheduler, args=(start_gen,), name="ha-cam-q", daemon=True)
            self._sched_thread = t
            t.start()

    def set_mode(self, entity_id, consumer_id, mode, max_w=None, max_h=None, scale_mode=None, max_age_s=None):
        """Meglévő néző módjának / célméretének cseréje (pl. Lejátszás vagy Megnyitás)."""
        with self._cond:
            e = self._entries.get(entity_id)
            if e is None or consumer_id not in e.subs:
                return
            sub = e.subs[consumer_id]
            cb = sub.cb
            mw = sub.max_w if max_w is None else max_w
            mh = sub.max_h if max_h is None else max_h
            sm = sub.scale_mode if scale_mode is None else scale_mode
        self.subscribe(entity_id, consumer_id, mw, mh, mode=mode, scale_mode=sm, cb=cb, max_age_s=max_age_s)

    def requeue_if_stale(self, entity_ids, max_age_s=cams.PREFETCH_MAX_AGE_S):
        """Azok a kamerák kerülnek újra a sor végére, amelyekről nincs kép vagy régebbi mint `max_age_s`."""
        now = time.monotonic()
        start_gen = None
        with self._cond:
            for eid in entity_ids:
                e = self._entries.get(eid)
                if e is None or not e.subs:
                    continue
                stale = (e.last_fetch_mono is None) or ((now - e.last_fetch_mono) >= float(max_age_s))
                if stale and not e.want_live:
                    e.once_done = False
                    e.once_retries = 0
                    if e.last_raw_hash is None:
                        e.confirm_checked = False
                    self._enqueue_once_locked(eid)
                    start_gen = start_gen or self._ensure_scheduler_locked()
            self._cond.notify_all()
        if start_gen is not None:
            t = threading.Thread(target=self._run_scheduler, args=(start_gen,), name="ha-cam-q", daemon=True)
            self._sched_thread = t
            t.start()

    def unsubscribe(self, entity_id, consumer_id):
        """Egy néző leiratkozása. Ha ő volt az utolsó, minden kérés és kép felszabadul."""
        abort_ev = None
        abort_conn = None
        notify_entry = None
        with self._cond:
            e = self._entries.get(entity_id)
            if e is None:
                return
            e.subs.pop(consumer_id, None)
            if not e.subs:
                self._entries.pop(entity_id, None)
                self._remove_live_locked(entity_id)
                try:
                    self._once_queue.remove(entity_id)
                except ValueError:
                    pass
                e.clear_media()
                if self._fetching_eid == entity_id:
                    abort_ev = self._active_cancel
                    abort_conn = self._active_conn
            else:
                was_live = e.want_live
                e.want_live = e.desire()[0]
                if was_live and not e.want_live:
                    self._remove_live_locked(entity_id)
                    e.live_fresh = False
                    e.stale_same = False
                    e.started_mono = None
                    notify_entry = e
            self._cond.notify_all()
        if abort_ev is not None:
            abort_ev.set()
        if abort_conn is not None:
            _abort_conn(abort_conn)
        if notify_entry is not None:
            self._notify(notify_entry, "status")

    def unsubscribe_consumer(self, consumer_id):
        """Egy néző (pl. a kamerák oldala) összes feliratkozásának leállítása."""
        with self._cond:
            eids = [eid for eid, e in self._entries.items() if consumer_id in e.subs]
        for eid in eids:
            self.unsubscribe(eid, consumer_id)

    def clear_all(self):
        """Azonnali teljes leállítás: nulla kérés, nulla időzítő, nulla kép a memóriában."""
        with self._cond:
            abort_ev = self._active_cancel
            abort_conn = self._active_conn
            self._once_queue.clear()
            self._live_order.clear()
            self._live_idx = 0
            for e in self._entries.values():
                e.subs.clear()
                e.clear_media()
            self._entries.clear()
            self._sched_gen += 1
            self._sched_running = False
            self._cond.notify_all()
        if abort_ev is not None:
            abort_ev.set()
        if abort_conn is not None:
            _abort_conn(abort_conn)

    def active_count(self):
        with self._lock:
            return len(self._entries)

    def running_threads(self):
        with self._lock:
            return 1 if self._sched_running else 0

    def cached_frames(self):
        with self._lock:
            return sum(1 for e in self._entries.values() if e.frame is not None)

    def fetching_id(self):
        with self._lock:
            return self._fetching_eid

    def state_of(self, entity_id):
        with self._lock:
            e = self._entries.get(entity_id)
            return e.snapshot() if e is not None else None

    def _log_err(self, code):
        """Korlátozott naplózás: kamera neve, azonosítója, címe és kulcsa soha nem kerül bele."""
        if not code or code == "cancelled":
            return
        now = time.monotonic()
        with self._lock:
            last = self._last_err_log.get(code, -LOG_THROTTLE_S)
            if now - last < LOG_THROTTLE_S:
                return
            self._last_err_log[code] = now
        event_log.log_event("ha", "camera_fetch_err", "ha_camera_feed", ok=False, err=code)

    def _notify(self, entry, event):
        with self._lock:
            if not entry.subs or self._entries.get(entry.entity_id) is not entry:
                return
            cbs = [s.cb for s in entry.subs.values() if s.cb is not None]
            snap = entry.snapshot()
        if not cbs:
            return
        eid = entry.entity_id

        def deliver():
            for cb in cbs:
                try:
                    cb(eid, event, snap)
                except Exception:
                    pass
        self._dispatch(deliver)

    def _pick_next_locked(self, now):
        """Következő kérés kiválasztása: lejátszott kamerák elsőbbséggel (round-robin), utána a sor."""
        # 1) Lejátszás (live) – elsőbbség, több kameránál körforgással
        if self._live_order:
            n = len(self._live_order)
            for off in range(n):
                idx = (self._live_idx + off) % n
                eid = self._live_order[idx]
                e = self._entries.get(eid)
                if e is None or not e.want_live or not e.subs:
                    continue
                if now >= e.next_due_mono:
                    self._live_idx = (idx + 1) % n
                    return e, True
        # 2) Sorba állított egyszeri / előre töltő kérések: az elérhető kamerák előbbre kerülnek,
        # így egy eltűnt (unavailable) kamera soha nem lassítja a többi állóképét
        deferred = []
        picked = None
        while self._once_queue:
            eid = self._once_queue.popleft()
            e = self._entries.get(eid)
            if e is None or not e.subs or e.want_live or e.once_done:
                continue
            if e.ha_state == "unavailable":
                deferred.append((eid, e))
                continue
            picked = e
            break
        if picked is not None:
            for deid, _de in deferred:
                self._once_queue.append(deid)
            return picked, False
        if deferred:
            for deid, _de in deferred[1:]:
                self._once_queue.append(deid)
            return deferred[0][1], False
        return None, False

    def _wait_time_locked(self, now):
        waits = []
        for eid in self._live_order:
            e = self._entries.get(eid)
            if e is not None and e.want_live and e.subs:
                waits.append(max(0.0, e.next_due_mono - now))
        if not waits:
            return None
        return min(5.0, min(waits))

    def _run_scheduler(self, gen):
        try:
            while True:
                with self._cond:
                    if gen != self._sched_gen or not self._entries:
                        if self._sched_gen == gen:
                            self._sched_running = False
                            self._sched_thread = None
                        return
                    now = time.monotonic()
                    entry, is_live = self._pick_next_locked(now)
                    if entry is None:
                        wait_s = self._wait_time_locked(now)
                        if wait_s is None:
                            if self._sched_gen == gen:
                                self._sched_running = False
                                self._sched_thread = None
                            return
                        if wait_s > 0.0:
                            self._cond.wait(timeout=wait_s)
                        continue
                    addr, tok = self._address, self._token
                    _live, mw, mh, sm = entry.desire()
                    eid = entry.entity_id
                    if not addr or not tok:
                        entry.error = "offline"
                        entry.live_fresh = False
                        entry.failures += 1
                        if is_live:
                            entry.next_due_mono = now + cams.backoff_delay(entry.failures)
                        else:
                            entry.once_done = True
                        notify_offline = entry
                    else:
                        notify_offline = None
                        cancel_ev = threading.Event()
                        self._fetching_eid = eid
                        self._active_cancel = cancel_ev
                        self._active_conn = None
                        entry.fetching = True

                if notify_offline is not None:
                    self._notify(notify_offline, "status")
                    continue

                self._notify(entry, "status")
                t0 = time.monotonic()

                def set_conn(conn, ev=cancel_ev, my_gen=gen):
                    with self._lock:
                        if my_gen == self._sched_gen and self._active_cancel is ev:
                            self._active_conn = conn

                req_timeout = min(self._timeout, UNAVAILABLE_TIMEOUT_S) if entry.ha_state == "unavailable" else self._timeout
                raw, err = self._fetcher(
                    addr, eid, tok,
                    cancel_event=cancel_ev,
                    on_conn=set_conn,
                    timeout=req_timeout,
                    max_bytes=cams.MAX_BYTES,
                )

                now_mono = time.monotonic()
                now_wall = time.time()
                digest = hashlib.sha256(raw).digest() if (err is None and raw is not None) else None
                decoded = None
                if err is None and raw is not None and not cancel_ev.is_set():
                    decoded = self._decoder(raw, mw, mh, mode=sm)
                del raw

                notify_ev = None
                log_err_code = None
                with self._cond:
                    if self._active_cancel is cancel_ev:
                        self._fetching_eid = None
                        self._active_cancel = None
                        self._active_conn = None
                    if gen != self._sched_gen or self._entries.get(eid) is not entry or not entry.subs:
                        del decoded
                        if gen != self._sched_gen:
                            return
                        continue
                    entry.fetching = False
                    if cancel_ev.is_set() or err == "cancelled":
                        del decoded
                        continue

                    if err is None and decoded is None:
                        err = "decode"

                    if err is None and decoded is not None:
                        fw, fh, rgba, aspect = decoded
                        same = (entry.last_raw_hash is not None and digest == entry.last_raw_hash)
                        entry.last_fetch_mono = now_mono
                        entry.failures = 0
                        entry.error = None
                        entry.fetched_size = (mw, mh, sm)
                        entry.aspect = aspect
                        entry.seq += 1
                        entry.frame = Frame(fw, fh, rgba, aspect, now_wall, now_mono, entry.seq)

                        if same:
                            entry.same_hash_count += 1
                            if entry.ha_state == "unavailable":
                                entry.powered_off = True
                                entry.live_fresh = False
                                entry.stale_same = False
                            else:
                                entry.powered_off = False
                                age_same = (now_mono - (entry.same_since_mono if entry.same_since_mono is not None else now_mono))
                                if entry.want_live and age_same >= self._stale_s:
                                    entry.stale_same = True
                                    entry.live_fresh = False
                                else:
                                    entry.stale_same = False
                                    entry.live_fresh = entry.want_live
                        else:
                            entry.last_raw_hash = digest
                            entry.same_hash_count = 1
                            entry.same_since_mono = now_mono
                            entry.powered_off = False
                            entry.stale_same = False
                            entry.last_ok_wall = now_wall
                            entry.last_ok_mono = now_mono
                            entry.live_fresh = entry.want_live

                        if entry.want_live:
                            entry.once_done = True
                            entry.once_retries = 0
                            if entry.powered_off:
                                entry.next_due_mono = now_mono + POWERED_OFF_RECHECK_S
                            else:
                                entry.next_due_mono = t0 + self._poll_interval
                        elif entry.ha_state == "unavailable" and entry.same_hash_count == 1 and not entry.confirm_checked:
                            # HA „unavailable”-t mond: még egy ellenőrzés a sor végén, hogy valóban áll-e a kép
                            entry.confirm_checked = True
                            entry.once_done = False
                            self._enqueue_once_locked(eid)
                        else:
                            entry.once_done = True
                            entry.once_retries = 0
                        notify_ev = "frame"
                    else:
                        del decoded
                        log_err_code = err
                        entry.error = err or "net_err"
                        entry.failures += 1
                        if entry.last_ok_mono is None or (now_mono - entry.last_ok_mono) >= self._stale_s:
                            entry.live_fresh = False
                        if entry.want_live:
                            if entry.ha_state == "unavailable":
                                entry.powered_off = True
                            entry.next_due_mono = now_mono + cams.backoff_delay(entry.failures)
                        elif entry.ha_state == "unavailable":
                            # Elérhetetlen kamera hibája: azonnal „Nem elérhető”, nem lassítja a sort
                            entry.powered_off = True
                            entry.once_done = True
                        elif entry.once_retries < 1:
                            # Hibánál a sor végére kerül, és még egyszer próbálja
                            entry.once_retries += 1
                            entry.once_done = False
                            self._enqueue_once_locked(eid)
                        else:
                            entry.once_done = True
                        notify_ev = "status"

                if log_err_code is not None:
                    self._log_err(log_err_code)
                if notify_ev is not None:
                    self._notify(entry, notify_ev)
        finally:
            with self._cond:
                if self._sched_gen == gen:
                    self._sched_running = False
                    self._sched_thread = None
                    self._fetching_eid = None
                    self._active_cancel = None
                    self._active_conn = None
