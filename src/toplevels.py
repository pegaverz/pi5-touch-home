#!/usr/bin/env python3
"""Pi5 Touch Home – Wayland ablaklista és ablakvezérlés (zwlr_foreign_toplevel_manager_v1).

GTK nélkül importálható. Kezeli az ablakok listázását, előtérbe hozását
(activate) és bezárását (close), valamint a valósidejű eseményfigyelést 0%
üresjárati CPU-terheléssel. Teszteléshez PTH_TEST_TOPLEVELS és PTH_WLRCTL is
támogatott.
"""
import array
import errno
import json
import mmap
import os
import socket
import struct
import subprocess
import time

LAUNCHER_APP_ID = "io.pi5touchhome.Launcher"
# A szélső, láthatatlan érintéselnyelő csíkok szélessége (a kijelző szélességének része): a Chromium saját
# húzós lépése nem látja a szélről indított mozdulatot, a közvetlenül a kijelzőt olvasó lisgd viszont igen
EDGE_GUARD_SHARE = 1 / 64
IGNORED_TITLES = {"Kezdőképernyő", "Appváltó", "Gyorsbeállítások"}

STATE_MAXIMIZED = 0
STATE_MINIMIZED = 1
STATE_ACTIVATED = 2
STATE_FULLSCREEN = 3

# A rejtett billentyűparancsok (rc.xml, display.py): logo + ctrl + alt + betű
KEY_MODS = (["-M", "logo", "-M", "ctrl", "-M", "alt"], ["-m", "alt", "-m", "ctrl", "-m", "logo"])

ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")


def is_ignored_window(app_id, title=""):
    """Igaz, ha az ablak a saját Launcher / Appváltó (nem jelenik meg az ablaklistában)."""
    aid = str(app_id or "").strip().lower()
    ttl = str(title or "").strip()
    if aid == LAUNCHER_APP_ID.lower():
        return True
    if not aid and ttl in IGNORED_TITLES:
        return True
    return False


def is_browser_app_id(app_id):
    """Chromium-ablak vagy webapp: ezekben a szélről húzás a Chromium saját vissza / előre lépése."""
    aid = str(app_id or "").strip().lower()
    return aid.startswith(("chromium", "chrome-", "google-chrome"))


def edge_guard_width(sw):
    return max(8, round(int(sw) * EDGE_GUARD_SHARE))


def is_android_app_id(app_id):
    aid = str(app_id or "").strip().lower()
    return aid == "waydroid" or aid.startswith("waydroid.")


def sort_windows(windows):
    """Aktív elöl, majd nem minimalizáltak, végül minimalizáltak (eredeti sorrenddel)."""
    return sorted(
        list(windows),
        key=lambda w: (
            0 if w.get("active") else 1,
            1 if w.get("minimized") else 0,
        ),
    )


def window_key(w):
    """Stabil azonosító egy toplevel dict-hez (id vagy app_id)."""
    if not w:
        return None
    wid = w.get("id")
    if wid is not None:
        return ("id", wid)
    aid = str(w.get("app_id") or "").strip().lower()
    return ("aid", aid) if aid else None


def front_window(windows, last_key=None):
    """A legfelső látható app-ablak: (ablak, kulcs) vagy (None, None).

    Az aktív ablak az első. Fókusz nélkül (alsó sáv, buborék, a Kezdőlap újraindulása) a legutóbb
    legfelső marad az, ha még látszik; különben a lista első látható ablaka. Az Android-fejléc és
    az alsó sáv Bezárás gombja is ezt követi.
    """
    visible = [
        w for w in (windows or ())
        if not is_ignored_window(w.get("app_id"), w.get("title")) and not w.get("minimized")
    ]
    if not visible:
        return None, None
    top = next((w for w in visible if w.get("active")), None)
    if top is None and last_key is not None:
        top = next((w for w in visible if window_key(w) == last_key), None)
    if top is None:
        top = visible[0]
    return top, window_key(top)


def fills_screen(win):
    """Az egész helyet elfoglalja: teljes méretű, teljes képernyős vagy Android."""
    return bool(win.get("maximized") or win.get("fullscreen") or is_android_app_id(win.get("app_id")))


def seen_beside(windows, win):
    """Az elöl lévő `win` mellett (vagy mögött) látszó többi ablak; üres, ha `win` az egész helyet elfoglalja."""
    if not win or fills_screen(win):
        return []
    key = window_key(win)
    return [w for w in windows or () if not w.get("minimized") and window_key(w) != key
            and not is_ignored_window(w.get("app_id"), w.get("title"))]


def is_seen(windows, win):
    """Látszik-e `win`: ő van elöl, vagy az elöl lévő nem teljes méretű ablak mellett áll."""
    front, key = front_window(windows)
    if front is None or not win or win.get("minimized"):
        return False
    return window_key(win) == key or window_key(win) in [window_key(w) for w in seen_beside(windows, front)]


def has_visible_app_window(windows):
    """Igaz, ha látszik bezárható app-ablak (fókusz nélkül is)."""
    return front_window(windows)[0] is not None


def is_home_visible(launcher_state, windows):
    """Igaz, ha a Kezdőlap látszik (a Launcher a home lapon van, nincs nyitott Appváltó,
    és nincs nem-minimalizált külső ablak előtte)."""
    st = launcher_state or {}
    if st.get("page", "home") != "home":
        return False
    if st.get("switcher_open"):
        return False
    for w in windows or ():
        if is_ignored_window(w.get("app_id"), w.get("title")):
            continue
        if not w.get("minimized"):
            return False
    return True


def parse_demo_windows(raw):
    """Teszt ablaklista feldolgozása (JSON lista vagy `app_id:title[:flags]` sorok)."""
    if not raw:
        return []
    txt = str(raw).strip()
    if txt.startswith("["):
        try:
            items = json.loads(txt)
            out = []
            for idx, it in enumerate(items):
                if not isinstance(it, dict):
                    continue
                out.append({
                    "id": int(it.get("id", idx + 1)),
                    "identifier": str(it.get("identifier") or ""),
                    "app_id": str(it.get("app_id") or ""),
                    "title": str(it.get("title") or ""),
                    "active": bool(it.get("active", False)),
                    "minimized": bool(it.get("minimized", False)),
                    "maximized": bool(it.get("maximized", False)),
                    "fullscreen": bool(it.get("fullscreen", False)),
                })
            return out
        except ValueError:
            return []
    out = []
    for idx, line in enumerate(txt.splitlines(), 1):
        s = line.strip()
        if not s:
            continue
        parts = s.split("|")
        if len(parts) >= 2:
            aid, ttl = parts[0].strip(), parts[1].strip()
            flags = {f.strip().lower() for f in (parts[2].split(",") if len(parts) > 2 else ())}
        elif ":" in s:
            aid, ttl = (p.strip() for p in s.split(":", 1))
            flags = set()
        else:
            aid, ttl, flags = s, "", set()
        out.append({
            "id": idx,
            "app_id": aid,
            "title": ttl,
            "active": "active" in flags,
            "minimized": "minimized" in flags,
            "maximized": "maximized" in flags,
            "fullscreen": "fullscreen" in flags,
        })
    return out


def _pack_str(text):
    b = str(text or "").encode("utf-8") + b"\x00"
    pad = (4 - (len(b) % 4)) % 4
    return struct.pack("<I", len(b)) + b + (b"\x00" * pad)


def _unpack_str(buf, off):
    if off + 4 > len(buf):
        return "", len(buf)
    ln = struct.unpack_from("<I", buf, off)[0]
    end = off + 4 + ((ln + 3) & ~3)
    if ln == 0 or off + 4 + ln > len(buf):
        return "", min(end, len(buf))
    val = buf[off + 4:off + 4 + ln - 1].decode("utf-8", "replace")
    return val, min(end, len(buf))


def _wl_msg(oid, op, payload=b""):
    return struct.pack("<II", oid, ((8 + len(payload)) << 16) | op) + payload


