#!/usr/bin/env python3
"""Pi5 Touch Home – alapértelmezett fájltípus-társítások (~/.config/mimeapps.list).

Beállítja a labwc alatti önálló GTK alkalmazásokhoz (GNOME nélkül is) a mappa,
kép, PDF, szöveg és videó MIME-társításokat:
  - inode/directory → org.gnome.Nautilus.desktop
  - image/*         → org.gnome.Loupe.desktop (vagy org.gnome.eog.desktop)
  - PDF             → org.gnome.Papers.desktop (vagy org.gnome.Evince.desktop)
  - szöveg          → org.gnome.TextEditor.desktop
  - videó           → mpv.desktop
"""
import configparser
import os
import sys
import tempfile

DEFAULT_APP_DIRS = (
    "/usr/share/applications",
    "/usr/local/share/applications",
    "/var/lib/snapd/desktop/applications",
)

CORE_IMAGE_MIMES = (
    "image/apng",
    "image/avif",
    "image/bmp",
    "image/gif",
    "image/heic",
    "image/jpeg",
    "image/jxl",
    "image/png",
    "image/svg+xml",
    "image/tiff",
    "image/webp",
)

CORE_PDF_MIMES = (
    "application/pdf",
    "application/x-pdf",
    "application/x-bzpdf",
    "application/x-gzpdf",
    "application/x-xzpdf",
    "application/x-ext-pdf",
)

CORE_TEXT_MIMES = (
    "text/plain",
    "text/markdown",
    "text/x-log",
    "text/csv",
    "application/x-zerosize",
    "application/x-shellscript",
)

CORE_VIDEO_MIMES = (
    "video/mp4",
    "video/x-matroska",
    "video/mkv",
    "video/webm",
    "video/x-msvideo",
    "video/avi",
    "video/quicktime",
    "video/mpeg",
    "video/ogg",
    "video/x-flv",
    "video/3gpp",
    "video/x-ms-wmv",
    "video/mp2t",
    "application/x-matroska",
)


def default_app_dirs(home_dir=None):
    """Alapértelmezett .desktop keresési útvonalak."""
    home = os.path.expanduser(home_dir or "~")
    return [os.path.join(home, ".local/share/applications"), *DEFAULT_APP_DIRS]


def find_desktop(desktop_id, app_dirs=None):
    """Visszaadja a .desktop fájl teljes útvonalát, ha létezik, különben None."""
    for d in app_dirs if app_dirs is not None else default_app_dirs():
        p = os.path.join(d, desktop_id)
        if os.path.isfile(p):
            return p
    return None


def desktop_mimetypes(desktop_path):
    """Kiolvassa a [Desktop Entry] MimeType= listáját egy .desktop fájlból."""
    if not desktop_path or not os.path.isfile(desktop_path):
        return []
    try:
        with open(desktop_path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    in_entry = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("["):
            in_entry = (s == "[Desktop Entry]")
            continue
        if in_entry and s.startswith("MimeType="):
            raw = s.split("=", 1)[1]
            return [m.strip() for m in raw.split(";") if m.strip()]
    return []


def desired_associations(app_dirs=None):
    """Összeállítja a telepített appok alapján a kívánt MIME → desktop_id leképezést."""
    dirs = app_dirs if app_dirs is not None else default_app_dirs()
    mapping = {}

    if find_desktop("org.gnome.Nautilus.desktop", dirs):
        mapping["inode/directory"] = "org.gnome.Nautilus.desktop"

    img_app = next(
        ((did, p) for did in ("org.gnome.Loupe.desktop", "org.gnome.eog.desktop")
         if (p := find_desktop(did, dirs))),
        None,
    )
    if img_app:
        did, path = img_app
        mimes = [
            m for m in desktop_mimetypes(path)
            if m.startswith("image/") and not m.startswith("image/vnd.djvu")
        ]
        for m in CORE_IMAGE_MIMES:
            if m not in mimes:
                mimes.append(m)
        for m in mimes:
            mapping[m] = did

    pdf_app = next(
        ((did, p) for did in ("org.gnome.Papers.desktop", "org.gnome.Evince.desktop")
         if (p := find_desktop(did, dirs))),
        None,
    )
    if pdf_app:
        did, path = pdf_app
        mimes = [m for m in desktop_mimetypes(path) if "pdf" in m.lower()]
        for m in CORE_PDF_MIMES:
            if m not in mimes:
                mimes.append(m)
        for m in mimes:
            mapping[m] = did

    if find_desktop("org.gnome.TextEditor.desktop", dirs):
        for m in CORE_TEXT_MIMES:
            mapping[m] = "org.gnome.TextEditor.desktop"

    mpv_path = find_desktop("mpv.desktop", dirs)
    if mpv_path:
        mimes = [
            m for m in desktop_mimetypes(mpv_path)
            if m.startswith("video/") or m in ("application/x-matroska", "application/ogg")
        ]
        for m in CORE_VIDEO_MIMES:
            if m not in mimes:
                mimes.append(m)
        for m in mimes:
            mapping[m] = "mpv.desktop"

    return mapping


def _atomic_write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp",
                               dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def apply_mimeapps(mimeapps_path=None, home_dir=None, app_dirs=None):
    """Beírja a kívánt társításokat a mimeapps.list [Default Applications] szakaszába.

    A meglévő egyéb szekciókat és más MIME-típusokat megtartja. Visszaadja, hogy változott-e.
    """
    home = os.path.expanduser(home_dir or "~")
    path = mimeapps_path or os.path.join(home, ".config/mimeapps.list")
    dirs = app_dirs if app_dirs is not None else default_app_dirs(home)
    want = desired_associations(dirs)
    if not want:
        return False

    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                cp.read_file(f, source=path)
        except (configparser.Error, OSError) as e:
            print(f"mime_defaults: hibás {path} ({e}), alapállapotról újraépítve", file=sys.stderr)
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            cp.optionxform = str

    sec = "Default Applications"
    if not cp.has_section(sec):
        cp.add_section(sec)

    changed = False
    for mime, did in want.items():
        if cp.get(sec, mime, fallback=None) != did:
            cp.set(sec, mime, did)
            changed = True

    if not changed:
        return False

    import io
    buf = io.StringIO()
    cp.write(buf, space_around_delimiters=False)
    _atomic_write(path, buf.getvalue())
    return True


def _cli(argv):
    cmd = argv[1] if len(argv) > 1 else "apply"
    mimeapps = None
    home = None
    i = 2
    while i + 1 < len(argv):
        if argv[i] == "--mimeapps":
            mimeapps = argv[i + 1]
            i += 2
        elif argv[i] == "--home":
            home = argv[i + 1]
            i += 2
        else:
            return 64
    if cmd == "apply":
        changed = apply_mimeapps(mimeapps_path=mimeapps, home_dir=home)
        print("changed" if changed else "unchanged")
        return 0
    if cmd == "dump":
        for k, v in sorted(desired_associations(default_app_dirs(home)).items()):
            print(f"{k}={v}")
        return 0
    return 64


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
