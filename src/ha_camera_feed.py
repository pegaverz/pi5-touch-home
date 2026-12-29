#!/usr/bin/env python3
"""Pi5 Touch Home – kameraképek háttérszálas letöltése és kicsinyítése (GTK nélkül).

Egy kamerához egyszerre legfeljebb egy kérés fut, és több néző (rács, nagy ablak, későbbi
Kezdőlap-widget) esetén is egyetlen kérés szolgálja ki őket. A kulcs kizárólag a kérés
fejlécében megy; a képadat, a kamera neve, az azonosítója és a címe soha nem kerül lemezre,
gyorstárba vagy naplóba.

A következő körben ugyanez a felület (subscribe / unsubscribe) mögé valódi videóforrás is tehető.
"""
import http.client
import io
import socket
import ssl
import threading
import time

import event_log
import ha_cameras as cams

try:
    from PIL import Image, ImageOps
except Exception:  # pragma: no cover
    Image = ImageOps = None

CHUNK_BYTES = 64 * 1024
LOG_THROTTLE_S = 60.0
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

    Visszaad: (w, h, rgba_bytes, aspect) vagy (None, error_code) alak helyett None hibánál.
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


class _Worker:
    """Egy kamera egyetlen háttérszála és állapota. Több néző is ugyanarra csatlakozik."""

    def __init__(self, hub, entity_id):
        self.hub = hub
        self.entity_id = entity_id
        self.subs = {}                   # consumer_id -> _Sub
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.conn = None
        self.thread = None
        self.frame = None
        self.aspect = cams.ASPECT_DEFAULT
        self.last_ok_wall = None
        self.last_ok_mono = None
        self.live_fresh = False
        self.started_mono = None
        self.error = None
        self.seq = 0
        self.failures = 0
        self.fetched_once = False
        self.fetched_size = (0, 0, "cover")
        self.want_live = False
        self.running = False
        self.gen = 0

    def snapshot(self):
        return {
            "frame": self.frame,
            "aspect": self.aspect,
            "last_ok_wall": self.last_ok_wall,
            "last_ok_mono": self.last_ok_mono,
            "live_fresh": self.live_fresh,
            "started_mono": self.started_mono,
            "error": self.error,
            "mode": "live" if self.want_live else "once",
            "seq": self.seq,
        }

    def desire(self):
        """(want_live, max_w, max_h, scale_mode) a jelenlegi nézők maximuma szerint."""
        if not self.subs:
            return False, 0, 0, "cover"
        live = any(s.mode == "live" for s in self.subs.values())
        mw = max(s.max_w for s in self.subs.values())
        mh = max(s.max_h for s in self.subs.values())
        # Ha bármelyik néző teljes képet (contain) kér, az élesebb arányt adjuk le
        sm = "contain" if any(s.scale_mode == "contain" for s in self.subs.values()) else "cover"
        return live, mw, mh, sm

    def cancel_io(self):
        _abort_conn(self.conn)
        self.conn = None