def ui_pipe():
    """A futó felület csöve (`window_motion.py`): soronként egy kérés, várakozás és válasz nélkül."""
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "pi5-touch-home", "window-size")


def ask_ui(line):
    """Kérés a futó felületnek; hamis, ha az nem fut: akkor a hívó maga, azonnal vált."""
    path = ui_pipe()
    try:
        with open(path + ".pid", encoding="ascii") as f:
            os.kill(int(f.read()), 0)
        fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
    except (OSError, ValueError, AttributeError):
        return False
    try:
        os.write(fd, line.encode() + b"\n")
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def stable_ref(win):
    """Kapcsolatokon átívelő, stabil ablak-hivatkozás (ext-foreign-toplevel identifier + metaadatok)."""
    if not isinstance(win, dict):
        return {"identifier": "", "app_id": "", "title": ""}
    return {
        "identifier": str(win.get("identifier") or "").strip(),
        "app_id": str(win.get("app_id") or "").strip(),
        "title": str(win.get("title") or "").strip(),
    }


def ref_matches_window(ref, win, strict_identifier=True):
    """Igaz, ha `win` (ablak-dict) megfelel a `ref` stabil hivatkozásnak.

    Ha `ref` tartalmaz `identifier`-t: kizárólag pontos `identifier` egyezés (és ha adott,
    kis-/nagybetű-független `app_id` egyezés) érvényes, így két azonos appú ablak (pl. két
    Chromium) sosem keveredik össze.
    """
    if not isinstance(ref, dict) or not isinstance(win, dict):
        return False
    r_id = str(ref.get("identifier") or "").strip()
    r_aid = str(ref.get("app_id") or "").strip().lower()
    r_ttl = str(ref.get("title") or "").strip()
    w_id = str(win.get("identifier") or "").strip()
    w_aid = str(win.get("app_id") or "").strip().lower()
    w_ttl = str(win.get("title") or "").strip()
    if r_id:
        if w_id:
            if w_id != r_id:
                return False
            if r_aid and w_aid and r_aid != w_aid:
                return False
            return True
        if strict_identifier:
            return False
    if not r_aid:
        return False
    if w_aid != r_aid:
        return False
    if r_ttl and w_ttl != r_ttl:
        return False
    return True


def correlate_ext_identifiers(wlr_ordered, ext_ordered, sticky=None):
    """Összerendeli a `zwlr` ablakokat az `ext_foreign_toplevel_list_v1` stabil `identifier`-eivel.

    `sticky`: opcionális `{wlr_hid: ext_identifier}` dict, amely megőrzi a korábbi biztos
    párosításokat (pl. ha az egyik Chromium-ablak címe megváltozik vagy bezárul).
    Visszaadja a `{wlr_hid: ext_identifier}` leképezést.
    """
    mapping = {}
    live_ext_by_ident = {}
    for eh in ext_ordered or ():
        ident = str(eh.get("identifier") or "").strip()
        if not ident:
            continue
        live_ext_by_ident[ident] = eh
    if not live_ext_by_ident:
        return mapping

    used_wlr = set()
    used_ext = set()

    # 1. Meglévő ragadós párok megőrzése, amíg mindkét handle él és az app_id egyezik
    if isinstance(sticky, dict):
        for wh in wlr_ordered or ():
            hid = wh.get("id")
            if hid is None:
                continue
            prev_ident = str(sticky.get(hid) or "").strip()
            if not prev_ident or prev_ident in used_ext or prev_ident not in live_ext_by_ident:
                continue
            eh = live_ext_by_ident[prev_ident]
            w_aid = str(wh.get("app_id") or "").strip().lower()
            e_aid = str(eh.get("app_id") or "").strip().lower()
            if not w_aid or not e_aid or w_aid == e_aid:
                mapping[hid] = prev_ident
                used_wlr.add(hid)
                used_ext.add(prev_ident)

    rem_wlr = [wh for wh in (wlr_ordered or ()) if wh.get("id") not in used_wlr and wh.get("id") is not None]
    rem_ext = [
        eh for eh in (ext_ordered or ())
        if str(eh.get("identifier") or "").strip() and str(eh.get("identifier") or "").strip() not in used_ext
    ]

    # 2. Pontos (app_id, title) csoportos párosítás létrehozási sorrendben
    w_groups = {}
    for wh in rem_wlr:
        key = (str(wh.get("app_id") or "").strip().lower(), str(wh.get("title") or "").strip())
        w_groups.setdefault(key, []).append(wh)
    e_groups = {}
    for eh in rem_ext:
        key = (str(eh.get("app_id") or "").strip().lower(), str(eh.get("title") or "").strip())
        e_groups.setdefault(key, []).append(eh)
    for key, w_list in w_groups.items():
        e_list = e_groups.get(key)
        if not e_list:
            continue
        for wh, eh in zip(w_list, e_list, strict=False):
            hid = wh["id"]
            ident = str(eh["identifier"]).strip()
            mapping[hid] = ident
            used_wlr.add(hid)
            used_ext.add(ident)

    # 3. Maradék app_id szerinti sorrendi párosítás (pl. aszinkron címfrissítés közben)
    rem_wlr2 = [wh for wh in rem_wlr if wh["id"] not in used_wlr]
    rem_ext2 = [eh for eh in rem_ext if str(eh["identifier"]).strip() not in used_ext]
    w_by_aid = {}
    for wh in rem_wlr2:
        w_by_aid.setdefault(str(wh.get("app_id") or "").strip().lower(), []).append(wh)
    e_by_aid = {}
    for eh in rem_ext2:
        e_by_aid.setdefault(str(eh.get("app_id") or "").strip().lower(), []).append(eh)
    for aid_key, w_list in w_by_aid.items():
        if not aid_key:
            continue
        e_list = e_by_aid.get(aid_key)
        if not e_list:
            continue
        for wh, eh in zip(w_list, e_list, strict=False):
            hid = wh["id"]
            ident = str(eh["identifier"]).strip()
            mapping[hid] = ident
            used_wlr.add(hid)
            used_ext.add(ident)

    return mapping


def find_handle_by_ref(cli, ref, strict_identifier=True):
    """Megkeresi egy `WaylandToplevelClient` SAJÁT handle ID-ját stabil `ref` alapján."""
    if not isinstance(ref, dict) or cli is None:
        return None
    r_id = str(ref.get("identifier") or "").strip()
    r_aid = str(ref.get("app_id") or "").strip().lower()
    r_ttl = str(ref.get("title") or "").strip()
    if r_id:
        for hid, h in cli.handles.items():
            if not h.get("ready"):
                continue
            if is_ignored_window(h.get("app_id"), h.get("title")):
                continue
            if str(h.get("identifier") or "").strip() == r_id:
                haid = str(h.get("app_id") or "").strip().lower()
                if r_aid and haid and haid != r_aid:
                    continue
                return hid
        if strict_identifier:
            return None
    if not r_aid:
        return None
    # identifier nélkül: pontos (app_id, title), csak ha egyértelmű, különben az aktív/látható
    exact = []
    same_aid = []
    for hid, h in cli.handles.items():
        if not h.get("ready"):
            continue
        haid = str(h.get("app_id") or "").strip().lower()
        if is_ignored_window(haid, h.get("title")):
            continue
        if haid == r_aid:
            same_aid.append((hid, h))
            if r_ttl and str(h.get("title") or "").strip() == r_ttl:
                exact.append((hid, h))
    if len(exact) == 1:
        return exact[0][0]
    if len(exact) > 1:
        for hid, h in exact:
            if h.get("active") and not h.get("minimized"):
                return hid
        return exact[0][0]
    if len(same_aid) == 1:
        return same_aid[0][0]
    return None


