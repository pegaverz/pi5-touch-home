#!/usr/bin/env python3
"""Pi5 Touch Home – Chromium beállítások és PWA → natív fejléc / ikon segédek.

GTK nélkül importálható és egységtesztelhető:
  - ensure_chromium_prefs(): friss telepítésen is létrehozza / frissíti a
    Chromium Default/Preferences fájlt (`custom_chrome_frame=False`,
    visszaállítási sáv elnyomása, magyar oldalnyelv).
  - read_pwa_start_urls(): kiolvassa a telepített Chromium PWA-k (--app-id=...)
    start_url címét a Sync Data/LevelDB protobuf rekordjaiból.
  - rewrite_pwa_desktop(): az `--app-id=<id>` indítást `--app=<start_url>`-re
    írja át (így a Chromium tiszteletben tartja a `custom_chrome_frame=False`
    beállítást és a mi 44 dp-s labwc fejlécünket kapja dupla sáv nélkül), és
    megadja az Appváltó / fejléc számára a pontos Wayland `app_id`-t.
"""
import json
import os
import re
import tempfile

import settings as pth_settings

DEFAULT_STATE_PATH = "~/.config/chromium/Local State"
DEFAULT_PREFS_PATH = os.path.expanduser(
    "~/.config/chromium/Default/Preferences"
)
DEFAULT_PROFILE_BASE = os.path.expanduser(
    "~/.config/chromium"
)
_APP_ID_FLAG_RE = re.compile(r"--app-id=([a-z]{32})\b")
_PROFILE_FLAG_RE = re.compile(r"--profile-directory=(\S+)")
_KEY_RE = re.compile(rb"web_apps-dt-([a-z]{32})")
# FreeDesktop Desktop Entry Exec fenntartott karakterek (idézőjelbe teendő, ha előfordul)
_EXEC_RESERVED = set(" \t\n\"'\\><~|&;$*?#()`")


def quote_exec_arg(arg):
    """Desktop Entry Exec argumentum szabványos idézőjelezése (pl. '?' miatt a libsfdo-nak)."""
    s = str(arg or "").replace("%", "%%")
    if not s or any(c in _EXEC_RESERVED for c in s):
        escaped = s.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
        return f'"{escaped}"'
    return s


def ensure_background_mode(state_path=None):
    """Engedélyezi a Chromium háttérmódját (Local State): enélkül az ablak nélküli előtöltés azonnal kilép."""
    p = os.path.expanduser(state_path or DEFAULT_STATE_PATH)
    d = {}
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        return False        # sérült vagy olvashatatlan: a Chromium dolga, nem írjuk felül
    if not isinstance(d, dict):
        return False
    bg = d.get("background_mode")
    if isinstance(bg, dict) and bg.get("enabled") is True:
        return True
    d["background_mode"] = {**(bg if isinstance(bg, dict) else {}), "enabled": True}
    pth_settings.atomic_write(p, json.dumps(d), mode=0o600)
    return True


def ensure_chromium_prefs(pref_path=None):
    """Létrehozza vagy frissíti a Chromium Preferences fájlt (rendszer címsor + magyar nyelv)."""
    p = os.path.expanduser(pref_path or DEFAULT_PREFS_PATH)
    parent = os.path.dirname(p)
    if parent:
        os.makedirs(parent, exist_ok=True)
    d = {}
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                d = loaded
        except (OSError, ValueError):
            d = {}

    browser = d.setdefault("browser", {})
    if not isinstance(browser, dict):
        browser = {}
        d["browser"] = browser
    browser["custom_chrome_frame"] = False
    browser["session_restore_infobar_times_shown"] = 99

    prof = d.setdefault("profile", {})
    if not isinstance(prof, dict):
        prof = {}
        d["profile"] = prof
    prof["exit_type"] = "Normal"

    sess = d.setdefault("session", {})
    if not isinstance(sess, dict):
        sess = {}
        d["session"] = sess
    sess["restore_on_startup"] = 5

    intl = d.setdefault("intl", {})
    if not isinstance(intl, dict):
        intl = {}
        d["intl"] = intl
    intl["accept_languages"] = "hu-HU,hu,en-US,en"
    intl["selected_languages"] = "hu-HU,hu,en-US,en"

    fd, tmp = tempfile.mkstemp(prefix=".Preferences.", suffix=".tmp", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f)
        try:
            mode = os.stat(p).st_mode & 0o7777
        except OSError:
            mode = 0o600
        os.chmod(tmp, mode)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return p


def _read_varint(buf, pos):
    val = 0
    shift = 0
    while pos < len(buf) and shift < 35:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
    return None, pos


