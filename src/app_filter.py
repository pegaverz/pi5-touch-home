#!/usr/bin/env python3
"""Pi5 Touch Home – alkalmazáslista-szűrő az Összes app nézethez és csempeválasztóhoz.

Kiszűri a rendszereszközöket, a Firefoxot, a belső/teljes Waydroid indítókat
és a letiltott gyári Android alkalmazásokat (valamint az Android Fájlok ikont,
amelyet nem tiltunk le a fájlválasztó miatt, de rejtünk), miközben láthatóan
tartja a Play Áruházat, az Android Beállításokat, az önálló GTK alap appokat
és a gazda által telepített vagy visszakapcsolt alkalmazásokat.
"""
import os
import re

import android as pth_android

CORE_ANDROID_LAUNCHER_PACKAGES = frozenset({
    "com.android.vending",
    "com.android.settings",
})

HIDDEN_INTERNAL_ANDROID_PACKAGES = frozenset({
    "com.android.documentsui",
    "com.android.inputmethod.latin",
    "com.google.android.gms",
    "com.google.android.gsf",
    "org.lineageos.trebuchet",
    "com.android.launcher3",
})

_FIREFOX_RE = re.compile(r"^(?:org\.mozilla\.)?firefox(?:[._-].*)?\.desktop$")
_SYSTEM_ID_RE = re.compile(
    r"^(?:"
    r"gnome-.*-panel|"
    r"org\.freedesktop\.ibus\..*|"
    r"ibus-.*|"
    r"org\.gnome\.evolution-.*|"
    r"org\.gnome\.shell\..*|"
    r"org\.gnome\.goa-.*|"
    r"org\.gnome\.onlineaccounts.*|"
    r"python3(?:\.\d+)*|"
    r"software-properties-.*|"
    r"snap-store.*|"
    r"xdg-desktop-portal.*|"
    r"fcitx.*"
    r")\.desktop$"
)

_HIDDEN_SYSTEM_IDS = frozenset({
    "apport-gtk.desktop",
    "bluetooth-sendto.desktop",
    "chromium_daemon.desktop",
    "gcr-prompter.desktop",
    "gcr-viewer.desktop",
    "geoclue-demo-agent.desktop",
    "gnome-language-selector.desktop",
    "htop.desktop",
    "im-config.desktop",
    "info.desktop",
    "io.snapcraft.sessionagent.desktop",
    "nautilus-autorun-software.desktop",
    "nm-connection-editor.desktop",
    "orca.desktop",
    "org.gnome.baobab.desktop",
    "org.gnome.characters.desktop",
    "org.gnome.diskutility.desktop",
    "org.gnome.font-viewer.desktop",
    "org.gnome.logs.desktop",
    "org.gnome.ptyxis.desktop",
    "org.gnome.resources.desktop",
    "org.gnome.seahorse.application.desktop",
    "org.gnome.settings.desktop",
    "org.gnome.sysprof.desktop",
    "org.gnome.tecla.desktop",
    "org.gnome.terminal.desktop",
    "org.gnome.terminal.preferences.desktop",
    "org.gnome.yelp.desktop",
    "org.gnome.zenity.desktop",
    "rygel.desktop",
    "snap-handle-link.desktop",
    "update-manager.desktop",
    "user-dirs-update-gtk.desktop",
    "vim.desktop",
    "nvim.desktop",
})

_SYSTEM_CATEGORIES = frozenset({
    "Settings",
    "DesktopSettings",
    "HardwareSettings",
    "PackageManager",
    "Documentation",
    "Profiling",
    "Debugger",
    "ConsoleOnly",
})

_USER_APP_CATEGORIES = frozenset({
    "AudioVideo",
    "Video",
    "Audio",
    "Game",
    "Network",
    "WebBrowser",
    "Office",
    "Graphics",
    "Education",
    "FileManager",
    "TerminalEmulator",
})


def is_hidden_app(desktop_id, categories="", filename="", should_show=True, cfg=None):
    """Igaz, ha a megadott .desktop bejegyzést el kell rejteni az app-listákból."""
    aid = str(desktop_id or "").strip()
    lid = aid.lower()
    if not lid:
        return True

    if lid == "pi5-touch-home-return.desktop":
        return True
    if _FIREFOX_RE.match(lid):
        return True
    if lid in ("waydroid.desktop", "waydroid.app.install.desktop", "waydroid.market.desktop"):
        return True

    if lid.startswith("waydroid.") and lid.count(".") > 1:
        pkg = aid[len("waydroid."):].removesuffix(".desktop")
        keep = set(((cfg or {}).get("android") or {}).get("keep_enabled_apps") or [])
        if pkg in pth_android.DEFAULT_DISABLED_MAP and pkg not in keep:
            return True
        if pkg in HIDDEN_INTERNAL_ANDROID_PACKAGES:
            return True
        if pkg in CORE_ANDROID_LAUNCHER_PACKAGES or pkg in keep:
            return False
        return not bool(should_show)

    if not should_show:
        return True

    if lid in _HIDDEN_SYSTEM_IDS or _SYSTEM_ID_RE.match(lid):
        return True

    fn = str(filename or "")
    is_user_local = "/.local/share/applications/" in fn.replace(os.sep, "/")
    if not is_user_local:
        cats = {c.strip() for c in str(categories or "").split(";") if c.strip()}
        if cats & _SYSTEM_CATEGORIES:
            return True
        if "System" in cats and not (cats & _USER_APP_CATEGORIES):
            return True

    return False


def should_show_app_info(app_info, cfg=None):
    """Gio.AppInfo szűrése az Összes app nézethez és a Linux appválasztóhoz."""
    aid = app_info.get_id() or ""
    cats = app_info.get_categories() if hasattr(app_info, "get_categories") else ""
    fn = app_info.get_filename() if hasattr(app_info, "get_filename") else ""
    return not is_hidden_app(
        aid,
        categories=cats or "",
        filename=fn or "",
        should_show=bool(app_info.should_show()),
        cfg=cfg,
    )
