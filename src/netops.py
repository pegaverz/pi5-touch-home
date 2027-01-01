#!/usr/bin/env python3
"""Pi5 Touch Home – WiFi (nmcli) és Bluetooth (bluetoothctl) parancsok és kimenetek. GTK nélkül: a feldolgozás tiszta
függvény (unittest), a parancsokat a hívó által adott run(cmd, timeout) futtatja – mindig háttérszálon. Az állapotot és a
műveletek sorrendjét a net_model.py tartja.
"""
import time

SCAN_TIMEOUT = 40
CONNECT_TIMEOUT = 60
BT_SCAN_SECONDS = 8


# ------------------------------------------------------------------ WiFi
def _split_terse(line):
    """nmcli -t sor mezőkre bontása (a \\: és \\\\ escape-et feloldja)."""
    out, cur, esc = [], [], False
    for ch in line:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def parse_wifi_list(out):
    """`nmcli -t -f IN-USE,SIGNAL,SECURITY,SSID dev wifi list` → {ssid: dict}.
    Azonos SSID több hozzáférési ponttal: a legerősebb jel számít, aktív ha bármelyik az."""
    nets = {}
    for line in (out or "").splitlines():
        parts = _split_terse(line)
        if len(parts) < 4:
            continue
        inuse, sig, sec, ssid = parts[0], parts[1], parts[2], ":".join(parts[3:])
        if not ssid:
            continue
        sig = int(sig) if sig.strip().isdigit() else 0
        cur = nets.get(ssid) or {"signal": 0, "secured": False, "active": False}
        nets[ssid] = {
            "signal": max(sig, cur["signal"]),
            "secured": cur["secured"] or sec.strip() not in ("", "--"),
            "active": cur["active"] or inuse.strip() == "*",
        }
    return nets


def parse_saved_wifi(out):
    """`nmcli -t -f NAME,UUID,TYPE con show` → [(név, uuid)] csak a WiFi-profilokra."""
    res = []
    for line in (out or "").splitlines():
        parts = _split_terse(line)
        if len(parts) >= 3 and parts[2] in ("802-11-wireless", "wifi") and parts[1]:
            res.append((parts[0], parts[1]))
    return res


def signal_bars(signal):
    """Jelerősség (0–100%) → világító szegmensek száma (0–4)."""
    s = max(0, min(100, int(signal or 0)))
    if s <= 0:
        return 0
    return 1 if s < 30 else 2 if s < 55 else 3 if s < 75 else 4


def sorted_networks(nets, saved_ssids=()):
    """Megjelenítési sorrend: aktív, mentett, majd jelerősség szerint."""
    saved = set(saved_ssids)
    return sorted(nets.items(), key=lambda kv: (not kv[1]["active"], kv[0] not in saved,
                                                -kv[1]["signal"], kv[0].lower()))


def active_wifi(nets):
    """Aktív (ssid, signal) a parse_wifi_list szótárából, vagy (None, 0)."""
    best = None
    for ssid, info in (nets or {}).items():
        if info.get("active"):
            sig = int(info.get("signal") or 0)
            if best is None or sig > best[1]:
                best = (ssid, sig)
    return best if best is not None else (None, 0)


def radio_on(out):
    """Be van-e kapcsolva a WiFi az `nmcli radio wifi` kimenetéből; None, ha nem derül ki."""
    return {"enabled": True, "disabled": False}.get((out or "").strip().lower())


def wifi_device(out):
    """(be van-e kapcsolva a WiFi, van-e kábeles kapcsolat) az `nmcli -t -f TYPE,STATE device` kimenetéből."""
    rows = [ln.strip().partition(":")[::2] for ln in (out or "").splitlines()]
    return any(t == "wifi" and s != "unavailable" for t, s in rows), ("ethernet", "connected") in rows


def radio_state(connected, powered, expected=True, connecting=False):
    """A felső sor WiFi- vagy Bluetooth-gombja: ok | connecting | off (ki van kapcsolva) | lost (kapcsolatnak kellene
    lennie, de nincs). `powered`: None, amíg nem tudjuk; `expected`: kell-e a kapcsolat (nincs kábel, van megjegyzett eszköz)."""
    if connected:
        return "ok"
    if connecting and powered is not False:
        return "connecting"
    if powered is None or (powered and not expected):
        return "ok"
    return "lost" if powered else "off"