def extract_start_url_from_chunk(chunk):
    """Egy `web_apps-dt-<id>` utáni bájtszeletből kinyeri a protobuf `start_url` mezőt."""
    n = len(chunk)
    for i in range(min(n, 64)):
        if chunk[i] != 0x0A:
            continue
        length, pos = _read_varint(chunk, i + 1)
        if length is None or length < 8 or length > 1024 or pos + length > n:
            continue
        raw = chunk[pos:pos + length]
        if raw.startswith((b"http://", b"https://")):
            try:
                url = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if pth_settings.safe_url(url):
                return url
    return None


def read_pwa_start_urls(profile_dir=None):
    """Beolvassa a Chromium profil LevelDB-jéből az `{app_id: start_url}` szótárt."""
    base = os.path.expanduser(profile_dir or os.path.join(DEFAULT_PROFILE_BASE, "Default"))
    ldb_dir = os.path.join(base, "Sync Data", "LevelDB")
    if not os.path.isdir(ldb_dir):
        return {}
    files = []
    try:
        for fn in os.listdir(ldb_dir):
            if fn.endswith((".ldb", ".log")):
                full = os.path.join(ldb_dir, fn)
                try:
                    files.append((os.path.getmtime(full), full))
                except OSError:
                    pass
    except OSError:
        return {}
    files.sort()
    out = {}
    for _mtime, path in files:
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            continue
        for m in _KEY_RE.finditer(data):
            aid = m.group(1).decode("ascii")
            url = extract_start_url_from_chunk(data[m.end():m.end() + 512])
            if url:
                out[aid] = url
    return out


def wayland_app_id_for_url(url, profile_dir="Default"):
    """A Chromium `--app=<url>` ablakának Wayland `app_id`-je az adott profillal."""
    base = pth_settings.webapp_app_id(url)
    if not base:
        return None
    prof = (profile_dir or "Default").strip() or "Default"
    if prof == "Default":
        return base
    return base[:-len("-Default")] + f"-{prof}"


def rewrite_pwa_desktop_lines(lines, start_urls, icon_path=None, sync_mark="X-Pi5TouchHome-Sync=true"):
    """Átírja egy Chromium PWA `.desktop` sorait:
    - ha az `Exec=` `--app-id=<32>`-t tartalmaz és ismert a `start_url`, átállítja `--app=<start_url>`-re,
      hogy a Chromium a `custom_chrome_frame=false` szerinti labwc fejlécet használja;
    - frissíti az `Icon=` és `StartupWMClass=` mezőket és hozzáadja a `sync_mark`-ot.
    Visszaad: `(new_lines, url_app_id_or_None)`.
    """
    url_app_id = None
    exec_line = next((ln for ln in lines if ln.startswith("Exec=")), "")
    m_id = _APP_ID_FLAG_RE.search(exec_line)
    start_url = start_urls.get(m_id.group(1)) if m_id else None
    m_prof = _PROFILE_FLAG_RE.search(exec_line)
    prof_name = m_prof.group(1).strip('"\'') if m_prof else "Default"
    if start_url:
        url_app_id = wayland_app_id_for_url(start_url, profile_dir=prof_name)

    out = []
    has_wm_class = False
    for ln in lines:
        if icon_path and ln.startswith("Icon="):
            ln = "Icon=" + icon_path
        elif start_url and ln.startswith("Exec="):
            arg = quote_exec_arg(f"--app={start_url}")
            ln = _APP_ID_FLAG_RE.sub(lambda _m, _a=arg: _a, ln, count=1)
        elif url_app_id and ln.startswith("StartupWMClass="):
            ln = f"StartupWMClass={url_app_id}"
            has_wm_class = True
        if ln == sync_mark:
            continue
        out.append(ln)
        if ln == "[Desktop Entry]":
            out.append(sync_mark)
    if url_app_id and not has_wm_class:
        out.append(f"StartupWMClass={url_app_id}")
    return out, url_app_id


def build_alias_desktop_lines(lines, url_app_id, sync_mark="X-Pi5TouchHome-Sync=true",
                              alias_mark="X-Pi5TouchHome-Alias=true"):
    """NoDisplay=true kísérő `.desktop` a `url_app_id.desktop` néven (labwc fejlécikon + Appváltó)."""
    out = []
    seen_nodisp = False
    for ln in lines:
        if ln == alias_mark or ln.startswith("NoDisplay="):
            if ln.startswith("NoDisplay="):
                seen_nodisp = True
                out.append("NoDisplay=true")
            continue
        if ln.startswith("StartupWMClass="):
            out.append(f"StartupWMClass={url_app_id}")
            continue
        out.append(ln)
        if ln == "[Desktop Entry]":
            out.append(alias_mark)
            if not seen_nodisp:
                out.append("NoDisplay=true")
                seen_nodisp = True
    if not seen_nodisp:
        out.append("NoDisplay=true")
    return out
