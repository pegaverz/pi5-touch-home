#!/usr/bin/env python3
"""Pi5 Touch Home – a Home Assistant kapcsolat bekötése a felületbe (GLib, GTK nélkül).

A kapcsolat az app.ha objektum (ha_client.HomeAssistant). Csak akkor jön létre, ha be van
állítva, vagy ha a gazda megnyitja a beállítását: addig sem modul, sem szál nem töltődik be.
"""
import threading

from gi.repository import Gio, GLib

import settings as pth_settings


def address(cfg):
    return (cfg.get("home_assistant") or {}).get("address") or ""


def _create(app, log):
    import ha_client
    if getattr(app, "ha", None) is None:
        app.ha = ha_client.HomeAssistant(
            dispatch=lambda fn: GLib.idle_add(lambda: (fn(), False)[1]), log=log)
    return app.ha


def get(app, log=None):
    """Az app kapcsolata; első híváskor jön létre (még nem indul el)."""
    return getattr(app, "ha", None) or _create(app, log)


def start(app, cfg, log=None):
    """(Újra)indítás a mentett címmel és kulccsal; ha valamelyik hiányzik, minden leáll."""
    ha = get(app, log)
    ha.start(address(cfg))
    if ha.snapshot["status"] != "off" and getattr(app, "ha_net", None) is None:
        app.ha_net = Gio.NetworkMonitor.get_default()
        app.ha_net.connect("network-changed", lambda *_: app.ha.network_changed())


def start_later(app, cfg, log=None):
    """Induláskor: a modul betöltése háttérszálon, hogy a Kezdőlapot ne akassza meg."""
    if not address(cfg):
        return

    def load():
        import ha_client  # noqa: F401
        GLib.idle_add(lambda: (start(app, cfg, log), False)[1])
    threading.Thread(target=load, name="ha-load", daemon=True).start()


def save_address(cfg, addr):
    cfg.setdefault("home_assistant", {})["address"] = addr
    pth_settings.save(cfg)