class CameraFeedHub:
    """Felülettől független kamerakép-központ: kameránként legfeljebb egy élő kérés."""

    def __init__(self, dispatch=None, fetcher=None, decoder=None,
                 poll_interval=cams.POLL_INTERVAL_S, timeout=cams.REQUEST_TIMEOUT_S):
        self._dispatch = dispatch or (lambda fn: fn())
        self._fetcher = fetcher or fetch_proxy_bytes
        self._decoder = decoder or decode_and_scale
        self._poll_interval = float(poll_interval)
        self._timeout = float(timeout)
        self._lock = threading.Lock()
        self._address = ""
        self._token = ""
        self._workers = {}               # entity_id -> _Worker
        self._last_err_log = {}          # err_code -> monotonic timestamp

    def set_credentials(self, address, token):
        """Kapcsolati cím és kulcs frissítése (nem naplózza)."""
        addr = str(address or "")
        tok = str(token or "")
        cancel = []
        with self._lock:
            changed = (addr != self._address or tok != self._token)
            self._address = addr
            self._token = tok
            if changed:
                for w in self._workers.values():
                    if not addr or not tok:
                        w.frame = None
                        w.live_fresh = False
                        w.error = "offline"
                        w.fetched_once = False
                        cancel.append(w)
                    else:
                        w.wake_event.set()
                        cancel.append(w)
        for w in cancel:
            w.cancel_io()
            if not addr or not tok:
                self._notify(w, "status")

    def subscribe(self, entity_id, consumer_id, max_w, max_h, mode="once", scale_mode="cover", cb=None):
        """Feliratkozás egy kamerára. Ha már van friss állókép, azonnal jelzi."""
        if not entity_id:
            return
        notify_now = False
        to_start = None
        with self._lock:
            w = self._workers.get(entity_id)
            if w is None:
                w = self._workers[entity_id] = _Worker(self, entity_id)
            was_live = w.want_live
            w.subs[consumer_id] = _Sub(consumer_id, max_w, max_h, mode, scale_mode, cb)
            live, mw, mh, sm = w.desire()
            w.want_live = live
            if live and not was_live:
                # Amíg lejátszás közben nem jön valóban új kép, nem mutathat „Élő” feliratot
                w.live_fresh = False
                w.started_mono = time.monotonic()
                w.error = None if w.frame is not None else w.error
                w.failures = 0
                notify_now = True
            elif not live and was_live:
                w.live_fresh = False
                w.started_mono = None
                notify_now = True
            need_bigger = (mw > w.fetched_size[0] or mh > w.fetched_size[1]
                           or (sm == "contain" and w.fetched_size[2] == "cover" and w.aspect != cams.ASPECT_DEFAULT))
            need_work = live or not w.fetched_once or need_bigger
            if need_bigger:
                w.fetched_once = False
            if need_work:
                w.stop_event.clear()
                w.wake_event.set()
                if not w.running:
                    w.running = True
                    w.gen += 1
                    to_start = (w, w.gen)
            if w.frame is not None and cb is not None:
                notify_now = True
        if notify_now:
            self._notify(w, "status" if w.frame is None else "frame")
        if to_start is not None:
            worker, gen = to_start
            t = threading.Thread(target=self._run_worker, args=(worker, gen), name="ha-cam", daemon=True)
            worker.thread = t
            t.start()

    def set_mode(self, entity_id, consumer_id, mode, max_w=None, max_h=None, scale_mode=None):
        """Meglévő néző módjának / célméretének cseréje (pl. Lejátszás vagy Megnyitás)."""
        with self._lock:
            w = self._workers.get(entity_id)
            if w is None or consumer_id not in w.subs:
                return
            sub = w.subs[consumer_id]
            cb = sub.cb
            mw = sub.max_w if max_w is None else max_w
            mh = sub.max_h if max_h is None else max_h
            sm = sub.scale_mode if scale_mode is None else scale_mode
        self.subscribe(entity_id, consumer_id, mw, mh, mode=mode, scale_mode=sm, cb=cb)

    def unsubscribe(self, entity_id, consumer_id):
        """Egy néző leiratkozása. Ha ő volt az utolsó, minden kérés és kép felszabadul."""
        drop = None
        with self._lock:
            w = self._workers.get(entity_id)
            if w is None:
                return
            w.subs.pop(consumer_id, None)
            if not w.subs:
                drop = self._workers.pop(entity_id)
                drop.stop_event.set()
                drop.wake_event.set()
                drop.frame = None
                drop.want_live = False
            else:
                was_live = w.want_live
                w.want_live = w.desire()[0]
                if was_live and not w.want_live:
                    w.live_fresh = False
                    w.started_mono = None
                    w.wake_event.set()
        if drop is not None:
            drop.cancel_io()
        else:
            self._notify(w, "status")

    def unsubscribe_consumer(self, consumer_id):
        """Egy néző (pl. a kamerák oldala) összes feliratkozásának leállítása."""
        with self._lock:
            eids = [eid for eid, w in self._workers.items() if consumer_id in w.subs]
        for eid in eids:
            self.unsubscribe(eid, consumer_id)

    def clear_all(self):
        """Azonnali teljes leállítás: nulla kérés, nulla időzítő, nulla kép a memóriában."""
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
            for w in workers:
                w.subs.clear()
                w.stop_event.set()
                w.wake_event.set()
                w.frame = None
                w.want_live = False
        for w in workers:
            w.cancel_io()

    def active_count(self):
        with self._lock:
            return len(self._workers)

    def running_threads(self):
        with self._lock:
            return sum(1 for w in self._workers.values() if w.running)

    def cached_frames(self):
        with self._lock:
            return sum(1 for w in self._workers.values() if w.frame is not None)

    def state_of(self, entity_id):
        with self._lock:
            w = self._workers.get(entity_id)
            return w.snapshot() if w is not None else None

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

    def _notify(self, worker, event):
        with self._lock:
            if worker.stop_event.is_set() or not worker.subs:
                return
            cbs = [s.cb for s in worker.subs.values() if s.cb is not None]
            snap = worker.snapshot()
        if not cbs:
            return
        eid = worker.entity_id

        def deliver():
            for cb in cbs:
                try:
                    cb(eid, event, snap)
                except Exception:
                    pass
        self._dispatch(deliver)

    def _run_worker(self, w, gen):
        try:
            while True:
                with self._lock:
                    if w.stop_event.is_set() or w.gen != gen or not w.subs:
                        return
                    if self._workers.get(w.entity_id) is not w:
                        return
                    live, mw, mh, sm = w.desire()
                    w.want_live = live
                    if not live and w.fetched_once and w.error is None:
                        return
                    addr, tok = self._address, self._token
                    w.wake_event.clear()

                if not addr or not tok:
                    with self._lock:
                        if w.stop_event.is_set() or w.gen != gen:
                            return
                        w.error = "offline"
                        w.live_fresh = False
                        w.failures += 1
                    self._notify(w, "status")
                    w.wake_event.wait(cams.backoff_delay(w.failures))
                    continue

                t0 = time.monotonic()

                def set_conn(conn, worker=w):
                    worker.conn = conn

                raw, err = self._fetcher(
                    addr, w.entity_id, tok,
                    cancel_event=w.stop_event,
                    on_conn=set_conn,
                    timeout=self._timeout,
                    max_bytes=cams.MAX_BYTES,
                )
                if w.stop_event.is_set():
                    del raw
                    return

                if err is None and raw is not None:
                    decoded = self._decoder(raw, mw, mh, mode=sm)
                    del raw
                    if w.stop_event.is_set():
                        del decoded
                        return
                    if decoded is None:
                        err = "decode"
                    else:
                        fw, fh, rgba, aspect = decoded
                        now_wall = time.time()
                        now_mono = time.monotonic()
                        with self._lock:
                            if w.stop_event.is_set() or w.gen != gen:
                                return
                            w.seq += 1
                            w.frame = Frame(fw, fh, rgba, aspect, now_wall, now_mono, w.seq)
                            w.aspect = aspect
                            w.last_ok_wall = now_wall
                            w.last_ok_mono = now_mono
                            w.error = None
                            w.failures = 0
                            w.fetched_once = True
                            w.fetched_size = (mw, mh, sm)
                            live_now = w.desire()[0]
                            w.want_live = live_now
                            if live_now:
                                w.live_fresh = True
                        self._notify(w, "frame")
                        if not live_now:
                            return
                        elapsed = time.monotonic() - t0
                        wait_s = max(0.0, self._poll_interval - elapsed)
                        if wait_s > 0.0:
                            w.wake_event.wait(wait_s)
                        continue

                del raw
                if err == "cancelled" or w.stop_event.is_set():
                    return
                self._log_err(err)
                with self._lock:
                    if w.stop_event.is_set() or w.gen != gen:
                        return
                    w.error = err or "net_err"
                    w.failures += 1
                    if w.last_ok_mono is None or (time.monotonic() - w.last_ok_mono) >= cams.STALE_S:
                        w.live_fresh = False
                    delay = cams.backoff_delay(w.failures)
                self._notify(w, "status")
                w.wake_event.wait(delay)
        finally:
            with self._lock:
                if w.gen == gen:
                    w.running = False
                    w.thread = None
                    w.conn = None