class WaylandToplevelClient:
    """Minimális Wayland zwlr_foreign_toplevel_manager_v1 (+ ext_foreign_toplevel_list_v1) kliens."""

    def __init__(self, socket_path=None):
        if socket_path is None:
            rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
            wdisp = os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
            socket_path = wdisp if os.path.isabs(wdisp) else os.path.join(rdir, wdisp)
        self.socket_path = socket_path
        self.sock = None
        self._buf = bytearray()
        self._next_id = 2
        self._mgr_id = None
        self._ext_list_id = None
        self._seat_id = None
        self._pending_syncs = set()
        self._sync_done = set()
        self._send_buf = bytearray()
        self.handles = {}
        self._order = []
        self._ext_handles = {}
        self._ext_order = []
        self._hid_to_ext = {}
        self.finished = False

    def connect(self, timeout=2.0):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(self.socket_path)
        reg_id = self._alloc_id()
        sync1 = self._alloc_sync()
        self.sock.sendall(
            _wl_msg(1, 1, struct.pack("<I", reg_id))
            + _wl_msg(1, 0, struct.pack("<I", sync1))
        )
        self._wait_sync(sync1, reg_id=reg_id, timeout=timeout)
        if self._mgr_id or self._ext_list_id:
            sync2 = self._alloc_sync()
            self.sock.sendall(_wl_msg(1, 0, struct.pack("<I", sync2)))
            self._wait_sync(sync2, reg_id=reg_id, timeout=timeout)
            self._correlate_ext()

    def close_conn(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def _alloc_id(self):
        oid = self._next_id
        self._next_id += 1
        return oid

    def _alloc_sync(self):
        sync_id = self._alloc_id()
        self._pending_syncs.add(sync_id)
        return sync_id

    def _flush_send_buf(self):
        if not self._send_buf or self.sock is None:
            return
        try:
            while self._send_buf:
                sent = self.sock.send(self._send_buf)
                if sent <= 0:
                    break
                del self._send_buf[:sent]
        except BlockingIOError:
            pass
        except OSError as e:
            if e.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                self._send_buf.clear()
                self.finished = True

    def _queue_or_send(self, data):
        if not data or self.sock is None:
            return
        self._send_buf.extend(data)
        self._flush_send_buf()

    def _wait_sync(self, sync_id, reg_id=None, timeout=2.0):
        deadline = time.monotonic() + timeout
        try:
            while sync_id not in self._sync_done:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                self.sock.settimeout(rem)
                try:
                    chunk = self.sock.recv(8192)
                except socket.timeout:
                    break
                if not chunk:
                    self.finished = True
                    break
                self._buf.extend(chunk)
                self._process_buf(reg_id=reg_id)
        finally:
            self._sync_done.discard(sync_id)
            self._pending_syncs.discard(sync_id)

    def pump_nonblocking(self):
        """Beolvassa a beérkezett Wayland eseményeket. Visszaadja, változott-e valami."""
        changed = False
        self.sock.setblocking(False)
        try:
            while True:
                try:
                    chunk = self.sock.recv(16384)
                except BlockingIOError:
                    break
                except OSError as e:
                    if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                        break
                    self.finished = True
                    return True
                if not chunk:
                    self.finished = True
                    return True
                self._buf.extend(chunk)
                changed |= self._process_buf()
            self._flush_send_buf()
        finally:
            try:
                self.sock.setblocking(True)
            except OSError:
                pass
        return changed

    def _process_buf(self, reg_id=None):
        changed = False
        buf = self._buf
        i = 0
        while i + 8 <= len(buf):
            oid, sop = struct.unpack_from("<II", buf, i)
            sz, op = sop >> 16, sop & 0xFFFF
            if sz < 8 or i + sz > len(buf):
                break
            end = i + sz
            if oid == 1 and op == 1:
                pass  # wl_display::delete_id
            elif reg_id is not None and oid == reg_id and op == 0 and i + 12 <= end:
                name = struct.unpack_from("<I", buf, i + 8)[0]
                iface, off = _unpack_str(buf, i + 12)
                ver = struct.unpack_from("<I", buf, off)[0] if off + 4 <= end else 1
                if iface == "zwlr_foreign_toplevel_manager_v1" and self._mgr_id is None:
                    self._mgr_id = self._alloc_id()
                    self.sock.sendall(
                        _wl_msg(
                            reg_id,
                            0,
                            struct.pack("<I", name)
                            + _pack_str(iface)
                            + struct.pack("<II", min(ver, 3), self._mgr_id),
                        )
                    )
                elif iface == "ext_foreign_toplevel_list_v1" and self._ext_list_id is None:
                    self._ext_list_id = self._alloc_id()
                    self.sock.sendall(
                        _wl_msg(
                            reg_id,
                            0,
                            struct.pack("<I", name)
                            + _pack_str(iface)
                            + struct.pack("<II", min(ver, 1), self._ext_list_id),
                        )
                    )
                elif iface == "wl_seat" and self._seat_id is None:
                    self._seat_id = self._alloc_id()
                    self.sock.sendall(
                        _wl_msg(
                            reg_id,
                            0,
                            struct.pack("<I", name)
                            + _pack_str(iface)
                            + struct.pack("<II", min(ver, 5), self._seat_id),
                        )
                    )
            elif oid in self._pending_syncs and op == 0 and sz == 12:
                # wl_callback::done(serial) – csak az általunk kiküldött sync ID-kra
                self._pending_syncs.discard(oid)
                self._sync_done.add(oid)
            elif self._mgr_id is not None and oid == self._mgr_id:
                if op == 0 and i + 12 <= end:
                    hid = struct.unpack_from("<I", buf, i + 8)[0]
                    self.handles[hid] = {
                        "id": hid,
                        "identifier": "",
                        "app_id": "",
                        "title": "",
                        "maximized": False,
                        "minimized": False,
                        "active": False,
                        "fullscreen": False,
                        "parent": None,
                        "ready": False,
                    }
                    self._order.append(hid)
                elif op == 1:
                    self.finished = True
                    changed = True
            elif self._ext_list_id is not None and oid == self._ext_list_id:
                if op == 0 and i + 12 <= end:
                    eid = struct.unpack_from("<I", buf, i + 8)[0]
                    self._ext_handles[eid] = {
                        "id": eid,
                        "identifier": "",
                        "app_id": "",
                        "title": "",
                        "ready": False,
                    }
                    self._ext_order.append(eid)
            elif oid in self._ext_handles:
                eh = self._ext_handles[oid]
                if op == 0:
                    self._ext_handles.pop(oid, None)
                    if oid in self._ext_order:
                        self._ext_order.remove(oid)
                    self._queue_or_send(_wl_msg(oid, 0))  # destroy
                    changed = True
                elif op == 1:
                    eh["ready"] = True
                    changed = True
                elif op == 2:
                    eh["title"], _ = _unpack_str(buf, i + 8)
                elif op == 3:
                    eh["app_id"], _ = _unpack_str(buf, i + 8)
                elif op == 4:
                    eh["identifier"], _ = _unpack_str(buf, i + 8)
                    changed = True
            elif oid in self.handles:
                h = self.handles[oid]
                if op == 0:
                    h["title"], _ = _unpack_str(buf, i + 8)
                elif op == 1:
                    h["app_id"], _ = _unpack_str(buf, i + 8)
                elif op == 4 and i + 12 <= end:
                    alen = struct.unpack_from("<I", buf, i + 8)[0]
                    cnt = min(alen // 4, (end - (i + 12)) // 4)
                    states = set(struct.unpack_from(f"<{cnt}I", buf, i + 12))
                    h["maximized"] = STATE_MAXIMIZED in states
                    h["minimized"] = STATE_MINIMIZED in states
                    h["active"] = STATE_ACTIVATED in states
                    h["fullscreen"] = STATE_FULLSCREEN in states
                elif op == 5:
                    h["ready"] = True
                    changed = True
                elif op == 6:
                    self.handles.pop(oid, None)
                    self._hid_to_ext.pop(oid, None)
                    if oid in self._order:
                        self._order.remove(oid)
                    self._queue_or_send(_wl_msg(oid, 7))  # destroy (nem blokkoló pufferrel)
                    changed = True
                elif op == 7 and i + 12 <= end:
                    # zwlr_foreign_toplevel_handle_v1::parent (v1+): nullable object id
                    parent_id = struct.unpack_from("<I", buf, i + 8)[0]
                    h["parent"] = parent_id if parent_id else None
            i = end
        if i:
            del buf[:i]
        if changed:
            self._correlate_ext()
        return changed

    def _correlate_ext(self):
        if not self._ext_handles:
            return
        wlr_ordered = [
            self.handles[hid] for hid in self._order
            if hid in self.handles and self.handles[hid].get("ready")
            and not is_ignored_window(self.handles[hid].get("app_id"), self.handles[hid].get("title"))
        ]
        ext_ordered = [
            self._ext_handles[eid] for eid in self._ext_order
            if eid in self._ext_handles and self._ext_handles[eid].get("identifier")
            and not is_ignored_window(self._ext_handles[eid].get("app_id"), self._ext_handles[eid].get("title"))
        ]
        mapping = correlate_ext_identifiers(wlr_ordered, ext_ordered, sticky=self._hid_to_ext)
        self._hid_to_ext = dict(mapping)
        for hid, h in self.handles.items():
            h["identifier"] = mapping.get(hid, "")

    def snapshot(self):
        """A jelenlegi, kész ablakok listája (a Launchert kiszűrve)."""
        self._correlate_ext()
        out = []
        for seq, hid in enumerate(self._order):
            h = self.handles.get(hid)
            if not h or not h.get("ready"):
                continue
            if is_ignored_window(h.get("app_id"), h.get("title")):
                continue
            out.append(dict(h, seq=seq))     # seq: létrehozási sorrend (nagyobb = újabb ablak)
        return sort_windows(out)

    def activate(self, handle_id, timeout=1.0):
        if handle_id not in self.handles or self._seat_id is None:
            return False
        h = self.handles[handle_id]
        pkt = b""
        if h.get("minimized"):
            pkt += _wl_msg(handle_id, 3)  # unset_minimized
        pkt += _wl_msg(handle_id, 4, struct.pack("<I", self._seat_id))  # activate
        sync = self._alloc_sync()
        pkt += _wl_msg(1, 0, struct.pack("<I", sync))
        self.sock.sendall(pkt)
        self._wait_sync(sync, timeout=timeout)
        return True

    def set_fullscreen(self, handle_id, on=True, timeout=1.0):
        """Valódi (kompozitor-szintű) teljes képernyő be / ki: a labwc ilyenkor a fejlécet és
        az alsó sávot is elrejti. zwlr_foreign_toplevel_handle_v1 v2+: set_fullscreen(8)
        (kimenet nélkül = az ablak saját kimenete) / unset_fullscreen(9)."""
        if handle_id not in self.handles:
            return False
        if on:
            pkt = _wl_msg(handle_id, 8, struct.pack("<I", 0))
        else:
            pkt = _wl_msg(handle_id, 9)
        sync = self._alloc_sync()
        self.sock.sendall(pkt + _wl_msg(1, 0, struct.pack("<I", sync)))
        self._wait_sync(sync, timeout=timeout)
        return True

    def minimize(self, handle_id, timeout=1.0):
        """Lerakja (minimalizálja) az ablakot: zwlr_foreign_toplevel_handle_v1::set_minimized(2)."""
        if handle_id not in self.handles:
            return False
        sync = self._alloc_sync()
        self.sock.sendall(_wl_msg(handle_id, 2) + _wl_msg(1, 0, struct.pack("<I", sync)))
        self._wait_sync(sync, timeout=timeout)
        return True

    def set_maximized(self, handle_id, on=True, timeout=1.0):
        """Teljes méret be / ki: zwlr_foreign_toplevel_handle_v1::set_maximized(0) / unset_maximized(1)."""
        if handle_id not in self.handles:
            return False
        op = 0 if on else 1
        sync = self._alloc_sync()
        self.sock.sendall(_wl_msg(handle_id, op) + _wl_msg(1, 0, struct.pack("<I", sync)))
        self._wait_sync(sync, timeout=timeout)
        return True

    def close_surface(self, handle_id, timeout=1.0):
        """Bezáráskérés magának az ablaknak. Androidnál csak halott felületre: élő, utolsó app
        ablakánál a Waydroid grafikája összeomolhat (azt a close_handle az Androidon át zárja be)."""
        if handle_id not in self.handles:
            return False
        sync = self._alloc_sync()
        self.sock.sendall(_wl_msg(handle_id, 5) + _wl_msg(1, 0, struct.pack("<I", sync)))
        self._wait_sync(sync, timeout=timeout)
        return True

    def close_handle(self, handle_id, timeout=1.0):
        if handle_id not in self.handles:
            return False
        h = self.handles[handle_id]
        aid = str(h.get("app_id") or "").strip()
        if is_android_app_id(aid):
            cmd = ["python3", os.path.join(os.path.dirname(os.path.abspath(__file__)), "android.py")]
            if aid.lower().startswith("waydroid."):
                pkg = aid.split(".", 1)[1].strip()
                cmd += ["close-app", pkg]
            else:
                cmd += ["close-active"]
            try:
                subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5.0,
                )
            except (OSError, subprocess.SubprocessError):
                pass
            return True
        return self.close_surface(handle_id, timeout=timeout)


def list_windows():
    """Lekérdezi a futó ablakokat (kivéve Launchert). Tesztben PTH_TEST_TOPLEVELS-t használ."""
    demo = os.environ.get("PTH_TEST_TOPLEVELS")
    if demo is not None:
        return sort_windows([w for w in parse_demo_windows(demo)
                             if not is_ignored_window(w.get("app_id"), w.get("title"))])
    if not os.environ.get("WAYLAND_DISPLAY"):
        return []
    cli = WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
        return cli.snapshot()
    except OSError:
        return []
    finally:
        cli.close_conn()


def _find_handle_id(cli, target):
    """Megkeresi a célablak élő Wayland handle ID-ját.

    Fontos: a Wayland objektum-ID kapcsolat-specifikus, ezért ELSŐKÉNT a kompozitor-szintű
    `ext_foreign_toplevel_list_v1` `identifier` mezőt ellenőrizzük (`app_id`-vel együtt),
    majd csak annak hiányában `id + app_id`, `app_id + title` vagy `app_id` alapján keresünk.
    """
    tid = target.get("id")
    want_ident = str(target.get("identifier") or "").strip()
    want_aid = str(target.get("app_id") or "").strip()
    want_aid_l = want_aid.lower()
    want_title = str(target.get("title") or "").strip()
    want_android = is_android_app_id(want_aid)

    # 0. Stabil ext-foreign-toplevel identifier + app_id egyezés
    if want_ident:
        hid = find_handle_by_ref(
            cli,
            {"identifier": want_ident, "app_id": want_aid, "title": want_title},
            strict_identifier=True,
        )
        if hid is not None:
            return hid
        if not want_android:
            # Ne találjuk el véletlenül a másik azonos appú (pl. másik Chromium) ablakot!
            return None

    # 0b. Bezárt, majd újranyitott Android-appnak a régi, halott felülete is megmaradhat:
    # azonos app_id-nél mindig a legújabb ablak az élő
    if want_android:
        same = [hid for hid in getattr(cli, "_order", None) or list(cli.handles)
                if hid in cli.handles
                and str(cli.handles[hid].get("app_id") or "").strip().lower() == want_aid_l]
        if len(same) > 1:
            return same[-1]

    # 1. ID + pontos (kis-/nagybetű-független) app_id egyezés (identifier hiányában)
    if tid in cli.handles:
        h = cli.handles[tid]
        haid = str(h.get("app_id") or "").strip()
        if not is_ignored_window(haid, h.get("title")):
            if not want_aid_l or haid.lower() == want_aid_l:
                return tid

    # 2. Pontos app_id (kis-/nagybetű-független) + title egyezés
    for hid, h in cli.handles.items():
        haid = str(h.get("app_id") or "").strip()
        if is_ignored_window(haid, h.get("title")):
            continue
        if want_aid_l and haid.lower() == want_aid_l and str(h.get("title") or "").strip() == want_title:
            return hid

    # 3. Pontos app_id egyezés (kis-/nagybetű-független; aktív, majd nem minimalizált előnyben)
    cand = None
    cand_vis = None
    for hid, h in cli.handles.items():
        haid = str(h.get("app_id") or "").strip()
        if is_ignored_window(haid, h.get("title")):
            continue
        if want_aid_l and haid.lower() == want_aid_l:
            if h.get("active") and not h.get("minimized"):
                return hid
            if not h.get("minimized") and cand_vis is None:
                cand_vis = hid
            if cand is None:
                cand = hid
    if cand_vis is not None:
        return cand_vis
    if cand is not None:
        return cand

    # 4. Egyablakos Waydroid tartalék: CSAK akkor ad vissza más Android toplevel-t,
    # ha valóban egyetlen Android ablak létezik (multi_windows=false), vagy ha az általános
    # "Waydroid" nevet kérték. Több waydroid.<pkg> ablaknál SOHA nem céloz másik appot!
    if want_android:
        android_hs = [
            (hid, h) for hid, h in cli.handles.items()
            if not is_ignored_window(str(h.get("app_id") or "").strip(), h.get("title"))
            and is_android_app_id(str(h.get("app_id") or "").strip())
        ]
        if len(android_hs) == 1:
            return android_hs[0][0]
        if len(android_hs) > 1 and want_aid.lower() == "waydroid":
            for hid, h in android_hs:
                if h.get("active") and not h.get("minimized"):
                    return hid
            for hid, h in android_hs:
                if not h.get("minimized"):
                    return hid
            return android_hs[0][0]
    return None


def activate_window(target):
    """Előtérbe hozza a kiválasztott ablakot."""
    if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
        return True
    if not os.environ.get("WAYLAND_DISPLAY"):
        return False
    cli = WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
        hid = _find_handle_id(cli, target)
        if hid is None:
            return False
        return cli.activate(hid)
    except OSError:
        return False
    finally:
        cli.close_conn()


def minimize_window(target):
    """Lerakja (minimalizálja) a kiválasztott ablakot."""
    if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
        return True
    if not os.environ.get("WAYLAND_DISPLAY"):
        return False
    cli = WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
        hid = _find_handle_id(cli, target)
        if hid is None:
            return False
        return cli.minimize(hid)
    except OSError:
        return False
    finally:
        cli.close_conn()


def minimize_matching_windows(predicate, verify=True):
    """Egyetlen friss Wayland kapcsolaton lerak minden feltételnek megfelelő nem-minimalizált ablakot.

    `verify=True` esetén rövid ellenőrzéssel biztosítja, hogy valóban minimalizálódott
    (szükség esetén egyszer újrapróbálva wlrctl tartalékkal). Visszaadja a lerakott ablakok számát.
    """
    if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
        return 1
    if not os.environ.get("WAYLAND_DISPLAY"):
        return 0
    minimized_aids = []
    cli = WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
        for hid in list(cli._order):
            h = cli.handles.get(hid)
            if not h or not h.get("ready"):
                continue
            aid = str(h.get("app_id") or "").strip()
            if is_ignored_window(aid, h.get("title")):
                continue
            if h.get("minimized"):
                continue
            if predicate(h):
                if cli.minimize(hid):
                    minimized_aids.append(aid)
    except OSError:
        return 0
    finally:
        cli.close_conn()

    if verify and minimized_aids:
        time.sleep(0.08)
        still = [
            w for w in list_windows()
            if not w.get("minimized")
            and not is_ignored_window(w.get("app_id"), w.get("title"))
            and predicate(w)
        ]
        if still:
            cli2 = WaylandToplevelClient()
            try:
                cli2.connect(timeout=1.0)
                for hid in list(cli2._order):
                    h = cli2.handles.get(hid)
                    if h and h.get("ready") and not h.get("minimized") and predicate(h):
                        cli2.minimize(hid)
            except OSError:
                pass
            finally:
                cli2.close_conn()
            for w in still:
                aid = str(w.get("app_id") or "").strip()
                if aid:
                    try:
                        subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                            ["wlrctl", "toplevel", "minimize", aid],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.5,
                        )
                    except (OSError, subprocess.SubprocessError):
                        pass
    return len(minimized_aids)


