#!/usr/bin/env python3
"""Pi5 Touch Home – Bluetooth hangszóró automatikus újracsatlakoztatása indításkor.

Megvárja, amíg a PipeWire + WirePlumber készen áll és a BlueZ A2DP végpontok
beregisztrálódnak (különben az a2dp-sink profil 'Protocol not available' hibával
elhasal), majd csatlakozik a settings.json-ban megjegyzett eszközhöz, és ellenőrzi,
hogy a bluez_output sink tényleg létrejött-e. Ha bt_auto_switch engedélyezett,
átállítja a hangkimenetet + minden aktív streamet a Bluetooth hangszóróra.
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audio as pth_audio  # noqa: E402
import settings as pth_settings  # noqa: E402


def run(cmd, timeout=15):
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            cmd, capture_output=True, text=True, timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def wait_for_pipewire_a2dp(max_wait=20):
    """Megvárja, hogy a PipeWire-Pulse és WirePlumber teljesen felálljon."""
    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        rc1, out1, _ = run(["pactl", "list", "short", "sinks"], 4)
        rc2, out2, _ = run(["systemctl", "--user", "is-active", "wireplumber.service"], 4)
        if rc1 == 0 and out1.strip() and rc2 == 0 and out2.strip() == "active":
            # A WirePlumber indítása után pár mp kell az A2DP MediaEndpoint regisztrációhoz
            time.sleep(4)
            return True
        time.sleep(1.5)
    return False


def main():
    cfg = pth_settings.load()
    aud = cfg.get("audio") or {}
    mac = (aud.get("bt_last_mac") or "").strip()
    if not mac:
        return 0
    auto_switch = bool(aud.get("bt_auto_switch", True))

    wait_for_pipewire_a2dp(20)
    run(["bluetoothctl", "power", "on"], 10)
    run(["bluetoothctl", "trust", mac], 10)

    # Csatlakozás és A2DP bluez_output sink ellenőrzése (ha csak részlegesen
    # csatlakozott A2DP nélkül, újrapróbálja a connect-et, hogy a hangprofil is felépüljön!)
    got_sink = False
    for attempt in range(6):
        st = pth_audio.get_audio_state()
        if st["bt_sink"]:
            got_sink = True
            break
        run(["bluetoothctl", "connect", mac], 20)
        for _ in range(6):
            time.sleep(0.7)
            st = pth_audio.get_audio_state()
            if st["bt_sink"]:
                got_sink = True
                break
        if got_sink:
            break
        time.sleep(3 if attempt < 2 else 5)

    if got_sink and auto_switch:
        pth_audio.switch_output("bt", bt_mac=mac)
    return 0


if __name__ == "__main__":
    sys.exit(main())
