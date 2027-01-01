#!/usr/bin/env python3
"""Pi5 Touch Home – a WiFi és a Bluetooth közös állapota és műveletei (GTK nélkül).

A gyorspanel lapjai (net_page.py) és a Beállítások › Hálózat (settings_net.py) is ezt mutatja és ezt kéri, ezért a két hely
mindig ugyanazt látja, és egyszerre csak egy keresés és egy művelet fut. A parancsok (netops.py) háttérszálon mennek, az
állapot csak a felület szálán változik. Magától semmit nem kérdez le: nyitott lap nélkül itt nem fut semmi.
"""
import collections
import subprocess
import threading
import time

import event_log as pth_event_log
import netops

WIFI, BT = "wifi", "bt"
Op = collections.namedtuple("Op", "kind op key name")      # up | down | forget; connect | disconnect | remove

SETTLE_S = 6.0          # kapcsolás után legfeljebb ennyit várunk, amíg a rendszer is átáll
EMPTY_TRIES = 5         # bekapcsolás után ennyiszer keres újra, amíg meg nem jönnek az első hálózatok
BT_LOOK_S = 2.0         # keresés közben ennyi időnként kerülnek a listába az új eszközök


def spawn(cmd):
    return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603  # fix parancslista


class Radio:
    """Egy rádió, ahogy a felület mutatja."""

    def __init__(self):
        self.on = None              # None, amíg nem tudjuk
        self.want = None            # a kapcsoló kért állása
        self.gen = 0                # kapcsolásonként nő: a korábbi lekérdezés válasza elavult
        self.turning = False        # a kapcsolás még fut
        self.scanning = False
        self.stale = False          # keresés közben lezárult egy művelet: utána új lista kell
        self.fresh = False          # most kapcsolták be: az első üres lista még nem jelent semmit
        self.note = ""              # az utolsó művelet eredménye egy mondatban
        self.detail = ""            # hibánál a parancs saját üzenete
        self.trouble = {}           # kulcs → rövid hibaszöveg a saját sorában
        self.fail = ""              # sikertelen kapcsolás