def wifi_summary(ssid, signal, connecting=False):
    """Egysoros magyar WiFi-összefoglaló (kezdőlap és Beállítások bal sáv)."""
    if ssid:
        return f"{ssid} {int(signal or 0)}%"
    if connecting:
        return "Kapcsolódás…"
    return "Nincs kapcsolat"


def wifi_scan(run, rescan=True):
    """(hálózatok, {ssid: uuid} mentett profilok, hibaszöveg). Háttérszálon hívandó."""
    _rc, out, err = run(["nmcli", "-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID", "dev", "wifi",
                         "list", "--rescan", "yes" if rescan else "no"], SCAN_TIMEOUT)
    _rc2, saved_out, _e = run(["nmcli", "-t", "-f", "NAME,UUID,TYPE", "con", "show"], 10)
    saved = {}
    for name, uuid in parse_saved_wifi(saved_out):
        # a profil neve általában az SSID (nmcli dev wifi connect így hozza létre); ha
        # nem, a profil 802-11-wireless.ssid mezője dönt
        ssid = name
        rc, sout, _ = run(["nmcli", "-g", "802-11-wireless.ssid", "con", "show", "uuid", uuid], 10)
        if rc == 0 and sout.strip():
            ssid = sout.strip().replace("\\:", ":")
        saved.setdefault(ssid, uuid)
    return parse_wifi_list(out), saved, (err or "").strip()


def wifi_connect(run, ssid, pw=None, timeout=CONNECT_TIMEOUT):
    """Csatlakozás új hálózathoz.

    A jelszó nem kerül parancssorba (ott a folyamatlistában bárki látná): az `nmcli --ask` titokügynöke a standard
    bemenetről olvassa. Sikertelen próbálkozás után csak az ezzel újonnan létrejött profil törlődik, a korábbi,
    működő profil (ugyanazzal a névvel) megmarad."""
    if not pw:
        return run(["nmcli", "dev", "wifi", "connect", ssid], timeout)

    def uuids():
        rc, out, _ = run(["nmcli", "-t", "-f", "UUID", "con", "show"], 10)
        return set(out.split()) if rc == 0 else None
    before = uuids()
    res = run(["nmcli", "--ask", "dev", "wifi", "connect", ssid], timeout, input=pw + "\n")
    if res[0] != 0 and before is not None:
        for uuid in sorted((uuids() or set()) - before):
            run(["nmcli", "con", "delete", "uuid", uuid], 15)
    return res


def wifi_up(run, uuid):
    return run(["nmcli", "con", "up", "uuid", uuid], CONNECT_TIMEOUT)


def wifi_down(run, uuid):
    return run(["nmcli", "con", "down", "uuid", uuid], 20)


def wifi_forget(run, uuid):
    return run(["nmcli", "con", "delete", "uuid", uuid], 20)


def last_line(out, err, default="ismeretlen hiba"):
    lines = ((err or "").strip() or (out or "").strip()).splitlines()
    return lines[-1].strip() if lines else default


def needs_password(err):
    e = (err or "").lower()
    return "secret" in e or "password" in e or "802-11-wireless-security" in e


def wifi_trouble(out, err):
    """Egy sikertelen WiFi-művelet oka röviden, magyarul."""
    e = ((err or "") + (out or "")).lower()
    if needs_password(err):
        return "Hibás jelszó"
    if "no network with ssid" in e or "could not be found" in e:
        return "Most nem látszik"
    if "timeout" in e or "timed out" in e:
        return "Nem válaszolt időben"
    return "Nem sikerült"


def bt_trouble(text):
    """Egy sikertelen Bluetooth-művelet oka röviden, magyarul."""
    e = (text or "").lower()
    if "not available" in e:
        return "Már nem látszik, keresd újra"
    if "authentication" in e or "already exists" in e:
        return "A párosítás nem sikerült"
    if "page-timeout" in e or "host is down" in e or "timed out" in e or "timeout" in e:
        return "Nem válaszol, kapcsold be"
    return "Nem sikerült"