def minimize_android_windows():
    """Minimalizálja az összes látható Waydroid / Android toplevel ablakot."""
    return minimize_matching_windows(lambda h: is_android_app_id(h.get("app_id")), verify=True)


def dead_android_ids(windows):
    """Ugyanannak az Android-appnak a régebbi ablakai (id-k): mindig a legújabb az élő, a régi nem
    reagál az érintésre, és eltakarhatja az élőt."""
    newest = {}
    for w in windows or ():
        aid = str(w.get("app_id") or "").strip().lower()
        if aid.startswith("waydroid."):
            newest.setdefault(aid, []).append((w.get("seq", 0), w.get("id")))
    return [wid for ws in newest.values() for _seq, wid in sorted(ws)[:-1]]


def close_dead_surfaces(windows):
    """Már leállt Android-app megadott ablakainak bezárása, csak az állandó azonosítójuk szerint."""
    if os.environ.get("PTH_TEST_TOPLEVELS") is not None or not os.environ.get("WAYLAND_DISPLAY"):
        return 0
    cli = WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
        ids = [find_handle_by_ref(cli, w, strict_identifier=True) for w in windows if w.get("identifier")]
        return sum(bool(cli.close_surface(hid)) for hid in ids if hid is not None)
    except OSError:
        return 0
    finally:
        cli.close_conn()


