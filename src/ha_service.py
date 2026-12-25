#!/usr/bin/env python3
"""Pi5 Touch Home – a Home Assistant kapcsolat bekötése a felületbe (GLib, GTK nélkül).

A kapcsolat az app.ha objektum (ha_client.HomeAssistant). Csak akkor jön létre, ha van mentett
kulcs, vagy ha a gazda megnyitja a beállítását: addig sem modul, sem szál nem töltődik be.
"""
import threading

from gi.repository import Gio, GLib

import settings as pth_settings


def address(cfg):
    """A közös cím a kapcsolathoz (a webcím útvonala nélkül)."""
    import ha_store
    return ha_store.normalize_address(pth_settings.ha_url(cfg)) or ""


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
    sync_panel(app)
    if ha.snapshot["status"] != "off" and getattr(app, "ha_net", None) is None:
        app.ha_net = Gio.NetworkMonitor.get_default()
        app.ha_net.connect("network-changed", lambda *_: app.ha.network_changed())


def sync_panel(app):
    """Az Otthon gomb és ablak csak mentett kulcs mellett él; a sáv is ezt követi."""
    panel = getattr(app, "home_panel", None)
    if pth_settings.has_ha_token():
        if panel is None and getattr(app, "win", None) is not None:
            import home_panel
            app.home_panel = home_panel.HomePanel(app, app.ha)
    elif panel is not None:
        app.home_panel = None
        panel.forget()
    if hasattr(app, "apply_nav_align"):
        app.apply_nav_align()


def clear_token(app):
    app.ha.clear_token()
    sync_panel(app)


def start_later(app, cfg, log=None):
    """Induláskor: a modul betöltése háttérszálon, hogy a Kezdőlapot ne akassza meg."""
    if not pth_settings.has_ha_token() or not address(cfg):
        return

    def load():
        import ha_client  # noqa: F401
        GLib.idle_add(lambda: (start(app, cfg, log), False)[1])
    threading.Thread(target=load, name="ha-load", daemon=True).start()


def save_address(app, cfg, addr):
    """A közös cím mentése. Az Otthon csempe és a dokk-ikonja is ezt követi."""
    if addr == pth_settings.ha_url(cfg):
        return
    cfg["home_assistant_url"] = addr
    mgr = getattr(app, "tiles_mgr", None)
    if mgr is not None:
        mgr._save_and_sync("Cím mentve")
    else:
        pth_settings.save(cfg)
