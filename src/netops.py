#!/usr/bin/env python3
"""Pi5 Touch Home – WiFi (nmcli) és Bluetooth (bluetoothctl) műveletek a Beállítások ›
Hálózat oldalhoz. GTK nélkül: a kimenetek feldolgozása tiszta függvény (unittest), a
parancsokat a hívó által adott run(cmd, timeout) futtatja – mindig háttérszálon.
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


def wifi_radio_enabled():
    """Igaz, ha a WiFi rádió be van kapcsolva (`nmcli radio wifi`)."""
    import subprocess
    try:
        r = subprocess.run(
            ["nmcli", "radio", "wifi"],
            capture_output=True, text=True, timeout=2.0,
        )
        if r.returncode == 0:
            return r.stdout.strip().lower() == "enabled"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return True


def wifi_device(out):
    """(be van-e kapcsolva a WiFi, van-e kábeles kapcsolat) az `nmcli -t -f TYPE,STATE device` kimenetéből."""
    rows = [ln.strip().partition(":")[::2] for ln in (out or "").splitlines()]
    return any(t == "wifi" and s != "unavailable" for t, s in rows), ("ethernet", "connected") in rows


def radio_state(connected, powered, expected=True):
    """A felső sor WiFi- vagy Bluetooth-gombja: ok | off (ki van kapcsolva) | lost (kapcsolatnak kellene lennie, de
    nincs). `powered`: None, amíg nem tudjuk; `expected`: kell-e a kapcsolat (nincs kábel, van megjegyzett eszköz)."""
    if connected or powered is None or (powered and not expected):
        return "ok"
    return "lost" if powered else "off"


def wifi_summary(ssid, signal):
    """Egysoros magyar WiFi-összefoglaló (kezdőlap és Beállítások bal sáv)."""
    return f"{ssid} {int(signal or 0)}%" if ssid else "Nincs kapcsolat"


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
    return "secrets" in e or "password" in e or "802-11-wireless-security" in e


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


def bt_devices(run, scan=False):
    """(összes, párosított, csatlakozott) eszközök; scan=True: 8 mp keresés előtte."""
    run(["bluetoothctl", "power", "on"], 10)
    if scan:
        run(["bluetoothctl", "--timeout", str(BT_SCAN_SECONDS), "scan", "on"], 20)

    def devs(*flt):
        _rc, out, _err = run(["bluetoothctl", "devices", *flt], 10)
        return parse_bt_devices(out)
    return devs(), devs("Paired"), devs("Connected")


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