def minimize_all_app_windows(exclude_app_id=None):
    """Minimalizálja az összes látható nem-Launcher alkalmazásablakot (hogy más app ne ugorjon elő)."""
    excl = str(exclude_app_id or "").strip().lower()
    return minimize_matching_windows(
        lambda h: not excl or str(h.get("app_id") or "").strip().lower() != excl,
        verify=True,
    )


def close_window(target):
    """Bezárja a kiválasztott ablakot."""
    if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
        return True
    if not os.environ.get("WAYLAND_DISPLAY"):
        return False
    cli = WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
        hid = _find_handle_id(cli, target)
        if hid is None:
            return False
        return cli.close_handle(hid)
    except OSError:
        return False
    finally:
        cli.close_conn()


def press_key(key, sleep_ms=12):
    """Egy rejtett billentyűparancs a labwc-nek (`KEY_MODS` + `key`)."""
    try:
        subprocess.run(["wtype", "-s", str(max(5, int(sleep_ms))), *KEY_MODS[0], "-k", key, *KEY_MODS[1]],  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def active_window(windows):
    """Az aktív, nem Launcher ablak (vagy None)."""
    for w in windows or ():
        if is_ignored_window(w.get("app_id"), w.get("title")):
            continue
        if w.get("active"):
            return w
    return None


def set_window_fullscreen(target, on=True):
    """Teljes képernyő be / ki a kiválasztott ablakon (id vagy app_id + title alapján)."""
    if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
        return True
    if not os.environ.get("WAYLAND_DISPLAY"):
        return False
    cli = WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
        hid = _find_handle_id(cli, target)
        if hid is None:
            return False
        return cli.set_fullscreen(hid, on=on)
    except OSError:
        return False
    finally:
        cli.close_conn()


def clear_android_fullscreen():
    """Minden teljes képernyős Android-ablakról leveszi a teljes képernyőt; a levettek száma."""
    if os.environ.get("PTH_TEST_TOPLEVELS") is not None or not os.environ.get("WAYLAND_DISPLAY"):
        return 0
    cli = WaylandToplevelClient()
    n = 0
    try:
        cli.connect(timeout=1.5)
        for w in cli.snapshot():
            if is_android_app_id(w.get("app_id")) and w.get("fullscreen"):
                n += 1 if cli.set_fullscreen(w["id"], on=False) else 0
    except OSError:
        pass
    finally:
        cli.close_conn()
    return n


def set_window_maximized(target, on=True):
    """Teljes méret be / ki a kiválasztott ablakon (stabil identifier + app_id alapján)."""
    if os.environ.get("PTH_TEST_TOPLEVELS") is not None:
        return True
    if not os.environ.get("WAYLAND_DISPLAY"):
        return False
    cli = WaylandToplevelClient()
    try:
        cli.connect(timeout=1.5)
        hid = _find_handle_id(cli, target)
        if hid is None:
            return False
        return cli.set_maximized(hid, on=on)
    except OSError:
        return False
    finally:
        cli.close_conn()


def parse_demo_sizes(raw):
    """Tesztméret-válasz feldolgozása (PTH_TEST_TOPLEVEL_SIZES JSON dict vagy lista)."""
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    out = []
    if isinstance(data, dict):
        for aid, dims in data.items():
            if isinstance(dims, (list, tuple)) and len(dims) >= 2:
                try:
                    out.append({"app_id": str(aid), "title": "", "width": int(dims[0]), "height": int(dims[1])})
                except (TypeError, ValueError):
                    pass
    elif isinstance(data, list):
        for it in data:
            if isinstance(it, dict) and "width" in it and "height" in it:
                try:
                    out.append({
                        "app_id": str(it.get("app_id") or ""),
                        "title": str(it.get("title") or ""),
                        "width": int(it["width"]),
                        "height": int(it["height"]),
                    })
                except (TypeError, ValueError):
                    pass
    return out


def _matches_filter(aid, app_id=None, app_id_prefix=None):
    if is_ignored_window(aid):
        return False
    if app_id and aid != app_id:
        return False
    if app_id_prefix and not str(aid or "").lower().startswith(app_id_prefix.lower()):
        return False
    return True


def query_toplevel_sizes(app_id=None, app_id_prefix=None, socket_path=None, timeout=1.0, identifier=None):
    """Lekérdezi a nyitott toplevel ablakok valódi kompozitor-szintű (width, height) méretét
    az ext_foreign_toplevel_list_v1 + ext_image_copy_capture_manager_v1 segítségével (buffer nélkül).
    identifier: csak ez az egy ablak (azonos appból több is nyitva lehet).
    """
    demo = os.environ.get("PTH_TEST_TOPLEVEL_SIZES")
    if demo is not None:
        return [it for it in parse_demo_sizes(demo)
                if _matches_filter(it.get("app_id"), app_id=app_id, app_id_prefix=app_id_prefix)]
    if os.environ.get("PTH_TEST_TOPLEVELS") is not None or not os.environ.get("WAYLAND_DISPLAY"):
        return []
    if socket_path is None:
        rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        wdisp = os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
        socket_path = wdisp if os.path.isabs(wdisp) else os.path.join(rdir, wdisp)

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(socket_path)
    except OSError:
        sock.close()
        return []

    nid = 2
    buf = bytearray()
    sync_done = set()
    list_id = None
    src_mgr_id = None
    cap_mgr_id = None
    handles = {}
    sessions = {}

    def alloc():
        nonlocal nid
        x = nid
        nid += 1
        return x

    def dispatch(oid, op, pl):
        nonlocal list_id, src_mgr_id, cap_mgr_id
        if oid == 1:
            return
        if oid == reg_id and op == 0 and len(pl) >= 8:
            name = struct.unpack_from("<I", pl, 0)[0]
            iface, off = _unpack_str(pl, 4)
            ver = struct.unpack_from("<I", pl, off)[0] if off + 4 <= len(pl) else 1
            if iface == "ext_foreign_toplevel_list_v1" and list_id is None:
                list_id = alloc()
                sock.sendall(_wl_msg(reg_id, 0, struct.pack("<I", name) + _pack_str(iface) + struct.pack("<II", min(ver, 1), list_id)))
            elif iface == "ext_foreign_toplevel_image_capture_source_manager_v1" and src_mgr_id is None:
                src_mgr_id = alloc()
                sock.sendall(_wl_msg(reg_id, 0, struct.pack("<I", name) + _pack_str(iface) + struct.pack("<II", min(ver, 1), src_mgr_id)))
            elif iface == "ext_image_copy_capture_manager_v1" and cap_mgr_id is None:
                cap_mgr_id = alloc()
                sock.sendall(_wl_msg(reg_id, 0, struct.pack("<I", name) + _pack_str(iface) + struct.pack("<II", min(ver, 1), cap_mgr_id)))
        elif oid in sync_ids:
            sync_done.add(oid)
        elif oid == list_id and op == 0 and len(pl) >= 4:
            hid = struct.unpack_from("<I", pl, 0)[0]
            handles[hid] = {"app_id": "", "title": "", "done": False}
        elif oid in handles:
            if op == 0:
                handles.pop(oid, None)
            elif op == 1:
                handles[oid]["done"] = True
            elif op == 2:
                handles[oid]["title"], _ = _unpack_str(pl, 0)
            elif op == 3:
                handles[oid]["app_id"], _ = _unpack_str(pl, 0)
            elif op == 4:
                handles[oid]["identifier"], _ = _unpack_str(pl, 0)
        elif oid in sessions:
            if op == 0 and len(pl) >= 8:
                w, h = struct.unpack_from("<II", pl, 0)
                sessions[oid]["width"], sessions[oid]["height"] = int(w), int(h)
            elif op == 3:
                sessions[oid]["done"] = True

    def pump(wait_sid):
        deadline = time.monotonic() + timeout
        while wait_sid not in sync_done:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            sock.settimeout(rem)
            try:
                chunk = sock.recv(8192)
            except OSError:
                break
            if not chunk:
                break
            buf.extend(chunk)
            i = 0
            while i + 8 <= len(buf):
                oid, sop = struct.unpack_from("<II", buf, i)
                sz, op = sop >> 16, sop & 0xFFFF
                if sz < 8 or i + sz > len(buf):
                    break
                dispatch(oid, op, buf[i + 8:i + sz])
                i += sz
            if i:
                del buf[:i]

    try:
        reg_id = alloc()
        sync1 = alloc()
        sync_ids = {sync1}
        sock.sendall(_wl_msg(1, 1, struct.pack("<I", reg_id)) + _wl_msg(1, 0, struct.pack("<I", sync1)))
        pump(sync1)
        if not (list_id and src_mgr_id and cap_mgr_id):
            return []
        sync2 = alloc()
        sync_ids.add(sync2)
        sock.sendall(_wl_msg(1, 0, struct.pack("<I", sync2)))
        pump(sync2)

        reqs = b""
        for hid, info in list(handles.items()):
            aid = info.get("app_id") or ""
            if not _matches_filter(aid, app_id=app_id, app_id_prefix=app_id_prefix):
                continue
            if identifier and info.get("identifier") != identifier:
                continue
            src = alloc()
            sess = alloc()
            sessions[sess] = {"app_id": aid, "title": info.get("title") or "", "width": 0, "height": 0, "done": False}
            reqs += _wl_msg(src_mgr_id, 0, struct.pack("<II", src, hid))
            reqs += _wl_msg(cap_mgr_id, 0, struct.pack("<III", sess, src, 0))
        if not reqs:
            return []
        sync3 = alloc()
        sync_ids.add(sync3)
        sock.sendall(reqs + _wl_msg(1, 0, struct.pack("<I", sync3)))
        pump(sync3)
        return [
            {"app_id": s["app_id"], "title": s["title"], "width": s["width"], "height": s["height"]}
            for s in sessions.values()
            if s["width"] > 0 and s["height"] > 0
        ]
    except OSError:
        return []
    finally:
        try:
            sock.close()
        except OSError:
            pass


def query_toplevel_size(app_id=None, app_id_prefix=None, socket_path=None, timeout=1.0, identifier=None):
    """Az első illeszkedő toplevel (width, height) párja, vagy None."""
    items = query_toplevel_sizes(
        app_id=app_id, app_id_prefix=app_id_prefix, socket_path=socket_path, timeout=timeout,
        identifier=identifier,
    )
    if not items:
        return None
    return items[0]["width"], items[0]["height"]


def list_toplevel_identifiers(socket_path=None, timeout=0.6):
    """Lekérdezi az ext_foreign_toplevel_list_v1 handle-ök `identifier` mezőit (`grim -T`-hez).

    Visszaadja: [{"app_id": str, "title": str, "identifier": str}, ...] (Launchert kiszűrve).
    """
    if os.environ.get("PTH_TEST") or os.environ.get("PTH_TEST_TOPLEVELS") is not None:
        return []
    if not os.environ.get("WAYLAND_DISPLAY"):
        return []
    if socket_path is None:
        rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        wdisp = os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
        socket_path = wdisp if os.path.isabs(wdisp) else os.path.join(rdir, wdisp)

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(socket_path)
    except OSError:
        sock.close()
        return []

    nid = 2
    buf = bytearray()
    sync_done = set()
    list_id = None
    handles = {}

    def alloc():
        nonlocal nid
        x = nid
        nid += 1
        return x

    def dispatch(oid, op, pl):
        nonlocal list_id
        if oid == 1:
            return
        if oid == reg_id and op == 0 and len(pl) >= 8:
            name = struct.unpack_from("<I", pl, 0)[0]
            iface, off = _unpack_str(pl, 4)
            ver = struct.unpack_from("<I", pl, off)[0] if off + 4 <= len(pl) else 1
            if iface == "ext_foreign_toplevel_list_v1" and list_id is None:
                list_id = alloc()
                sock.sendall(
                    _wl_msg(reg_id, 0, struct.pack("<I", name) + _pack_str(iface) + struct.pack("<II", min(ver, 1), list_id))
                )
        elif oid in sync_ids:
            sync_done.add(oid)
        elif oid == list_id and op == 0 and len(pl) >= 4:
            hid = struct.unpack_from("<I", pl, 0)[0]
            handles[hid] = {"app_id": "", "title": "", "identifier": ""}
        elif oid in handles:
            if op == 0:
                handles.pop(oid, None)
            elif op == 2:
                handles[oid]["title"], _ = _unpack_str(pl, 0)
            elif op == 3:
                handles[oid]["app_id"], _ = _unpack_str(pl, 0)
            elif op == 4:
                handles[oid]["identifier"], _ = _unpack_str(pl, 0)

    def pump(wait_sid):
        deadline = time.monotonic() + timeout
        while wait_sid not in sync_done:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            sock.settimeout(rem)
            try:
                chunk = sock.recv(8192)
            except OSError:
                break
            if not chunk:
                break
            buf.extend(chunk)
            i = 0
            while i + 8 <= len(buf):
                oid, sop = struct.unpack_from("<II", buf, i)
                sz, op = sop >> 16, sop & 0xFFFF
                if sz < 8 or i + sz > len(buf):
                    break
                dispatch(oid, op, buf[i + 8:i + sz])
                i += sz
            if i:
                del buf[:i]

    try:
        reg_id = alloc()
        sync1 = alloc()
        sync_ids = {sync1}
        sock.sendall(_wl_msg(1, 1, struct.pack("<I", reg_id)) + _wl_msg(1, 0, struct.pack("<I", sync1)))
        pump(sync1)
        if not list_id:
            return []
        sync2 = alloc()
        sync_ids.add(sync2)
        sock.sendall(_wl_msg(1, 0, struct.pack("<I", sync2)))
        pump(sync2)
        return [
            dict(h)
            for h in handles.values()
            if h.get("identifier") and not is_ignored_window(h.get("app_id"), h.get("title"))
        ]
    except OSError:
        return []
    finally:
        try:
            sock.close()
        except OSError:
            pass


_SHM_RAW_MODES = {
    1: ("RGB", "BGRX"),          # WL_SHM_FORMAT_XRGB8888
    0: ("RGBA", "BGRA"),         # WL_SHM_FORMAT_ARGB8888
    0x34325258: ("RGB", "BGRX"),  # DRM_FORMAT_XRGB8888 (XR24)
    0x34325241: ("RGBA", "BGRA"), # DRM_FORMAT_ARGB8888 (AR24)
    0x34324258: ("RGB", "RGBX"),  # DRM_FORMAT_XBGR8888 (XB24)
    0x34324241: ("RGBA", "RGBA"), # DRM_FORMAT_ABGR8888 (AB24)
}
_SHM_FORMAT_PREF = (1, 0, 0x34325258, 0x34325241, 0x34324258, 0x34324241)


def _apply_wl_transform(im, transform):
    """Alkalmazza a wl_output.transform forgatást/tükrözést egy Pillow Image-re."""
    from PIL import Image
    t = int(transform or 0) & 7
    if t == 1:
        return im.transpose(Image.Transpose.ROTATE_90)
    if t == 2:
        return im.transpose(Image.Transpose.ROTATE_180)
    if t == 3:
        return im.transpose(Image.Transpose.ROTATE_270)
    if t == 4:
        return im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if t == 5:
        return im.transpose(Image.Transpose.FLIP_LEFT_RIGHT).transpose(Image.Transpose.ROTATE_90)
    if t == 6:
        return im.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    if t == 7:
        return im.transpose(Image.Transpose.FLIP_LEFT_RIGHT).transpose(Image.Transpose.ROTATE_270)
    return im


def _capture_toplevel_frame(app_id=None, identifier=None, socket_path=None, timeout=1.5):
    """Ablak-pillanatkép rögzítése memóriába ext-image-copy-capture + wl_shm (memfd) segítségével.

    Visszaadja: (raw_bytes, w, h, stride, wl_format, transform) vagy None.
    """
    if os.environ.get("PTH_TEST") or os.environ.get("PTH_TEST_TOPLEVELS") is not None:
        return None
    if not app_id and not identifier:
        return None
    if not os.environ.get("WAYLAND_DISPLAY") and socket_path is None:
        return None
    if not hasattr(os, "memfd_create"):
        return None

    if socket_path is None:
        rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        wdisp = os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
        socket_path = wdisp if os.path.isabs(wdisp) else os.path.join(rdir, wdisp)

    want_ident = str(identifier or "").strip()
    want_aid = str(app_id or "").strip().lower()

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(socket_path)
    except OSError:
        sock.close()
        return None

    nid = 2
    buf = bytearray()
    sync_done = set()
    sync_ids = set()
    shm_id = None
    list_id = None
    src_mgr_id = None
    cap_mgr_id = None
    handles = {}
    session_id = None
    frame_id = None
    sess_w = 0
    sess_h = 0
    sess_formats = []
    sess_done = False
    sess_stopped = False
    frame_transform = 0
    frame_ready = False
    frame_failed = False

    def alloc():
        nonlocal nid
        x = nid
        nid += 1
        return x

    def dispatch(oid, op, pl):
        nonlocal shm_id, list_id, src_mgr_id, cap_mgr_id
        nonlocal sess_w, sess_h, sess_done, sess_stopped
        nonlocal frame_transform, frame_ready, frame_failed
        if oid == 1:
            return
        if oid == reg_id and op == 0 and len(pl) >= 8:
            name = struct.unpack_from("<I", pl, 0)[0]
            iface, off = _unpack_str(pl, 4)
            ver = struct.unpack_from("<I", pl, off)[0] if off + 4 <= len(pl) else 1
            if iface == "wl_shm" and shm_id is None:
                shm_id = alloc()
                sock.sendall(_wl_msg(reg_id, 0, struct.pack("<I", name) + _pack_str(iface) + struct.pack("<II", min(ver, 1), shm_id)))
            elif iface == "ext_foreign_toplevel_list_v1" and list_id is None:
                list_id = alloc()
                sock.sendall(_wl_msg(reg_id, 0, struct.pack("<I", name) + _pack_str(iface) + struct.pack("<II", min(ver, 1), list_id)))
            elif iface == "ext_foreign_toplevel_image_capture_source_manager_v1" and src_mgr_id is None:
                src_mgr_id = alloc()
                sock.sendall(_wl_msg(reg_id, 0, struct.pack("<I", name) + _pack_str(iface) + struct.pack("<II", min(ver, 1), src_mgr_id)))
            elif iface == "ext_image_copy_capture_manager_v1" and cap_mgr_id is None:
                cap_mgr_id = alloc()
                sock.sendall(_wl_msg(reg_id, 0, struct.pack("<I", name) + _pack_str(iface) + struct.pack("<II", min(ver, 1), cap_mgr_id)))
        elif oid in sync_ids:
            sync_done.add(oid)
        elif oid == list_id and op == 0 and len(pl) >= 4:
            hid = struct.unpack_from("<I", pl, 0)[0]
            handles[hid] = {"app_id": "", "title": "", "identifier": ""}
        elif oid in handles:
            if op == 0:
                handles.pop(oid, None)
            elif op == 2:
                handles[oid]["title"], _ = _unpack_str(pl, 0)
            elif op == 3:
                handles[oid]["app_id"], _ = _unpack_str(pl, 0)
            elif op == 4:
                handles[oid]["identifier"], _ = _unpack_str(pl, 0)
        elif session_id is not None and oid == session_id:
            if op == 0 and len(pl) >= 8:
                sess_w, sess_h = struct.unpack_from("<II", pl, 0)
            elif op == 1 and len(pl) >= 4:
                sess_formats.append(struct.unpack_from("<I", pl, 0)[0])
            elif op == 4:
                sess_done = True
            elif op == 5:
                sess_stopped = True
        elif frame_id is not None and oid == frame_id:
            if op == 0 and len(pl) >= 4:
                frame_transform = struct.unpack_from("<I", pl, 0)[0]
            elif op == 3:
                frame_ready = True
            elif op == 4:
                frame_failed = True

    def pump_until(pred, deadline):
        while not pred():
            rem = deadline - time.monotonic()
            if rem <= 0:
                return False
            sock.settimeout(rem)
            try:
                chunk = sock.recv(8192)
            except OSError:
                return False
            if not chunk:
                return False
            buf.extend(chunk)
            i = 0
            while i + 8 <= len(buf):
                oid, sop = struct.unpack_from("<II", buf, i)
                sz, op = sop >> 16, sop & 0xFFFF
                if sz < 8 or i + sz > len(buf):
                    break
                dispatch(oid, op, buf[i + 8:i + sz])
                i += sz
            if i:
                del buf[:i]
        return True

    fd = None
    mm = None
    try:
        deadline = time.monotonic() + float(timeout)
        reg_id = alloc()
        sync1 = alloc()
        sync_ids.add(sync1)
        sock.sendall(_wl_msg(1, 1, struct.pack("<I", reg_id)) + _wl_msg(1, 0, struct.pack("<I", sync1)))
        if not pump_until(lambda: sync1 in sync_done, deadline):
            return None
        if not (shm_id and list_id and src_mgr_id and cap_mgr_id):
            return None

        sync2 = alloc()
        sync_ids.add(sync2)
        sock.sendall(_wl_msg(1, 0, struct.pack("<I", sync2)))
        if not pump_until(lambda: sync2 in sync_done, deadline):
            return None

        target_hid = None
        for hid, h in handles.items():
            if want_ident and h.get("identifier") == want_ident:
                if not want_aid or str(h.get("app_id") or "").strip().lower() == want_aid:
                    target_hid = hid
                    break
        if target_hid is None and want_aid and not want_ident:
            for hid, h in handles.items():
                if str(h.get("app_id") or "").strip().lower() == want_aid:
                    target_hid = hid
                    break
        if target_hid is None:
            return None

        source_id = alloc()
        session_id = alloc()
        sock.sendall(
            _wl_msg(src_mgr_id, 0, struct.pack("<II", source_id, target_hid))
            + _wl_msg(cap_mgr_id, 0, struct.pack("<III", session_id, source_id, 0))
        )
        if not pump_until(lambda: sess_done or sess_stopped, deadline):
            return None
        if sess_stopped or sess_w <= 0 or sess_h <= 0:
            return None

        chosen_fmt = None
        for cand in _SHM_FORMAT_PREF:
            if cand in sess_formats:
                chosen_fmt = cand
                break
        if chosen_fmt is None:
            return None

        stride = sess_w * 4
        size = stride * sess_h
        fd = os.memfd_create("pth-cap", getattr(os, "MFD_CLOEXEC", 1))
        os.ftruncate(fd, size)

        pool_id = alloc()
        pool_msg = _wl_msg(shm_id, 0, struct.pack("<Ii", pool_id, size))
        sock.sendmsg([pool_msg], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [fd]))])

        buf_id = alloc()
        frame_id = alloc()
        sock.sendall(
            _wl_msg(pool_id, 0, struct.pack("<IiiiiI", buf_id, 0, sess_w, sess_h, stride, chosen_fmt))
            + _wl_msg(session_id, 0, struct.pack("<I", frame_id))
            + _wl_msg(frame_id, 1, struct.pack("<I", buf_id))
            + _wl_msg(frame_id, 2, struct.pack("<iiii", 0, 0, sess_w, sess_h))
            + _wl_msg(frame_id, 3, b"")
        )
        if not pump_until(lambda: frame_ready or frame_failed or sess_stopped, deadline):
            return None
        if not frame_ready or frame_failed:
            return None

        mm = mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ)
        raw = mm.read(size)
        return raw, sess_w, sess_h, stride, chosen_fmt, frame_transform
    except (OSError, ValueError, struct.error):
        return None
    finally:
        if mm is not None:
            try:
                mm.close()
            except (OSError, BufferError, ValueError):
                pass
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            sock.close()
        except OSError:
            pass