class NetModel:
    """`run(cmd, timeout, input=…)` → (kód, kimenet, hiba); `post(fn, *adat)`: a felület szálára; `audio(kind, mac)`: kimenetváltás;
    `aud()`: a beállítások hang része; `save()`: mentés. Az `on_…` visszahívásokat a felület köti be."""

    def __init__(self, run, post, audio=None, aud=dict, save=None, start=None, popen=spawn, sleep=time.sleep):
        self.run, self.post, self.audio, self.aud = run, post, audio, aud
        self.save = save or (lambda: None)
        self.start = start or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self.popen, self.sleep = popen, sleep
        self.wifi, self.bt = Radio(), Radio()
        self.wired = False
        self.nets, self.saved = {}, {}          # ssid → adatok; ssid → a mentett profil azonosítója
        self.bt_items, self.kinds = [], {}      # (mac, név, állapot); mac → fajta
        self.busy = None                        # a futó Op
        self.listeners = []
        self.on_radio = lambda kind, on: None                # rögtön, még a rendszer válasza előtt
        self.on_known = lambda kind: None                    # a lista szerint kihez csatlakozunk
        self.on_done = lambda kind: None                     # lezárult egy művelet vagy kapcsolás
        self.viewers = []                                    # fn(kind) → látszik-e most ott a lap
        self._scan_proc, self._scan_again = None, None
        self._scan_stop = threading.Event()
        self._lock = threading.Lock()

    def seen(self, kind):
        return any(fn(kind) for fn in self.viewers)

    def radio(self, kind):
        return self.wifi if kind == WIFI else self.bt

    def tell(self, *kinds):
        for kind in kinds:
            for fn in list(self.listeners):
                fn(kind)

    def _go(self, work, done, fallback=None):
        def run_bg():
            try:
                res = work()
            except Exception as e:  # noqa: BLE001  # a háttérszál hibája nem ragaszthatja be a jelzőt
                pth_event_log.log_event("net", "bg_err", "net_model", ok=False, err=f"{type(e).__name__}: {e}")
                res = fallback(e) if callable(fallback) else fallback
            self.post(done, res)
        self.start(run_bg)

    # ------------------------------------------------------------------ be- és kikapcsolás
    def _read_radios(self):
        def ask(*cmd):
            rc, out, _err = self.run(list(cmd), 5)
            return out if rc == 0 else ""
        dev = ask("nmcli", "-t", "-f", "TYPE,STATE", "device")
        return netops.radio_on(ask("nmcli", "radio", "wifi")), netops.wifi_device(dev)[1], netops.bt_powered(ask("bluetoothctl", "show"))

    def refresh_radios(self, then=None):
        """A két rádió és a kábel mostani állapota; utána `then()`."""
        gens = (self.wifi.gen, self.bt.gen)

        def done(res):
            wifi, wired, bt = res
            if wired is not None:
                self.wired = wired
            for kind, on, gen in ((WIFI, wifi, gens[0]), (BT, bt, gens[1])):
                if self.radio(kind).gen == gen:
                    self.radio_seen(kind, on)
            self.tell(WIFI, BT)
            if then is not None:
                then()
        self._go(self._read_radios, done, fallback=(None, None, None))

    def radio_seen(self, kind, on):
        """A rendszer szerinti állapot; amíg egy kapcsolás fut, a kért állás látszik."""
        r = self.radio(kind)
        if on is None or r.turning or r.on == on:
            return
        r.on = on
        if not on:
            self._disconnected(kind)
        self.on_radio(kind, on)
        self.tell(kind)

    def _disconnected(self, kind):
        if kind == WIFI:
            self.nets = {k: {**n, "active": False} for k, n in self.nets.items()}
        else:
            self.stop_bt_scan()
            self.bt_items = [(m, n, "paired" if st == "connected" else st) for m, n, st in self.bt_items]

    def power(self, kind, on):
        """A kapcsoló rögtön átáll; ha a rendszer nem követi, visszaugrik. Közben újra koppintható: a végén az utolsó állás marad."""
        r = self.radio(kind)
        r.gen += 1
        r.want, r.fail, r.note, r.detail, r.trouble = bool(on), "", "", "", {}
        r.on = r.want
        if not on:
            self._disconnected(kind)
        self.on_radio(kind, r.on)
        self.tell(kind)
        if not r.turning:
            self._turn(kind, r.want)

    def _turn(self, kind, on):
        self.radio(kind).turning = True
        self._go(lambda: self._set_power(kind, on), lambda ok: self._turned(kind, on, ok), fallback=False)

    def _set_power(self, kind, on):
        word = "on" if on else "off"
        rc, out, _err = self.run(["nmcli", "radio", "wifi", word] if kind == WIFI else ["bluetoothctl", "power", word], 10)
        if rc != 0 or "failed" in out.lower():
            return False
        end = time.monotonic() + SETTLE_S
        while time.monotonic() < end:
            if kind == WIFI:
                # a rádió jelzése előbb vált, mint ahogy az eszköz valóban használható lesz, vagy elengedi a hálózatot
                now = netops.wifi_device(self.run(["nmcli", "-t", "-f", "TYPE,STATE", "device"], 5)[1])[0]
            else:
                now = netops.bt_powered(self.run(["bluetoothctl", "show"], 5)[1])
            if now is None or now == on:
                return True
            self.sleep(0.3)
        return kind == WIFI         # a lassú WiFi-eszköz még megjöhet, a rádió jelzése már átállt

    def _turned(self, kind, on, ok):
        r = self.radio(kind)
        r.turning = False
        r.gen += 1
        if r.want != on:
            self._turn(kind, r.want)
            return
        if not ok:
            r.on = r.want = not on
            r.fail = "Nem sikerült bekapcsolni" if on else "Nem sikerült kikapcsolni"
            self.on_radio(kind, r.on)
        self.tell(kind)
        self.on_done(kind)
        r.fresh = bool(on and ok)
        if r.on and self.seen(kind):
            (self.wifi_scan if kind == WIFI else self.bt_refresh)()

    # ------------------------------------------------------------------ WiFi
    def wifi_now(self):
        return netops.active_wifi(self.nets)

    def wifi_seen(self, ssid, signal):
        """A felület időnkénti lekérdezése: melyik a mostani hálózat."""
        if self.busy or self.wifi.turning or not self.nets or self.wifi_now()[0] == ssid:
            return
        for name, n in self.nets.items():
            n["active"] = name == ssid
        if ssid and ssid not in self.nets:
            self.nets[ssid] = {"signal": signal, "secured": True, "active": True}
        self.tell(WIFI)

    def wifi_scan(self, rescan=True):
        r = self.wifi
        if r.on is False or r.scanning:
            return
        r.scanning = True
        tries, r.fresh = EMPTY_TRIES if r.fresh else 1, False
        self.tell(WIFI)

        def work():
            for left in reversed(range(tries)):
                res = netops.wifi_scan(self.run, rescan)
                if res[0] or not left:
                    return res
                self.sleep(1.5)

        def done(res):
            r.scanning = False
            if r.stale or self.busy and self.busy.kind == WIFI:      # még a művelet előtti állapotot mutathatja
                if r.stale:
                    r.stale = False
                    self.wifi_scan(rescan=False)
                self.tell(WIFI)
                return
            nets, saved, r.detail = res
            if r.on is not False and (nets or not r.detail):         # hibánál a korábbi lista marad
                self.nets, self.saved = nets, saved
                self.on_known(WIFI)
            self.tell(WIFI)
        self._go(work, done, fallback=lambda e: ({}, {}, str(e) or "hiba"))

    def wifi_op(self, op, ssid, pw=None, done=None):
        """up | down | forget. `done(sikerült, jelszó kell)`: csak annak, aki kérte. Hamis, ha most nem indulhat."""
        uuid = self.saved.get(ssid)
        if self.busy or self.wifi.on is False or (op != "up" and not uuid):
            return False
        self._begin(WIFI, op, ssid, ssid)

        def work():
            if op == "up":
                return netops.wifi_up(self.run, uuid) if uuid and pw is None else netops.wifi_connect(self.run, ssid, pw)
            return (netops.wifi_down if op == "down" else netops.wifi_forget)(self.run, uuid)

        def finish(res):
            rc, out, err = res
            ok, ask = rc == 0, rc != 0 and op == "up" and netops.needs_password(err)
            if ok:
                for name, n in self.nets.items():
                    n["active"] = name == ssid if op == "up" else n["active"] and name != ssid
                if op == "forget":
                    self.saved.pop(ssid, None)
                self.on_known(WIFI)
            self._end(ok, {"up": "Csatlakozva", "down": "Leválasztva", "forget": "Elfelejtve"}[op],
                      "" if ok else netops.wifi_trouble(out, err), "" if ok else netops.last_line(out, err))
            if done is not None:
                done(ok, ask)
        self._go(work, finish, fallback=lambda e: (1, "", str(e)))
        return True

    # ------------------------------------------------------------------ közös
    def _begin(self, kind, op, key, name):
        self.busy = Op(kind, op, key, name)
        r = self.radio(kind)
        r.note, r.detail, r.trouble, r.fail = "", "", {}, ""
        if kind == BT:
            self.stop_bt_scan()             # párosítani és csatlakozni keresés nélkül lehet megbízhatóan
        self.tell(WIFI, BT)

    def _end(self, ok, word, trouble, detail):
        kind, _op, key, name = self.busy
        r = self.radio(kind)
        self.busy = None
        if ok:
            r.note = f"{word}: {name}"
        elif r.on is not False:             # közben kikapcsolták: a megszakadt művelet nem hiba
            r.trouble, r.detail = {key: trouble}, detail
        self.on_done(kind)
        if r.on is not False:
            if r.scanning:
                r.stale = True
            elif kind == WIFI:
                self.wifi_scan(rescan=False)
            else:
                self.bt_refresh("list")
        self.tell(WIFI, BT)

    def forget_notes(self, kind):
        """Egy lap megnyitásakor a korábbi üzenetek már nem érdekesek."""
        r = self.radio(kind)
        r.note, r.detail, r.trouble, r.fail = "", "", {}, ""

    # ------------------------------------------------------------------ Bluetooth
    def bt_names(self):
        return [name for _m, name, st in self.bt_items if st == "connected"]

    def bt_item(self, mac):
        return next((it for it in self.bt_items if it[0] == mac), None)

    def bt_seen(self, names):
        """A felület időnkénti lekérdezése: kik csatlakoznak most."""
        if self.busy or self.bt.turning or not self.bt_items or sorted(self.bt_names()) == sorted(names):
            return
        self.bt_items = [(m, n, "connected" if n in names else "paired" if st == "connected" else st) for m, n, st in self.bt_items]
        self.tell(BT)

    def bt_refresh(self, mode="auto"):
        """list: csak a most ismert eszközök; scan: utána keres is; auto: keres, de nem akasztja meg a Bluetoothon szóló hangot."""
        r = self.bt
        if r.on is False:
            return
        if r.scanning:
            if self._scan_stop.is_set() and mode != "list":          # az előző épp leáll: utána indul az új
                self._scan_again = mode
            return
        r.scanning = True
        self._scan_stop.clear()
        self.tell(BT)

        def look():
            all_devs, paired, conn = netops.bt_devices(self.run)
            items = netops.bt_list(all_devs, paired, conn)
            for mac, _name, _st in items:
                if mac not in self.kinds:
                    rc, out, _err = self.run(["bluetoothctl", "info", mac], 5)
                    if rc == 0:
                        self.kinds[mac] = netops.bt_kind(out)
            return items

        def work():
            items = look()
            if mode == "list" or mode == "auto" and netops.bt_playing(self.run(["pactl", "list", "short", "sinks"], 5)[1]):
                return items
            self.post(self._bt_found, items)
            with self._lock:
                if self._scan_stop.is_set():
                    return items
                try:
                    proc = self._scan_proc = self.popen(netops.bt_scan_cmd())
                except OSError:
                    return items
            end = time.monotonic() + netops.BT_SCAN_SECONDS + 4
            while time.monotonic() < end:
                try:
                    proc.wait(BT_LOOK_S)
                    break
                except subprocess.TimeoutExpired:
                    self.post(self._bt_found, look())
            self._kill_scan(proc)
            return look()

        def done(items):
            r.scanning = False
            again, self._scan_again = self._scan_again, None
            if r.stale:
                r.stale = False
                again = again or "list"
            else:
                self._bt_found(items)
            if again:
                self.bt_refresh(again)
            self.tell(BT)
        self._go(work, done, fallback=None)

    def _bt_found(self, items):
        if items is None or self.busy and self.busy.kind == BT or self.bt.stale or self.bt.on is False:
            return
        self.bt_items = items
        self.on_known(BT)
        self.tell(BT)

    def _kill_scan(self, proc):
        with self._lock:
            if self._scan_proc is proc:
                self._scan_proc = None
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def stop_bt_scan(self):
        self._scan_stop.set()
        self._scan_again = None
        with self._lock:
            proc = self._scan_proc
        if proc is not None and proc.poll() is None:
            proc.terminate()                # a keresést indító szál várja be

    def left(self, kind):
        """Becsukódott egy lap: ha máshol sem látszik, a Bluetooth-keresés leáll."""
        if kind == BT and not self.seen(BT):
            self.stop_bt_scan()

    def bt_op(self, op, mac, done=None):
        """connect (új eszköznél párosít is) | disconnect | remove. A hangkimenet a `bt_auto_switch` szerint vált."""
        it = self.bt_item(mac)
        if self.busy or self.bt.on is False or it is None:
            return False
        name, paired = it[1], it[2] != "new"
        self._begin(BT, op, mac, name)
        auto = bool(self.aud().get("bt_auto_switch", True))

        def work():
            if op == "connect":
                return netops.bt_connect(self.run, mac, paired, (lambda m: self.audio("bt", m)) if auto and self.audio else None)
            if op == "disconnect":
                return netops.bt_disconnect(self.run, mac, (lambda _m: self.audio("hdmi", None)) if self.audio else None)
            return netops.bt_remove(self.run, mac)

        def finish(res):
            ok, err = res
            if ok:
                self._bt_apply(op, mac, name)
            word = {"connect": "Csatlakozva és megjegyezve", "disconnect": "Leválasztva", "remove": "Eltávolítva"}[op]
            self._end(ok, word, netops.bt_trouble(err), err)
            if done is not None:
                done(ok)
        self._go(work, finish, fallback=lambda e: (False, str(e)))
        return True

    def _bt_apply(self, op, mac, name):
        state = {"connect": "connected", "disconnect": "paired", "remove": None}[op]
        self.bt_items = [(m, n, state if m == mac else st) for m, n, st in self.bt_items if m != mac or state]
        aud = self.aud()
        if op == "connect":
            aud["bt_last_mac"], aud["bt_last_name"] = mac.upper(), name
            self.save()
        elif op == "remove" and (aud.get("bt_last_mac") or "").upper() == mac.upper():
            aud["bt_last_mac"] = aud["bt_last_name"] = ""
            self.save()
        self.on_known(BT)

    # ------------------------------------------------------------------ feliratok
    def busy_text(self):
        """A futó művelet egy mondatban, vagy üres."""
        if self.busy is None:
            return ""
        _kind, op, key, name = self.busy
        if op == "connect" and (self.bt_item(key) or ("", "", ""))[2] == "new":
            return f"Párosítás és csatlakozás: {name}…"
        return {"up": f"Csatlakozás: {name}…", "down": f"Leválasztás: {name}…", "forget": f"{name} elfelejtése…",
                "connect": f"Csatlakozás: {name}…", "disconnect": f"Leválasztás: {name}…", "remove": f"{name} eltávolítása…"}[op]

    def busy_word(self, kind, key):
        """Ugyanez a sorában, név nélkül; üres, ha a sorral most nem történik semmi."""
        if self.busy is None or (self.busy.kind, self.busy.key) != (kind, key):
            return ""
        return {"up": "Csatlakozás…", "connect": "Csatlakozás…", "down": "Leválasztás…", "disconnect": "Leválasztás…",
                "forget": "Elfelejtés…", "remove": "Eltávolítás…"}[self.busy.op]