# ------------------------------------------------------------------ Bluetooth
def parse_bt_devices(out):
    """`bluetoothctl devices [Paired|Connected]` → {MAC: név}."""
    res = {}
    for line in (out or "").splitlines():
        p = line.strip().split(" ", 2)
        if len(p) == 3 and p[0] == "Device":
            res[p[1].upper()] = p[2].strip()
    return res


def bt_list(all_devs, paired, conn):
    """[(mac, név, állapot)] – állapot: connected | paired | new. A név nélküli (csak
    MAC-et mutató) eszközök kimaradnak; sorrend: csatlakozott, párosított, új, név."""
    items = []
    for mac, name in all_devs.items():
        if not name or name.replace("-", ":").upper() == mac.upper():
            continue
        st = "connected" if mac in conn else "paired" if mac in paired else "new"
        items.append((mac, name, st))
    order = {"connected": 0, "paired": 1, "new": 2}
    items.sort(key=lambda x: (order[x[2]], x[1].lower()))
    return items


def bt_powered(out):
    """Be van-e kapcsolva a Bluetooth a `bluetoothctl show` kimenetéből; None, ha nem derül ki."""
    return "Powered: yes" in out if "Powered:" in (out or "") else None


def bt_kind(out):
    """Az eszköz fajtája a `bluetoothctl info` kimenetéből: speaker | headphones | keyboard | other."""
    icon = next((ln.split(":", 1)[1].strip() for ln in (out or "").splitlines() if ln.strip().startswith("Icon:")), "")
    if icon.startswith(("audio-head", "audio-ear")):
        return "headphones"
    return "speaker" if icon.startswith("audio-") else "keyboard" if icon == "input-keyboard" else "other"


def bt_devices(run):
    """(összes, párosított, csatlakozott) most ismert eszköz. Nem kapcsol be semmit, és nem keres."""
    def devs(*flt):
        _rc, out, _err = run(["bluetoothctl", "devices", *flt], 10)
        return parse_bt_devices(out)
    return devs(), devs("Paired"), devs("Connected")


def bt_scan_cmd():
    """A keresés parancsa: magától leáll, és ha megszakítják, a keresésnek is vége."""
    return ["bluetoothctl", "--timeout", str(BT_SCAN_SECONDS), "scan", "on"]


def bt_playing(out):
    """Szól-e épp valami Bluetooth-kimeneten (`pactl list short sinks`)."""
    return any("bluez" in ln and ln.rstrip().endswith("RUNNING") for ln in (out or "").splitlines())


def keep_order(shown, items):
    """A sorok sorrendje frissítéskor: ami már látszik, a helyén marad, az új a végére kerül. `items`: rendezett kulcsok."""
    return [*shown, *(k for k in items if k not in shown)]


def bt_connect_cmds(mac, paired):
    return ([] if paired else [["bluetoothctl", "pair", mac]]) + [
        ["bluetoothctl", "trust", mac], ["bluetoothctl", "connect", mac]]


def bt_run_all(run, cmds, timeout=30):
    """(ok, hibaüzenet) – az első hibánál megáll."""
    for c in cmds:
        rc, out, err = run(c, timeout)
        if rc != 0:
            return False, last_line(out, err)
    return True, ""


def bt_connect(run, mac, paired, switch_audio=None):
    """Párosítás (ha kell), megbízhatóvá tétel, csatlakozás; utána opcionálisan a
    hangkimenet átváltása (switch_audio(mac))."""
    ok, msg = bt_run_all(run, bt_connect_cmds(mac, paired))
    if ok and switch_audio is not None:
        time.sleep(1.5)
        switch_audio(mac)
    return ok, msg


def bt_disconnect(run, mac, switch_audio=None):
    ok, msg = bt_run_all(run, [["bluetoothctl", "disconnect", mac]])
    if ok and switch_audio is not None:
        time.sleep(0.5)
        switch_audio(None)
    return ok, msg


def bt_remove(run, mac):
    return bt_run_all(run, [["bluetoothctl", "remove", mac]])