def toplevel_pixels(app_id, timeout=0.4):
    """Az ablak mostani képe a fölötte lévő rétegek nélkül: (bájtok, szélesség, magasság, sorhossz, az r, g, b helye) vagy None."""
    res = _capture_toplevel_frame(app_id=app_id, timeout=timeout)
    if res is None or res[5]:
        return None
    raw, w, h, stride, fmt, _transform = res
    order = _SHM_RAW_MODES[fmt][1]
    return raw, w, h, stride, tuple(order.index(c) for c in "RGB")


def capture_toplevel_png(out_path, app_id=None, identifier=None, scale=0.40,
                         socket_path=None, timeout=1.5):
    """Ablak-pillanatkép rögzítése PNG-be ext-image-copy-capture + wl_shm segítségével.

    Nem igényel külső `grim -T` támogatást (labwc 0.20+ beépített protokolljait használja).
    Visszaza: True, ha sikerült érvényes PNG-t írni az `out_path` helyre, különben False.
    """
    if not out_path:
        return False
    try:
        from PIL import Image
    except Exception:
        return False
    res = _capture_toplevel_frame(app_id=app_id, identifier=identifier,
                                  socket_path=socket_path, timeout=timeout)
    if res is None:
        return False
    raw, sess_w, sess_h, stride, chosen_fmt, frame_transform = res
    try:
        pil_mode, raw_mode = _SHM_RAW_MODES[chosen_fmt]
        im = Image.frombuffer(pil_mode, (sess_w, sess_h), raw, "raw", raw_mode, stride, 1).copy()
        if im.mode != "RGB":
            im = im.convert("RGB")
        im = _apply_wl_transform(im, frame_transform)
        sc = float(scale or 1.0)
        if 0.05 <= sc < 0.99:
            nw = max(1, int(round(im.width * sc)))
            nh = max(1, int(round(im.height * sc)))
            im = im.resize((nw, nh), Image.Resampling.BILINEAR)
        im.save(out_path, format="PNG", compress_level=1)
        return os.path.isfile(out_path) and os.path.getsize(out_path) > 0
    except (OSError, ValueError):
        return False
