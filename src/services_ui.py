#!/usr/bin/env python3
"""Pi5 Touch Home – Szolgáltatások menü és aloldalak (Beállítások › Szolgáltatások).

Oldalak (mindegyik egységes: állapot, ki/be kapcsoló, kapcsolódási adatok, beállítások):
  services     – Szolgáltatások főlista (4 elem)
  svc_speaker  – 1. Bemondások (hálózati hangszóró, speaker.py, :8124 API)
  svc_smb      – 2. Fájlmegosztás (SMB és ~/Könyvtár)
  svc_vnc      – 3. Távoli képernyő (VNC – kizárólag SSH-alagúton, 127.0.0.1:5900)
  svc_ssh      – 4. SSH (távoli belépés, jelszavas mód, kulcskezelés, párosítási mód)

Nincs „Frissítés” gomb: minden oldal láthatóság közben automatikusan frissül.
Root műveletek kizárólag a pi5-touch-home-root segéden keresztül futnak.
"""
import base64
import binascii
import datetime
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

import settings as pth_settings  # noqa: E402
import speaker as pth_speaker  # noqa: E402

SERVICE_PAGES = {"services", "svc_speaker", "svc_smb", "svc_vnc", "svc_ssh"}

KEY_TYPE_LABELS = {
    "ssh-ed25519": "ED25519",
    "ssh-rsa": "RSA",
    "ecdsa-sha2-nistp256": "ECDSA-256",
    "ecdsa-sha2-nistp384": "ECDSA-384",
    "ecdsa-sha2-nistp521": "ECDSA-521",
    "sk-ssh-ed25519@openssh.com": "ED25519-SK",
    "sk-ecdsa-sha2-nistp256@openssh.com": "ECDSA-SK",
}

SSH_KEYS_META = os.path.expanduser("~/.config/pi5-touch-home/ssh-keys-meta.json")
SSHD_DROPIN_PATH = "/etc/ssh/sshd_config.d/10-pi5-touch-home.conf"
SSH_PAIR_PATH = "/var/lib/pi5-touch-home/ssh-pairing"
SMB_MIN_PASSWORD = 8
SPEAKER_SCRIPT = os.environ.get("PTH_SPEAKER_SCRIPT", "/opt/pi5-touch-home/speaker.py")


# ======================================================================
# Segédfüggvények (UI-tól független háttérlogika)
# ======================================================================
def _run(cmd, timeout=8, input_text=None):
    try:
        r = subprocess.run(
            cmd, input=input_text, capture_output=True, text=True, timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def _lbl(text="", css=(), xalign=0.0, **kw):
    return Gtk.Label(label=text, css_classes=list(css), xalign=xalign, **kw)


def _wrap_lbl(text="", css=("info-s", "mono"), **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=0.0,
        wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
        width_chars=1, max_width_chars=1, **kw,
    )


def _line_lbl(text="", css=("info-s", "mono"), **kw):
    return Gtk.Label(
        label=text, css_classes=list(css), xalign=0.0,
        ellipsize=Pango.EllipsizeMode.END,
        width_chars=1, max_width_chars=1, **kw,
    )


def _sect(title, box):
    box.append(_line_lbl(title, ("key", "mono", "sect")))


_IP_CACHE = (0.0, None)


def current_ip(use_cache=False):
    global _IP_CACHE
    now_m = time.monotonic()
    if use_cache and _IP_CACHE[1] is not None and now_m - _IP_CACHE[0] < 10.0:
        return _IP_CACHE[1]
    rc, out, _ = _run(["hostname", "-I"], 4)
    ips = out.split() if rc == 0 else []
    ip = ips[0] if ips else None
    _IP_CACHE = (now_m, ip)
    return ip


def conn_target(ip=Ellipsis):
    """(felhasználó, IP, gépnév, cél) a kapcsolódási szövegekhez. Soha nem indít
    alfolyamatot, a fő szálon is hívható: IP nélkül a legutóbb lekérdezett címet adja
    (ezt az oldalak háttérszálas frissítése tölti a current_ip()-vel)."""
    if ip is Ellipsis:
        ip = _IP_CACHE[1]
    host = pth_settings.safe_hostname()
    user = pth_settings.login_user("felhasznalo")
    return user, ip, host, (ip or f"{host}.local")


# ---------------- VNC ----------------
def detect_vnc_clients():
    """Aktív VNC nézők száma (127.0.0.1:5900 established TCP kapcsolatok)."""
    demo = os.environ.get("PTH_DEMO_VNC_CLIENTS")
    if demo is not None and demo.strip().isdigit():
        return int(demo.strip())
    rc, out, _ = _run(["ss", "-H", "-tn", "state", "established", "sport = :5900"], 4)
    if rc != 0:
        return 0
    return sum(1 for ln in out.splitlines() if ln.strip())


def is_wayvnc_running():
    demo = os.environ.get("PTH_DEMO_VNC_RUNNING")
    if demo is not None:
        return demo.strip() in ("1", "true", "yes")
    user = pth_settings.login_user()
    cmd = ["pgrep", "-u", user, "-x", "wayvnc"] if user else ["pgrep", "-x", "wayvnc"]
    rc, _o, _e = _run(cmd, 4)
    return rc == 0


# ---------------- SSH kulcsok és ujjlenyomatok ----------------
def _split_ssh_key_line(line):
    """Kinyeri egy authorized_keys / .pub sorból a (key_type, key_blob, comment) hármast."""
    s = line.strip()
    if not s or s.startswith("#"):
        return None
    parts = s.split()
    for i, tok in enumerate(parts):
        if tok in KEY_TYPE_LABELS and i + 1 < len(parts):
            ktype = tok
            kblob = parts[i + 1]
            comment = " ".join(parts[i + 2:]).strip()
            return ktype, kblob, comment
    return None


def _key_id(key_type, key_blob):
    return hashlib.sha256(f"{key_type} {key_blob}".encode("utf-8")).hexdigest()[:16]


_KEY_BLOB_RE = re.compile(r"^[A-Za-z0-9+/]+={0,3}$")
MAX_PUB_FILE_BYTES = 64 * 1024


def validate_pub_key_line(line):
    """Ellenőrzi, hogy egy sor érvényes OpenSSH nyilvános kulcs-e, és visszaadja a
    kanonikus `típus blob megjegyzés` formáját (csak ez kerülhet az authorized_keys-be).

    A sor az ismert kulcstípussal kell kezdődjön: az opciós sorokat (command=, from=,
    environment=, permitopen=…) elutasítja. A blob base64, a benne kódolt típus egyezik,
    a megjegyzésben csak nyomtatható karakter marad; végül ssh-keygen -lf - is ellenőrzi."""
    bad = (False, "", "", "", "")
    s = line.strip()
    if not s or s.startswith("#"):
        return bad
    parts = s.split()
    if len(parts) < 2 or parts[0] not in KEY_TYPE_LABELS:
        return bad
    ktype, kblob = parts[0], parts[1]
    if not _KEY_BLOB_RE.match(kblob):
        return bad
    try:
        raw = base64.b64decode(kblob, validate=True)
        n = int.from_bytes(raw[:4], "big")
        if n < 1 or raw[4:4 + n].decode("ascii") != ktype:
            return bad
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return bad
    comment = " ".join(parts[2:])
    comment = "".join(ch for ch in comment if ch.isprintable())[:200].strip()
    cleaned = f"{ktype} {kblob} {comment}".strip()
    rc, _out, _err = _run(["ssh-keygen", "-lf", "-"], 5, input_text=cleaned + "\n")
    if rc != 0:
        return bad
    return True, ktype, kblob, comment, cleaned


def format_key_age(epoch):
    if not epoch:
        return "ismeretlen ideje"
    now_dt = datetime.datetime.now()
    dt = datetime.datetime.fromtimestamp(float(epoch))
    days = (now_dt.date() - dt.date()).days
    if days <= 0:
        return f"ma ({dt:%H:%M})"
    if days == 1:
        return "tegnap"
    if days < 14:
        return f"{days} napja"
    if days < 60:
        return f"{days // 7} hete"
    return f"{dt:%Y.%m.%d.} óta"


def _load_meta(meta_path):
    try:
        with open(meta_path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_meta(meta_path, data):
    try:
        os.makedirs(os.path.dirname(meta_path), exist_ok=True)
        tmp = meta_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, meta_path)
    except OSError:
        pass


def parse_authorized_keys(auth_path=None, meta_path=None):
    """Beolvassa az authorized_keys érvényes kulcsait metaadatokkal (hozzáadás ideje)."""
    p = auth_path or os.path.expanduser("~/.ssh/authorized_keys")
    mp = meta_path or SSH_KEYS_META
    keys = []
    if not os.path.isfile(p):
        return keys
    try:
        mtime = os.path.getmtime(p)
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return keys

    meta = _load_meta(mp)
    meta_dirty = False
    for idx, raw in enumerate(lines):
        parsed = _split_ssh_key_line(raw)
        if not parsed:
            continue
        ktype, kblob, comment = parsed
        kid = _key_id(ktype, kblob)
        entry = meta.get(kid)
        if not isinstance(entry, dict) or not entry.get("added_epoch"):
            meta[kid] = {"added_epoch": int(mtime)}
            meta_dirty = True
            added_ep = int(mtime)
        else:
            added_ep = int(entry["added_epoch"])
        keys.append({
            "index": idx,
            "id": kid,
            "type": ktype,
            "type_label": KEY_TYPE_LABELS.get(ktype, ktype),
            "blob": kblob,
            "comment": comment or "(névtelen kulcs)",
            "added_epoch": added_ep,
            "age_text": format_key_age(added_ep),
            "raw": raw,
        })
    if meta_dirty:
        _save_meta(mp, meta)
    return keys


def delete_authorized_key(key_blob, password_auth_enabled, auth_path=None):
    """Töröl egy kulcsot az authorized_keys-ből. Az utolsó kulcsot jelszó nélkül nem engedi."""
    p = auth_path or os.path.expanduser("~/.ssh/authorized_keys")
    if not os.path.isfile(p):
        return False, "Nem található az authorized_keys fájl"
    keys = parse_authorized_keys(p)
    if len(keys) <= 1 and not password_auth_enabled:
        return False, "Az utolsó kulcs nem törölhető, amíg a jelszavas belépés ki van kapcsolva"
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError as e:
        return False, f"Olvasási hiba: {e}"
    kept = []
    removed = 0
    for ln in lines:
        parsed = _split_ssh_key_line(ln)
        if parsed and parsed[1] == key_blob:
            removed += 1
            continue
        kept.append(ln)
    if removed == 0:
        return False, "A kulcs már nem található a listában"
    try:
        tmp = p + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            if kept:
                f.write("\n".join(kept) + "\n")
        os.replace(tmp, p)
    except OSError as e:
        return False, f"Írási hiba: {e}"
    return True, "Kulcs törölve"


def list_pending_pub_files(ssh_dir=None):
    d = ssh_dir or os.path.join(pth_settings.library_dir(), "SSH")
    # symlinkelt mappát / fájlt nem követünk (csak a valódi Könyvtár/SSH tartalma számít)
    if os.path.islink(d) or not os.path.isdir(d):
        return []
    out = []
    try:
        for fn in sorted(os.listdir(d)):
            fp = os.path.join(d, fn)
            if fn.lower().endswith(".pub") and not os.path.islink(fp) and os.path.isfile(fp):
                out.append(fp)
    except OSError:
        pass
    return out


def import_pub_keys_from_dir(ssh_dir=None, auth_path=None, meta_path=None):
    """Beolvassa a ~/Könyvtár/SSH/*.pub fájlokat, ellenőrzi, duplikátumot kihagy, áthelyezi."""
    d = ssh_dir or os.path.join(pth_settings.library_dir(), "SSH")
    ap = auth_path or os.path.expanduser("~/.ssh/authorized_keys")
    mp = meta_path or SSH_KEYS_META
    files = list_pending_pub_files(d)
    res = {"files_found": len(files), "added": 0, "duplicates": 0, "moved": 0, "invalid_files": []}
    if not files:
        return res

    existing = {k["blob"] for k in parse_authorized_keys(ap, mp)}
    meta = _load_meta(mp)
    new_lines = []
    files_to_move = []
    now_ep = int(time.time())

    for fp in files:
        try:
            with open(fp, encoding="utf-8", errors="replace") as f:
                raw_lines = f.read(MAX_PUB_FILE_BYTES).splitlines()
        except OSError:
            res["invalid_files"].append(os.path.basename(fp))
            continue
        file_valid = 0
        for ln in raw_lines:
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            ok, ktype, kblob, _cmt, cleaned = validate_pub_key_line(s)
            if not ok:
                continue
            file_valid += 1
            if kblob in existing:
                res["duplicates"] += 1
            else:
                existing.add(kblob)
                new_lines.append(cleaned)
                meta[_key_id(ktype, kblob)] = {"added_epoch": now_ep}
                res["added"] += 1
        if file_valid > 0:
            files_to_move.append(fp)
        else:
            res["invalid_files"].append(os.path.basename(fp))

    if new_lines:
        ssh_home = os.path.dirname(ap)
        os.makedirs(ssh_home, mode=0o700, exist_ok=True)
        try:
            os.chmod(ssh_home, 0o700)
        except OSError:
            pass
        old_text = ""
        if os.path.isfile(ap):
            with open(ap, encoding="utf-8", errors="replace") as f:
                old_text = f.read()
        if old_text and not old_text.endswith("\n"):
            old_text += "\n"
        combined = old_text + "\n".join(new_lines) + "\n"
        tmp = ap + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(combined)
        os.replace(tmp, ap)
        _save_meta(mp, meta)

    if files_to_move:
        done_dir = os.path.join(d, "beolvasva")
        os.makedirs(done_dir, exist_ok=True)
        for fp in files_to_move:
            bn = os.path.basename(fp)
            dst = os.path.join(done_dir, bn)
            if os.path.exists(dst):
                stem, ext = os.path.splitext(bn)
                dst = os.path.join(done_dir, f"{stem}_{datetime.datetime.now():%Y%m%d_%H%M%S}{ext}")
            try:
                shutil.move(fp, dst)
                res["moved"] += 1
            except OSError:
                pass
    return res


def read_host_fingerprints(ssh_etc="/etc/ssh"):
    """A gép SSH ujjlenyomatai (/etc/ssh/ssh_host_*_key.pub)."""
    out = []
    for fn, fallback_algo in (
        ("ssh_host_ed25519_key.pub", "ED25519"),
        ("ssh_host_ecdsa_key.pub", "ECDSA"),
        ("ssh_host_rsa_key.pub", "RSA"),
    ):
        p = os.path.join(ssh_etc, fn)
        if not os.path.isfile(p):
            continue
        rc, txt, _ = _run(["ssh-keygen", "-lf", p], 4)
        if rc == 0 and txt.strip():
            parts = txt.strip().split()
            if len(parts) >= 2:
                algo = parts[-1].strip("()") if parts[-1].startswith("(") else fallback_algo
                out.append((algo, parts[1], parts[0]))
    return out


def read_ssh_status(m):
    """Lekérdezi az SSH állapotát (root segéd, hiba esetén közvetlen csak-olvasó tartalék)."""
    if os.environ.get("PTH_DEMO_SSH_OFF") == "1":
        return {"active": False, "password_auth": True, "pairing_until": 0, "pairing_restore": True}
    if os.environ.get("PTH_DEMO_SSH_PAIR") == "1":
        return {
            "active": True,
            "password_auth": True,
            "pairing_until": int(time.time()) + 542,
            "pairing_restore": False,
        }
    rc, out, _ = m.run(m.root_cmd("ssh", "status"), 8)
    if rc == 0 and "active=" in out:
        kv = {}
        for ln in out.splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                kv[k.strip()] = v.strip()
        return {
            "active": kv.get("active") == "1",
            "password_auth": kv.get("password_auth", "yes") != "no",
            "pairing_until": int(kv["pairing_until"]) if kv.get("pairing_until", "").isdigit() else 0,
            "pairing_restore": kv.get("pairing_restore", "yes") != "no",
        }
    # Tartalék olvasás (ha root segéd még nincs beállítva vagy PTH_TEST fut)
    rc1, _, _ = _run(["systemctl", "is-active", "-q", "ssh.service"], 4)
    rc2, _, _ = _run(["systemctl", "is-active", "-q", "ssh.socket"], 4)
    active = (rc1 == 0 or rc2 == 0)
    pw_auth = True
    try:
        with open(SSHD_DROPIN_PATH, encoding="utf-8", errors="replace") as f:
            for ln in f:
                toks = ln.strip().split()
                if len(toks) >= 2 and toks[0].lower() == "passwordauthentication":
                    pw_auth = toks[1].lower() != "no"
                    break
    except OSError:
        pass
    p_until, p_restore = 0, True
    try:
        kv = m.read_kv(SSH_PAIR_PATH)
        u = int(kv.get("until", "0") or 0)
        if u > int(time.time()):
            p_until = u
            p_restore = kv.get("restore", "yes") != "no"
    except ValueError:
        pass
    return {"active": active, "password_auth": pw_auth, "pairing_until": p_until, "pairing_restore": p_restore}


# ======================================================================
# UI – Szolgáltatások (hub + 4 aloldal)
# ======================================================================
class ServicesUI:
    """Szolgáltatások főlista és aloldalak (Bemondások, SMB, VNC, SSH)."""

    def __init__(self, launcher, m):
        self.app = launcher
        self.m = m
        self.px = m.px
        self._refresh_src = 0
        self._pair_tick_src = 0
        self._spk_save_src = 0
        self._spk_updating = False
        self._spk_testing = False
        self._spk_cfg = pth_speaker.load_config()
        self._smb_last_enabled = None
        self._smb_busy = False
        self._ssh_disable_armed = False
        self._ssh_disable_src = 0
        self._ssh_busy = False
        self._ssh_state = {"active": True, "password_auth": True, "pairing_until": 0, "pairing_restore": True}
        self._ssh_key_armed = {}
        self._ssh_key_arm_srcs = {}
        self._ssh_fps_loaded = False
        self._ssh_keys_sig = None
        self._ssh_keys_count = None
        self._ssh_conn = (None, None)   # (felhasználó, cél) a legutóbbi frissítésből
        self._hub_subs = {}
        self._cached_summary = {
            "speaker": False,
            "smb": False,
            "vnc_run": False,
            "vnc_clients": 0,
            "ssh_active": True,
            "ssh_pw": True,
            "ssh_keys": 0,
        }

    # ---------- közös oldalváz ----------
    def _page(self, title, back_to="services"):
        px = self.px
        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(16),
            css_classes=["page"], margin_start=px(56), margin_end=px(56),
            margin_top=px(30), margin_bottom=px(24),
        )
        head = Gtk.Box(spacing=px(2))
        back = Gtk.Button(label="← Vissza", css_classes=["back"])
        back.connect("clicked", lambda *_: self.app.go_back(back_to))
        head.append(back)
        head.append(_line_lbl(title, ("page-title",), hexpand=True, margin_start=px(28)))
        page.append(head)
        status = _line_lbl("", ("status", "mono"))
        page.append(status)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(6))
        scroll = Gtk.ScrolledWindow(
            vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=False,
        )
        scroll.set_kinetic_scrolling(True)
        scroll.set_overlay_scrolling(True)
        scroll.set_child(content)
        page.append(scroll)
        return page, content, status

    def _shown(self, name):
        """Igaz, ha az oldal még látszik. A háttérszálból későn érkező (elavult) eredmény
        nem ír már nem látható oldal widgetjeire; az oldal újra megnyitáskor frissül."""
        return self.app.stack.get_visible_child_name() == name

    def add_all_pages(self, stack):
        stack.add_named(self._build_hub(), "services")
        stack.add_named(self._build_speaker(), "svc_speaker")
        stack.add_named(self._build_smb(), "svc_smb")
        stack.add_named(self._build_vnc(), "svc_vnc")
        stack.add_named(self._build_ssh(), "svc_ssh")

    def on_show(self, name):
        if name == "services":
            self.refresh_hub()
        elif name == "svc_speaker":
            self.refresh_speaker()
        elif name == "svc_smb":
            self.refresh_smb()
        elif name == "svc_vnc":
            self.refresh_vnc()
        elif name == "svc_ssh":
            self.refresh_ssh()

        if name in SERVICE_PAGES and not self._refresh_src:
            self._refresh_src = GLib.timeout_add_seconds(5, self._tick_active)

    def _tick_active(self):
        cur = self.app.stack.get_visible_child_name()
        if cur == "services":
            self.refresh_hub()
            return True
        if cur == "svc_speaker":
            self._speaker_refresh_live()
            return True
        if cur == "svc_smb":
            if not self._smb_busy:
                self.refresh_smb()
            return True
        if cur == "svc_vnc":
            self.refresh_vnc()
            return True
        if cur == "svc_ssh":
            if not self._ssh_busy:
                self.refresh_ssh(keep_fps=True)
            return True
        self._refresh_src = 0
        return False

    def menu_summary(self):
        """Rövid összefoglaló a Beállítások főlista „Szolgáltatások” sorához."""
        cfg = self.m.SETTINGS
        sp = "be" if (cfg.get("speaker") or {}).get("enabled") else "ki"
        smb = "be" if (cfg.get("smb") or {}).get("enabled") else "ki"
        ssh_on = self._cached_summary.get("ssh_active", True)
        vnc_on = bool((cfg.get("vnc") or {}).get("enabled", True)) and ssh_on
        return f"Bemondások: {sp} · SMB: {smb} · VNC: {'be' if vnc_on else 'ki'} · SSH: {'be' if ssh_on else 'ki'}"

    # ==================================================================
    # SZOLGÁLTATÁSOK FŐLISTA (services)
    # ==================================================================
    def _build_hub(self):
        px = self.px
        page, content, self.hub_status = self._page("Szolgáltatások", back_to="settings")
        entries = [
            ("svc_speaker", "Bemondások", "Hálózati hangszóró (:8124 API)"),
            ("svc_smb", "Fájlmegosztás (SMB)", "Könyvtár mappa megosztása a helyi hálózaton"),
            ("svc_vnc", "Távoli képernyő (VNC)", "Képernyő elérése kizárólag SSH-alagúton"),
            ("svc_ssh", "SSH (távoli belépés)", "Távoli parancssor, kulcsok és jelszavas belépés"),
        ]
        for key, title, sub in entries:
            btn = Gtk.Button(css_classes=["row", "menu-row"])
            hb = Gtk.Box(spacing=px(16), valign=Gtk.Align.CENTER)
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2), hexpand=True)
            vb.append(_line_lbl(title, ("menu-title",)))
            sl = _line_lbl(sub, ("info-s", "mono", "dim"))
            vb.append(sl)
            hb.append(vb)
            hb.append(_lbl("›", ("menu-arrow", "dim"), xalign=1.0))
            btn.set_child(hb)
            btn.connect("clicked", lambda _b, k=key: self.app.show(k))
            self._hub_subs[key] = sl
            content.append(btn)
        return page

    def refresh_hub(self):
        def work():
            rc_sp, out_sp, _ = _run(["systemctl", "--user", "is-active", "pi5-touch-home-speaker.service"], 4)
            spk_act = rc_sp == 0 and out_sp.strip() == "active"
            spk_cfg = pth_speaker.load_config()

            rc_smb, out_smb, _ = self.m.run(self.m.root_cmd("smb", "status"), 6)
            smb_on = (out_smb.strip() == "enabled") if rc_smb == 0 else bool(
                (self.m.SETTINGS.get("smb") or {}).get("enabled"))

            ssh_st = read_ssh_status(self.m)
            keys_cnt = len(parse_authorized_keys())
            vnc_run = is_wayvnc_running()
            vnc_cli = detect_vnc_clients()
            GLib.idle_add(self._hub_apply, spk_act, spk_cfg, smb_on, ssh_st, keys_cnt, vnc_run, vnc_cli)
        threading.Thread(target=work, daemon=True).start()

    def _hub_apply(self, spk_act, spk_cfg, smb_on, ssh_st, keys_cnt, vnc_run, vnc_cli):
        self._ssh_state = ssh_st
        self._cached_summary.update({
            "speaker": spk_act,
            "smb": smb_on,
            "vnc_run": vnc_run,
            "vnc_clients": vnc_cli,
            "ssh_active": ssh_st["active"],
            "ssh_pw": ssh_st["password_auth"],
            "ssh_keys": keys_cnt,
        })
        if not self._shown("services"):
            return False
        # Bemondások
        sp_en = bool((self.m.SETTINGS.get("speaker") or {}).get("enabled"))
        mode_s = "szünetel" if spk_cfg["duck_mode"] == "pause" else f"lehalkul {spk_cfg['duck_level']}%"
        if spk_act:
            self._hub_subs["svc_speaker"].set_label(
                f"Fut (:{spk_cfg['port']}) · zene {mode_s} · hangerő {spk_cfg['volume']}%")
        elif sp_en:
            self._hub_subs["svc_speaker"].set_label(f"Engedélyezve (:{spk_cfg['port']}) · nem fut")
        else:
            self._hub_subs["svc_speaker"].set_label(f"Áll · hálózati hangszóró (:{spk_cfg['port']} API)")

        # SMB
        host = pth_settings.safe_hostname()
        self._hub_subs["svc_smb"].set_label(
            f"Fut · \\\\{host}\\{pth_settings.LIBRARY_NAME}" if smb_on
            else f"Áll · megosztott mappa: ~/{pth_settings.LIBRARY_NAME}")

        # VNC
        vnc_en = bool((self.m.SETTINGS.get("vnc") or {}).get("enabled", True))
        if not ssh_st["active"]:
            self._hub_subs["svc_vnc"].set_label("Áll · SSH kell hozzá")
        elif vnc_run or (os.environ.get("PTH_TEST") and vnc_en):
            extra = f" · {vnc_cli} néző csatlakozva" if vnc_cli > 0 else " · nincs aktív néző"
            self._hub_subs["svc_vnc"].set_label(f"Fut (127.0.0.1:5900, SSH-alagúton){extra}")
        else:
            self._hub_subs["svc_vnc"].set_label("Áll · csak SSH-alagúton (127.0.0.1:5900)")

        # SSH
        if ssh_st["active"]:
            auth_s = "kulcs + jelszó" if ssh_st["password_auth"] else "csak kulccsal"
            if ssh_st["pairing_until"] > int(time.time()):
                auth_s = "párosítási mód aktív"
            self._hub_subs["svc_ssh"].set_label(f"Fut (:22) · {auth_s} · {keys_cnt} kulcs")
        else:
            self._hub_subs["svc_ssh"].set_label("Áll · távoli elérés kikapcsolva")
        self.hub_status.set_label("")
        return False

    # ==================================================================
    # 1. BEMONDÁSOK (svc_speaker)
    # ==================================================================
    def _build_speaker(self):
        px = self.px
        page, content, self.spk_status = self._page("Bemondások")

        # Állapot + ki/be kapcsoló
        _sect("ÁLLAPOT ÉS KAPCSOLÓ", content)
        self.spk_state_lbl = _wrap_lbl("…", ("info", "mono"))
        content.append(self.spk_state_lbl)
        trow = Gtk.Box(spacing=px(2), homogeneous=True, margin_top=px(4))
        self.spk_on_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.spk_on_btn, "Bekapcsolva")
        self.spk_on_btn.connect("clicked", lambda *_: self._speaker_set_enabled(True))
        self.spk_off_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.spk_off_btn, "Kikapcsolva")
        self.spk_off_btn.connect("clicked", lambda *_: self._speaker_set_enabled(False))
        trow.append(self.spk_on_btn)
        trow.append(self.spk_off_btn)
        content.append(trow)

        # Kapcsolódási adatok
        _sect("KAPCSOLÓDÁSI ADATOK", content)
        self.spk_conn_lbl = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.spk_conn_lbl)

        # Utolsó bemondás + Próbahang
        _sect("UTOLSÓ BEMONDÁS ÉS PRÓBAHANG", content)
        self.spk_last_lbl = _wrap_lbl("…", ("info-s", "mono", "dim"))
        content.append(self.spk_last_lbl)
        self.spk_test_btn = Gtk.Button(css_classes=["chip", "on"], margin_top=px(4))
        self.m.btn_label(self.spk_test_btn, "Próbahang lejátszása")
        self.spk_test_btn.connect("clicked", lambda *_: self._speaker_play_test())
        content.append(self.spk_test_btn)

        # Beállítások: zene bemondás alatt
        _sect("BEMONDÁS ALATT (ZENE KEZELÉSE)", content)
        drow = Gtk.Box(spacing=px(2), homogeneous=True)
        self.spk_pause_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.spk_pause_btn, "Zene szünetel")
        self.spk_pause_btn.connect("clicked", lambda *_: self._speaker_set_duck_mode("pause"))
        self.spk_duck_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.spk_duck_btn, "Zene lehalkul")
        self.spk_duck_btn.connect("clicked", lambda *_: self._speaker_set_duck_mode("duck"))
        drow.append(self.spk_pause_btn)
        drow.append(self.spk_duck_btn)
        content.append(drow)

        self.spk_duck_lbl = _line_lbl("Lehalkítás szintje: 10% (alap 10%)", margin_top=px(8))
        content.append(self.spk_duck_lbl)
        self.spk_duck_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 50, 5)
        self.spk_duck_scale.set_draw_value(False)
        self.spk_duck_scale.set_hexpand(True)
        self.spk_duck_scale.add_css_class("touch-scale")
        self.spk_duck_scale.connect("value-changed", self._on_spk_duck_scale)
        content.append(self.spk_duck_scale)

        dlrow = Gtk.Box(spacing=px(2), homogeneous=True)
        for txt, cb in (("− 5%", lambda: self._spk_duck_nudge(-5)),
                        ("Alap (10%)", lambda: self._spk_duck_set(10)),
                        ("+ 5%", lambda: self._spk_duck_nudge(5))):
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, txt)
            b.connect("clicked", lambda _b, f=cb: f())
            dlrow.append(b)
        content.append(dlrow)

        # Bemondás hangereje
        _sect("BEMONDÁS HANGEREJE", content)
        self.spk_vol_lbl = _line_lbl("Bemondás hangereje: 80%")
        content.append(self.spk_vol_lbl)
        self.spk_vol_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 10, 100, 5)
        self.spk_vol_scale.set_draw_value(False)
        self.spk_vol_scale.set_hexpand(True)
        self.spk_vol_scale.add_css_class("touch-scale")
        self.spk_vol_scale.connect("value-changed", self._on_spk_vol_scale)
        content.append(self.spk_vol_scale)

        vlrow = Gtk.Box(spacing=px(2), homogeneous=True)
        for txt, cb in (("− 10%", lambda: self._spk_vol_nudge(-10)),
                        ("Alap (80%)", lambda: self._spk_vol_set(80)),
                        ("+ 10%", lambda: self._spk_vol_nudge(10))):
            b = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b, txt)
            b.connect("clicked", lambda _b, f=cb: f())
            vlrow.append(b)
        content.append(vlrow)

        # Biztonsági token (nem kötelező)
        _sect("BIZTONSÁGI TOKEN (NEM KÖTELEZŐ)", content)
        self.spk_tok_lbl = _wrap_lbl("…", ("info-s", "mono", "dim"))
        content.append(self.spk_tok_lbl)
        tok_row = Gtk.Box(spacing=px(2), homogeneous=True, margin_top=px(4))
        self.spk_tok_set_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.spk_tok_set_btn, "Token megadása")
        self.spk_tok_set_btn.connect("clicked", lambda *_: self._speaker_ask_token())
        self.spk_tok_clr_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.spk_tok_clr_btn, "Token törlése")
        self.spk_tok_clr_btn.connect("clicked", lambda *_: self._speaker_clear_token())
        tok_row.append(self.spk_tok_set_btn)
        tok_row.append(self.spk_tok_clr_btn)
        content.append(tok_row)
        return page

    def refresh_speaker(self):
        self._spk_cfg = pth_speaker.load_config()
        self._speaker_sync_controls()
        self._speaker_refresh_live()

    def _speaker_refresh_live(self):
        en = bool((self.m.SETTINGS.get("speaker") or {}).get("enabled"))
        port = self._spk_cfg.get("port", 8124)
        has_tok = bool(self._spk_cfg.get("token"))

        def work():
            last = pth_speaker.load_last_play()
            ip = current_ip(use_cache=False)
            rc, out, _e = _run(["systemctl", "--user", "is-active", "pi5-touch-home-speaker.service"], 5)
            active = rc == 0 and out.strip() == "active"
            GLib.idle_add(self._speaker_apply_live, en, port, has_tok, last, ip, active)

        threading.Thread(target=work, daemon=True).start()

    def _speaker_apply_live(self, en, port, has_tok, last, ip, active):
        if not self._shown("svc_speaker"):
            return False
        _u, ip, host, target = conn_target(ip)
        auth_hint = ("Authorization: Bearer <token> fejléc kötelező"
                     if has_tok else "token nélkül elérhető a helyi hálózaton")
        conn_lines = [f"API cím:     POST http://{target}:{port}/play"]
        if ip and host:
            conn_lines.append(f"Helyi név:   POST http://{host}.local:{port}/play")
        conn_lines.append(f"Hitelesítés: {auth_hint}")
        self.spk_conn_lbl.set_label("\n".join(conn_lines))

        if last and last.get("time"):
            src = last.get("ip") or "ismeretlen"
            kind_s = "helyi próbahang" if last.get("kind") == "test" else f"honnan: {src}"
            self.spk_last_lbl.set_label(f"Utolsó bemondás: {last['time']} · {kind_s}")
        else:
            self.spk_last_lbl.set_label("Utolsó bemondás: még nem érkezett")

        if active:
            st = f"Fut (:{port})"
        elif en:
            st = f"Áll (engedélyezve, indul… · :{port})"
        else:
            st = "Áll (kikapcsolva)"
        self.spk_state_lbl.set_label(f"Állapot: {st}")
        for b, on in ((self.spk_on_btn, en), (self.spk_off_btn, not en)):
            if on:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")
        return False

    def _speaker_sync_controls(self):
        cfg = self._spk_cfg
        self._spk_updating = True
        mode = cfg.get("duck_mode", "pause")
        for b, on in ((self.spk_pause_btn, mode == "pause"), (self.spk_duck_btn, mode == "duck")):
            if on:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")
        dl = int(cfg.get("duck_level", 10))
        self.spk_duck_scale.set_value(min(50, max(0, dl)))
        extra_d = " (szüneteltetéshez nincs megállítható lejátszó esetén is ezt használja)" if mode == "pause" else ""
        self.spk_duck_lbl.set_label(f"Lehalkítás szintje: {dl}% (alap 10%){extra_d}")

        vol = int(cfg.get("volume", 80))
        self.spk_vol_scale.set_value(min(100, max(10, vol)))
        self.spk_vol_lbl.set_label(f"Bemondás hangereje: {vol}% (próbahangnál és külső kérésnél is)")

        has_tok = bool(cfg.get("token"))
        if has_tok:
            self.spk_tok_lbl.set_label(
                "Token beállítva: csak érvényes „Authorization: Bearer <token>” fejléccel fogad kérést.")
            self.m.btn_label(self.spk_tok_set_btn, "Token módosítása")
            self.spk_tok_clr_btn.set_sensitive(True)
        else:
            self.spk_tok_lbl.set_label(
                "Nincs token megadva: a helyi hálózatról token nélkül küldhető bemondás.")
            self.m.btn_label(self.spk_tok_set_btn, "Token megadása")
            self.spk_tok_clr_btn.set_sensitive(False)
        self._spk_updating = False

    def _speaker_schedule_save(self, msg, immediate=False):
        if self._spk_save_src:
            GLib.source_remove(self._spk_save_src)
            self._spk_save_src = 0
        if immediate:
            self._speaker_commit_config(msg)
        else:
            self._spk_save_src = GLib.timeout_add(650, self._speaker_commit_config, msg)

    def _speaker_commit_config(self, msg):
        self._spk_save_src = 0
        try:
            self._spk_cfg = pth_speaker.save_config(self._spk_cfg)
        except OSError as e:
            self.spk_status.set_label(f"Mentési hiba: {e}")
            return False
        en = bool((self.m.SETTINGS.get("speaker") or {}).get("enabled"))
        if en and not os.environ.get("PTH_TEST"):
            self.spk_status.set_label(f"{msg} · szolgáltatás újraindítása…")

            def done(rc, _o, err):
                if rc == 0:
                    self.spk_status.set_label(f"{msg} (mentve, szolgáltatás újraindítva)")
                else:
                    e = err.strip().splitlines()
                    self.spk_status.set_label(f"{msg} (mentve; újraindítás: {e[-1] if e else 'nem fut'})")
                self._speaker_refresh_live()
            self.m.run_async(["systemctl", "--user", "restart", "pi5-touch-home-speaker.service"], done, 10)
        else:
            self.spk_status.set_label(f"{msg} (elmentve)")
            self._speaker_refresh_live()
        return False

    def _speaker_set_enabled(self, enable):
        self.m.SETTINGS.setdefault("speaker", {})["enabled"] = bool(enable)
        pth_settings.save(self.m.SETTINGS)
        self.spk_status.set_label("Bemondások bekapcsolása…" if enable else "Bemondások kikapcsolása…")
        if os.environ.get("PTH_TEST"):
            self.spk_status.set_label("Bemondások bekapcsolva (teszt)" if enable else "Bemondások kikapcsolva (teszt)")
            self._speaker_refresh_live()
            return
        cmd = (["systemctl", "--user", "enable", "--now", "pi5-touch-home-speaker.service"]
               if enable else
               ["systemctl", "--user", "disable", "--now", "pi5-touch-home-speaker.service"])

        def done(rc, _o, err):
            if rc == 0:
                self.spk_status.set_label("Bemondások bekapcsolva" if enable else "Bemondások kikapcsolva")
            else:
                e = err.strip().splitlines()
                self.spk_status.set_label("Mentve (szolgáltatás: " + (e[-1] if e else "nem fut") + ")")
            self._speaker_refresh_live()
            # Aktív tűzfal (ufw / firewalld) mellett a port csak a helyi hálózatról legyen nyitva
            fw = (("speaker-fw", "on", int(self._spk_cfg.get("port", 8124))) if enable
                  else ("speaker-fw", "off"))
            self.m.run_async(self.m.root_cmd(*fw), timeout=60)
        self.m.run_async(cmd, done, 10)

    def _speaker_set_duck_mode(self, mode):
        self._spk_cfg["duck_mode"] = mode
        self._speaker_sync_controls()
        txt = "Bemondás alatt: zene szünetel" if mode == "pause" else "Bemondás alatt: zene lehalkul"
        self._speaker_schedule_save(txt, immediate=True)

    def _on_spk_duck_scale(self, scale):
        if self._spk_updating:
            return
        val = int(round(scale.get_value() / 5.0) * 5)
        self._spk_cfg["duck_level"] = max(0, min(50, val))
        self._speaker_sync_controls()
        self._speaker_schedule_save(f"Lehalkítás szintje: {self._spk_cfg['duck_level']}%")

    def _spk_duck_nudge(self, delta):
        val = max(0, min(50, int(self._spk_cfg.get("duck_level", 10)) + delta))
        self._spk_duck_set(val)

    def _spk_duck_set(self, val):
        self._spk_cfg["duck_level"] = max(0, min(50, int(val)))
        self._speaker_sync_controls()
        self._speaker_schedule_save(f"Lehalkítás szintje: {self._spk_cfg['duck_level']}%", immediate=True)

    def _on_spk_vol_scale(self, scale):
        if self._spk_updating:
            return
        val = int(round(scale.get_value() / 5.0) * 5)
        self._spk_cfg["volume"] = max(10, min(100, val))
        self._speaker_sync_controls()
        self._speaker_schedule_save(f"Bemondás hangereje: {self._spk_cfg['volume']}%")

    def _spk_vol_nudge(self, delta):
        val = max(10, min(100, int(self._spk_cfg.get("volume", 80)) + delta))
        self._spk_vol_set(val)

    def _spk_vol_set(self, val):
        self._spk_cfg["volume"] = max(10, min(100, int(val)))
        self._speaker_sync_controls()
        self._speaker_schedule_save(f"Bemondás hangereje: {self._spk_cfg['volume']}%", immediate=True)

    def _speaker_ask_token(self):
        self.app._open_password(
            "Bemondások – biztonsági token",
            "Ha megadod, a kérésekhez Authorization: Bearer <token> fejléc kell",
            "Mentés", "svc_speaker", self._speaker_save_token,
        )

    def _speaker_save_token(self, tok):
        self._spk_cfg["token"] = tok.strip()
        self._speaker_sync_controls()
        self._speaker_schedule_save("Biztonsági token beállítva", immediate=True)

    def _speaker_clear_token(self):
        self._spk_cfg["token"] = ""
        self._speaker_sync_controls()
        self._speaker_schedule_save("Biztonsági token törölve (token nélküli mód)", immediate=True)

    def _speaker_play_test(self):
        if self._spk_testing:
            return
        self._spk_testing = True
        self.spk_test_btn.set_sensitive(False)
        self.spk_status.set_label("Próbahang lejátszása a kiválasztott kimeneten (lehalkítással)…")
        # Biztosan a legfrissebb beállítás legyen mentve próba előtt
        try:
            self._spk_cfg = pth_speaker.save_config(self._spk_cfg)
        except OSError:
            pass
        script = SPEAKER_SCRIPT if os.path.isfile(SPEAKER_SCRIPT) else os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "speaker.py")

        def done(rc, out, err):
            self._spk_testing = False
            self.spk_test_btn.set_sensitive(True)
            if rc == 0:
                self.spk_status.set_label((out or "Próbahang lejátszva").strip().splitlines()[-1])
            else:
                e = (err or out).strip().splitlines()
                self.spk_status.set_label("Próbahang hiba: " + (e[-1] if e else "nem sikerült"))
            self._speaker_refresh_live()
        self.m.run_async(["python3", script, "--test"], done, 20)

    # ==================================================================
    # 2. FÁJLMEGOSZTÁS (svc_smb)
    # ==================================================================
    def _build_smb(self):
        px = self.px
        page, content, self.smb_status = self._page("Fájlmegosztás (SMB)")

        _sect("ÁLLAPOT ÉS KAPCSOLÓ", content)
        self.smb_state_lbl = _wrap_lbl("…", ("info", "mono"))
        content.append(self.smb_state_lbl)
        self.smb_row = Gtk.Box(spacing=px(2), homogeneous=True, margin_top=px(4))
        content.append(self.smb_row)

        _sect("KAPCSOLÓDÁSI ADATOK", content)
        self.smb_conn_lbl = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.smb_conn_lbl)

        _sect("BEÁLLÍTÁSOK ÉS MEGOSZTOTT MAPPÁK", content)
        subs = ", ".join(pth_settings.LIBRARY_SUBDIRS)
        content.append(_wrap_lbl(
            f"Helyi mappa: ~/{pth_settings.LIBRARY_NAME}\n"
            f"Almappák: {subs}\n"
            "Elérés: csak a helyi hálózatról (privát IP-k, Windows Hálózat / WORKGROUP).\n"
            "Kikapcsoláskor a megosztás megszűnik, a fájlok megmaradnak.",
            ("info-s", "mono", "dim"),
        ))
        return page

    def refresh_smb(self):
        if self._smb_busy:
            return

        def work():
            rc, out, _err = self.m.run(self.m.root_cmd("smb", "status"), 10)
            ip = current_ip(use_cache=False)
            on = (out.strip() == "enabled") if rc == 0 else bool(
                (self.m.SETTINGS.get("smb") or {}).get("enabled"))
            GLib.idle_add(self._smb_apply_refresh, on, ip)

        threading.Thread(target=work, daemon=True).start()

    def _smb_apply_refresh(self, on, ip):
        if not self._smb_busy and self._shown("svc_smb"):
            self._smb_show(on, ip=ip)
        return False

    def _smb_show(self, enabled, force=False, ip=Ellipsis):
        user, ip, host, _target = conn_target(ip)
        share = pth_settings.LIBRARY_NAME
        conn_lines = [
            f"Hálózati cím:  \\\\{host}\\{share}",
            f"Felhasználó:   {user}",
        ]
        if ip:
            conn_lines.append(f"IP-címmel:     \\\\{ip}\\{share}")
        self.smb_conn_lbl.set_label("\n".join(conn_lines))

        if not force and self._smb_last_enabled is enabled:
            return
        self._smb_last_enabled = enabled
        self.m.clear(self.smb_row)
        if enabled:
            self.smb_state_lbl.set_label("Állapot: Fut (bekapcsolva)")
            b_pw = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b_pw, "Jelszó módosítása")
            b_pw.connect("clicked", lambda *_: self._smb_ask_password(changing=True))
            b_off = Gtk.Button(css_classes=["chip"])
            self.m.btn_label(b_off, "Kikapcsolás")
            b_off.connect("clicked", lambda *_: self._smb_disable())
            self.smb_row.append(b_pw)
            self.smb_row.append(b_off)
        else:
            self.smb_state_lbl.set_label("Állapot: Áll (kikapcsolva)")
            b_on = Gtk.Button(css_classes=["chip", "on"])
            self.m.btn_label(b_on, "Bekapcsolás (jelszó megadása)")
            b_on.connect("clicked", lambda *_: self._smb_ask_password(changing=False))
            self.smb_row.append(b_on)

    def _smb_ask_password(self, changing=False):
        user, _ip, host, _target = conn_target()
        share = pth_settings.LIBRARY_NAME
        title = "SMB jelszó módosítása" if changing else "SMB fájlmegosztás bekapcsolása"
        self.app._open_password(
            title, f"Felhasználónév: {user} · Elérés: \\\\{host}\\{share} · "
                   f"jelszó: legalább {SMB_MIN_PASSWORD} karakter",
            "Mentés" if changing else "Bekapcsolás", "svc_smb", self._smb_enable,
        )

    def _smb_enable(self, pw):
        user, _ip, host, _target = conn_target()
        share = pth_settings.LIBRARY_NAME
        if len(pw) < SMB_MIN_PASSWORD:
            self.smb_status.set_label(
                f"SMB hiba: a jelszó legalább {SMB_MIN_PASSWORD} karakter legyen (most {len(pw)})")
            return
        self._smb_busy = True
        self.smb_status.set_label("SMB bekapcsolása…")
        for b in self.m.iter_children(self.smb_row):
            b.set_sensitive(False)

        def work():
            try:
                r = subprocess.run(
                    self.m.root_cmd("smb", "enable", user),
                    input=pw + "\n", capture_output=True, text=True, timeout=30,
                    env=dict(os.environ, LC_ALL="C", LANG="C"),
                )
                res = (r.returncode, r.stdout, r.stderr)
            except Exception as e:  # noqa: BLE001
                res = (1, "", str(e))
            GLib.idle_add(done, *res)

        def done(rc, _out, err):
            self._smb_busy = False
            if rc == 0:
                self.m.SETTINGS.setdefault("smb", {})["enabled"] = True
                pth_settings.save(self.m.SETTINGS)
                self._smb_show(True, force=True)
                self.smb_status.set_label(f"SMB bekapcsolva: \\\\{host}\\{share} (felhasználó: {user})")
            else:
                e = err.strip().splitlines()
                msg = e[-1] if e else "ismeretlen hiba"
                if "password" in msg or "sudo" in msg:
                    msg = "nincs jogosultság – futtasd a config.sh-t"
                self._smb_last_enabled = None
                self.refresh_smb()
                self.smb_status.set_label(f"SMB hiba: {msg}")
        threading.Thread(target=work, daemon=True).start()

    def _smb_disable(self):
        self._smb_busy = True
        self.smb_status.set_label("SMB kikapcsolása…")
        for b in self.m.iter_children(self.smb_row):
            b.set_sensitive(False)

        def done(rc, _out, err):
            self._smb_busy = False
            if rc == 0:
                self.m.SETTINGS.setdefault("smb", {})["enabled"] = False
                pth_settings.save(self.m.SETTINGS)
                self._smb_show(False, force=True)
                self.smb_status.set_label("SMB kikapcsolva · a megosztott mappa fájljai megmaradtak")
            else:
                e = err.strip().splitlines()
                self._smb_last_enabled = None
                self.refresh_smb()
                self.smb_status.set_label("SMB hiba: " + (e[-1] if e else "nem sikerült"))
        self.m.run_async(self.m.root_cmd("smb", "disable"), done, 20)

    # ==================================================================
    # 3. TÁVOLI KÉPERNYŐ (svc_vnc) – CSAK SSH-alagúton
    # ==================================================================
    def _build_vnc(self):
        px = self.px
        page, content, self.vnc_status = self._page("Távoli képernyő (VNC)")

        _sect("ÁLLAPOT ÉS KAPCSOLÓ", content)
        self.vnc_state_lbl = _wrap_lbl("…", ("info", "mono"))
        content.append(self.vnc_state_lbl)
        self.vnc_req_lbl = _wrap_lbl("", ("info-s", "mono", "dim"))
        content.append(self.vnc_req_lbl)

        vrow = Gtk.Box(spacing=px(2), homogeneous=True, margin_top=px(4))
        self.vnc_on_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.vnc_on_btn, "Bekapcsolva")
        self.vnc_on_btn.connect("clicked", lambda *_: self._vnc_set(True))
        self.vnc_off_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.vnc_off_btn, "Kikapcsolva")
        self.vnc_off_btn.connect("clicked", lambda *_: self._vnc_set(False))
        vrow.append(self.vnc_on_btn)
        vrow.append(self.vnc_off_btn)
        content.append(vrow)

        _sect("KAPCSOLÓDÁSI ADATOK (CSAK SSH-ALAGÚTON)", content)
        self.vnc_conn_lbl = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.vnc_conn_lbl)

        _sect("BEÁLLÍTÁSOK ÉS BIZTONSÁG", content)
        content.append(_wrap_lbl(
            "A wayvnc kizárólag a 127.0.0.1:5900 címen figyel, így közvetlenül a hálózatról nem érhető el – "
            "csak titkosított SSH-alagúton keresztül.\n"
            "Amíg valaki csatlakozik, a kezdőlap állapotsorában látható a „VNC aktív” jelzés.\n"
            "Csak a panel felületet (labwc) mutatja, a GNOME asztalt nem.",
            ("info-s", "mono", "dim"),
        ))
        return page

    def refresh_vnc(self):
        def work():
            ssh_st = read_ssh_status(self.m)
            running = is_wayvnc_running()
            clients = detect_vnc_clients()
            ip = current_ip(use_cache=False)
            GLib.idle_add(self._vnc_apply, ssh_st, running, clients, ip)
        threading.Thread(target=work, daemon=True).start()

    def _vnc_sync_with_ssh(self, ssh_active):
        """SSH ki/be → VNC: SSH nélkül a wayvnc nem fut; SSH bekapcsolásakor a mentett
        beállítás (vnc.enabled) szerint újraindul. A beállítás maga nem változik."""
        if os.environ.get("PTH_TEST"):
            return
        en = bool((self.m.SETTINGS.get("vnc") or {}).get("enabled", True))
        user = pth_settings.login_user()

        def work():
            running = is_wayvnc_running()
            if ssh_active and en and not running:
                self.m.spawn(["wayvnc", "127.0.0.1", "5900"])
            elif not ssh_active and running:
                cmd = ["pkill", "-u", user, "-x", "wayvnc"] if user else ["pkill", "-x", "wayvnc"]
                _run(cmd, 4)
            else:
                return
            GLib.timeout_add(450, lambda: (self.refresh_vnc(), False)[1])
        threading.Thread(target=work, daemon=True).start()

    def _vnc_apply(self, ssh_st, running, clients, ip=Ellipsis):
        self._ssh_state = ssh_st
        ssh_on = ssh_st["active"]
        if running and not ssh_on:
            # máshonnan (pl. parancssorból) kikapcsolt SSH: a VNC sem maradhat
            self._vnc_sync_with_ssh(False)
        en = bool((self.m.SETTINGS.get("vnc") or {}).get("enabled", True))
        eff_run = running or (bool(os.environ.get("PTH_TEST")) and en and ssh_on)
        self.app.update_vnc_indicator(clients)
        if not self._shown("svc_vnc"):
            return False

        if not ssh_on:
            self.vnc_state_lbl.set_label("Állapot: Áll · SSH kell hozzá")
            self.vnc_req_lbl.set_label("SSH kell hozzá – kapcsold be előbb az SSH (távoli belépés) oldalon.")
            self.vnc_on_btn.set_sensitive(False)
            self.vnc_off_btn.set_sensitive(False)
            self.vnc_on_btn.remove_css_class("on")
            self.vnc_off_btn.add_css_class("on")
        else:
            self.vnc_on_btn.set_sensitive(True)
            self.vnc_off_btn.set_sensitive(True)
            if eff_run:
                cli_s = (f" · {clients} néző csatlakozva" if clients > 0
                         else " · nincs aktív néző")
                self.vnc_state_lbl.set_label(f"Állapot: Fut (127.0.0.1:5900){cli_s}")
            elif en:
                self.vnc_state_lbl.set_label("Állapot: Engedélyezve, jelenleg áll")
            else:
                self.vnc_state_lbl.set_label("Állapot: Áll (kikapcsolva)")
            self.vnc_req_lbl.set_label("SSH aktív · a távoli képernyő SSH-alagúton érhető el.")
            for b, on in ((self.vnc_on_btn, en), (self.vnc_off_btn, not en)):
                if on:
                    b.add_css_class("on")
                else:
                    b.remove_css_class("on")

        user, _ip, _host, target = conn_target(ip)
        self.vnc_conn_lbl.set_label(
            f"1. SSH-alagút a számítógépedről:\n"
            f"   ssh -L 5900:localhost:5900 {user}@{target}\n"
            f"2. VNC nézőben (pl. TigerVNC) csatlakozás:\n"
            f"   localhost:5900"
        )
        return False

    def _vnc_set(self, enable):
        if not self._ssh_state.get("active", False):
            self.vnc_status.set_label("SSH kell hozzá – kapcsold be előbb az SSH-t")
            return
        self.m.SETTINGS.setdefault("vnc", {})["enabled"] = bool(enable)
        pth_settings.save(self.m.SETTINGS)
        if os.environ.get("PTH_TEST"):
            self.vnc_status.set_label("Távoli képernyő bekapcsolva (teszt)" if enable else "Távoli képernyő kikapcsolva (teszt)")
            self.refresh_vnc()
            return
        user = pth_settings.login_user()
        if enable:
            def work_on():
                if not is_wayvnc_running():
                    self.m.spawn(["wayvnc", "127.0.0.1", "5900"])
                GLib.idle_add(lambda: (
                    self.vnc_status.set_label("Távoli képernyő (VNC) elindítva (127.0.0.1:5900)"),
                    GLib.timeout_add(450, lambda: (self.refresh_vnc(), False)[1]),
                    False,
                )[-1])
            threading.Thread(target=work_on, daemon=True).start()
        else:
            cmd = ["pkill", "-u", user, "-x", "wayvnc"] if user else ["pkill", "-x", "wayvnc"]
            def done(_rc, _o, _e):
                self.vnc_status.set_label("Távoli képernyő (VNC) leállítva")
                GLib.timeout_add(450, lambda: (self.refresh_vnc(), False)[1])
            self.m.run_async(cmd, done, 5)

    # ==================================================================
    # 4. SSH (svc_ssh) – távoli belépés, jelszó, kulcsok, párosítás
    # ==================================================================
    def _build_ssh(self):
        px = self.px
        page, content, self.ssh_status = self._page("SSH (távoli belépés)")

        # Állapot + ki/be kapcsoló
        _sect("ÁLLAPOT ÉS KAPCSOLÓ", content)
        self.ssh_state_lbl = _wrap_lbl("…", ("info", "mono"))
        content.append(self.ssh_state_lbl)
        srow = Gtk.Box(spacing=px(2), homogeneous=True, margin_top=px(4))
        self.ssh_on_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.ssh_on_btn, "Bekapcsolva")
        self.ssh_on_btn.connect("clicked", lambda *_: self._ssh_enable())
        self.ssh_off_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.ssh_off_btn, "Kikapcsolva")
        self.ssh_off_btn.connect("clicked", lambda *_: self._ssh_disable_clicked())
        srow.append(self.ssh_on_btn)
        srow.append(self.ssh_off_btn)
        content.append(srow)
        self.ssh_warn_lbl = _wrap_lbl(
            "Figyelem: kikapcsoláskor távolról senki sem fér hozzá, és a távoli képernyő (VNC) is megszűnik.",
            ("info-s", "mono", "dim"), margin_top=px(4),
        )
        content.append(self.ssh_warn_lbl)

        # Kapcsolódási adatok + ujjlenyomatok
        _sect("KAPCSOLÓDÁSI ADATOK ÉS UJJLENYOMAT", content)
        self.ssh_conn_lbl = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.ssh_conn_lbl)
        self.ssh_fp_lbl = _wrap_lbl("Ujjlenyomatok beolvasása…", ("info-s", "mono", "dim"), margin_top=px(4))
        content.append(self.ssh_fp_lbl)

        # Belépés jelszóval
        _sect("BELÉPÉS JELSZÓVAL", content)
        self.ssh_pw_lbl = _wrap_lbl("…", ("info-s", "mono"))
        content.append(self.ssh_pw_lbl)
        pwrow = Gtk.Box(spacing=px(2), homogeneous=True, margin_top=px(4))
        self.ssh_pw_on_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.ssh_pw_on_btn, "Belépés jelszóval: be")
        self.ssh_pw_on_btn.connect("clicked", lambda *_: self._ssh_set_password_auth(True))
        self.ssh_pw_off_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.ssh_pw_off_btn, "Belépés jelszóval: ki")
        self.ssh_pw_off_btn.connect("clicked", lambda *_: self._ssh_set_password_auth(False))
        pwrow.append(self.ssh_pw_on_btn)
        pwrow.append(self.ssh_pw_off_btn)
        content.append(pwrow)
        self.ssh_pw_hint = _wrap_lbl("", ("info-s", "mono", "dim"))
        content.append(self.ssh_pw_hint)

        # Új kulcs hozzáadása (a: ~/Könyvtár/SSH, b: Párosítási mód)
        _sect("ÚJ KULCS HOZZÁADÁSA", content)
        self.ssh_imp_lbl = _wrap_lbl("…", ("info-s", "mono", "dim"))
        content.append(self.ssh_imp_lbl)
        addrow = Gtk.Box(spacing=px(2), homogeneous=True, margin_top=px(4))
        self.ssh_imp_btn = Gtk.Button(css_classes=["chip"])
        self.m.btn_label(self.ssh_imp_btn, "Kulcs beolvasása")
        self.ssh_imp_btn.connect("clicked", lambda *_: self._ssh_import_keys())
        self.ssh_pair_btn = Gtk.Button(css_classes=["chip", "on"])
        self.m.btn_label(self.ssh_pair_btn, "Párosítási mód (10 perc)")
        self.ssh_pair_btn.connect("clicked", lambda *_: self._ssh_pair_toggle())
        addrow.append(self.ssh_imp_btn)
        addrow.append(self.ssh_pair_btn)
        content.append(addrow)

        # Párosítási mód panel (csak aktív párosításkor látszik)
        self.ssh_pair_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=px(6),
            css_classes=["tile-row"], margin_top=px(6),
        )
        self.ssh_pair_title = _wrap_lbl("", ("info", "mono"))
        self.ssh_pair_cmd = _wrap_lbl("", ("info-s", "mono"))
        self.ssh_pair_box.append(self.ssh_pair_title)
        self.ssh_pair_box.append(self.ssh_pair_cmd)
        self.ssh_pair_box.set_visible(False)
        content.append(self.ssh_pair_box)

        # Engedélyezett kulcsok listája
        _sect("ENGEDÉLYEZETT KULCSOK (~/.ssh/authorized_keys)", content)
        self.ssh_keys_hdr = _wrap_lbl("…", ("info-s", "mono", "dim"))
        content.append(self.ssh_keys_hdr)
        self.ssh_keys_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4), margin_top=px(4))
        content.append(self.ssh_keys_box)
        return page

    def refresh_ssh(self, keep_fps=False):
        def work():
            st = read_ssh_status(self.m)
            keys = parse_authorized_keys()
            pending = list_pending_pub_files()
            fps = None if (keep_fps and self._ssh_fps_loaded) else read_host_fingerprints()
            ip = current_ip(use_cache=False)
            GLib.idle_add(self._ssh_apply, st, keys, pending, fps, ip)
        threading.Thread(target=work, daemon=True).start()

    def _ssh_apply(self, st, keys, pending, fps, ip=Ellipsis):
        self._ssh_state = st
        self._ssh_keys_count = len(keys)
        user, ip, host, target = conn_target(ip)
        self._ssh_conn = (user, target)
        if not self._shown("svc_ssh"):
            return False
        active = st["active"]
        pw_auth = st["password_auth"]
        p_until = st["pairing_until"]
        now_ep = int(time.time())
        pairing = active and p_until > now_ep

        # Állapot + kapcsoló
        self.ssh_state_lbl.set_label("Állapot: Fut (:22)" if active else "Állapot: Áll (kikapcsolva)")
        if not self._ssh_disable_armed:
            self.m.btn_label(self.ssh_off_btn, "Kikapcsolva")
            self.ssh_off_btn.remove_css_class("danger")
        for b, on in ((self.ssh_on_btn, active), (self.ssh_off_btn, not active)):
            if on:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")

        # Kapcsolódás + ujjlenyomatok
        clines = [f"Parancs: ssh {user}@{target}"]
        if ip and host:
            clines.append(f"Vagy:    ssh {user}@{host}.local")
        self.ssh_conn_lbl.set_label("\n".join(clines))

        if fps is not None:
            self._ssh_fps_loaded = True
            if fps:
                fp_lines = ["A gép ujjlenyomatai (első csatlakozáshoz):"]
                for algo, fp, bits in fps:
                    fp_lines.append(f"  {algo:<8} ({bits} bit)  {fp}")
                self.ssh_fp_lbl.set_label("\n".join(fp_lines))
            else:
                self.ssh_fp_lbl.set_label("A gép ujjlenyomatai nem olvashatók (/etc/ssh/ssh_host_*_key.pub).")

        # Jelszavas belépés
        if pairing and not st["pairing_restore"]:
            self.ssh_pw_lbl.set_label("Jelszavas belépés: ideiglenesen engedélyezve (párosítási mód)")
        elif pw_auth:
            self.ssh_pw_lbl.set_label("Jelszavas belépés: bekapcsolva (kulccsal és jelszóval is)")
        else:
            self.ssh_pw_lbl.set_label("Jelszavas belépés: kikapcsolva (csak SSH kulccsal)")

        for b, on in ((self.ssh_pw_on_btn, pw_auth), (self.ssh_pw_off_btn, not pw_auth)):
            if on:
                b.add_css_class("on")
            else:
                b.remove_css_class("on")

        can_disable_pw = len(keys) >= 1
        self.ssh_pw_off_btn.set_sensitive(can_disable_pw and not self._ssh_busy)
        self.ssh_pw_on_btn.set_sensitive(not self._ssh_busy)
        if not can_disable_pw:
            self.ssh_pw_hint.set_label("A jelszavas belépés csak akkor kapcsolható ki, ha van legalább egy kulcs.")
        else:
            self.ssh_pw_hint.set_label("Beállításfájl: /etc/ssh/sshd_config.d/10-pi5-touch-home.conf")

        # Új kulcs (.pub beolvasás + párosítási mód)
        n_pend = len(pending)
        pend_txt = f"Várakozó .pub fájlok: {n_pend} db" if n_pend else "Jelenleg nincs új .pub fájl a mappában"
        self.ssh_imp_lbl.set_label(
            f"Másolj .pub fájl(oka)t a ~/{pth_settings.LIBRARY_NAME}/SSH mappába → „Kulcs beolvasása”.\n{pend_txt}")
        self.ssh_imp_btn.set_sensitive(not self._ssh_busy)
        self.ssh_pair_btn.set_sensitive(active and not self._ssh_busy)

        if pairing:
            self.m.btn_label(self.ssh_pair_btn, "Párosítás lezárása most")
            self.ssh_pair_btn.remove_css_class("on")
            self.ssh_pair_btn.add_css_class("danger")
            self.ssh_pair_box.set_visible(True)
            self._ssh_update_pairing_text(user, target)
            if not self._pair_tick_src:
                self._pair_tick_src = GLib.timeout_add_seconds(1, self._ssh_pair_tick)
        else:
            self.m.btn_label(self.ssh_pair_btn, "Párosítási mód (10 perc)")
            self.ssh_pair_btn.remove_css_class("danger")
            self.ssh_pair_btn.add_css_class("on")
            self.ssh_pair_box.set_visible(False)

        # Kulcsok listája
        self._ssh_render_keys(keys, pw_auth)
        return False

    def _ssh_update_pairing_text(self, user=None, target=None):
        if not user or not target:
            # a legutóbbi frissítés adata (alfolyamat nélkül, a fő szálon)
            user, target = self._ssh_conn
            if not user or not target:
                user, _ip, _host, target = conn_target()
        left = max(0, self._ssh_state.get("pairing_until", 0) - int(time.time()))
        mm, ss = divmod(left, 60)
        restore_s = "lejáratkor a jelszavas belépés magától visszazár" if not self._ssh_state.get("pairing_restore", True) else "10 perc múlva magától lezár"
        self.ssh_pair_title.set_label(f"Párosítási mód aktív · hátralévő idő: {mm:02d}:{ss:02d} ({restore_s})")
        self.ssh_pair_cmd.set_label(
            f"Linux / macOS gépről:\n"
            f"  ssh-copy-id {user}@{target}\n"
            f"Windows PowerShell-ből:\n"
            f"  type $env:USERPROFILE\\.ssh\\id_ed25519.pub | ssh {user}@{target} "
            f"\"mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys\""
        )

    def _ssh_pair_tick(self):
        if self.app.stack.get_visible_child_name() != "svc_ssh":
            self._pair_tick_src = 0
            return False
        until = self._ssh_state.get("pairing_until", 0)
        if not until:
            self._pair_tick_src = 0
            return False
        left = until - int(time.time())
        if left <= 0:
            self._pair_tick_src = 0
            self._ssh_pair_stop(auto=True)
            return False
        self._ssh_update_pairing_text()
        return True

    def _ssh_render_keys(self, keys, pw_auth):
        px = self.px
        if not keys:
            if self._ssh_keys_sig != "empty":
                self._ssh_keys_sig = "empty"
                self.m.clear(self.ssh_keys_box)
            self.ssh_keys_hdr.set_label("Nincs még mentett SSH kulcs (~/.ssh/authorized_keys).")
            return
        locked_last = (len(keys) <= 1 and not pw_auth)
        hdr = f"{len(keys)} engedélyezett kulcs"
        if locked_last:
            hdr += " · az utolsó kulcs jelszavas belépés nélkül nem törölhető"
        self.ssh_keys_hdr.set_label(hdr)

        sig = (
            tuple((k["id"], k["comment"], k["type_label"], k["age_text"],
                   bool(self._ssh_key_armed.get(k["id"]))) for k in keys),
            locked_last,
            self._ssh_busy,
        )
        if sig == self._ssh_keys_sig:
            return
        self._ssh_keys_sig = sig
        self.m.clear(self.ssh_keys_box)

        for k in keys:
            row = Gtk.Box(spacing=px(12), css_classes=["tile-row"], valign=Gtk.Align.CENTER)
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2), hexpand=True)
            vb.append(_line_lbl(k["comment"], ("info",)))
            vb.append(_line_lbl(f"{k['type_label']} · bent van: {k['age_text']}", ("info-s", "mono", "dim")))
            row.append(vb)

            del_btn = Gtk.Button(css_classes=["back"])
            kid = k["id"]
            if self._ssh_key_armed.get(kid):
                self.m.btn_label(del_btn, "Biztos? Törlés")
                del_btn.add_css_class("danger")
            else:
                self.m.btn_label(del_btn, "Törlés")
            del_btn.set_size_request(px(190), -1)
            del_btn.set_sensitive(not locked_last and not self._ssh_busy)
            del_btn.connect("clicked", lambda _b, item=k: self._ssh_delete_key_clicked(item))
            row.append(del_btn)
            self.ssh_keys_box.append(row)

    def _ssh_delete_key_clicked(self, item):
        kid = item["id"]
        if not self._ssh_key_armed.get(kid):
            self._ssh_key_armed[kid] = True
            self.ssh_status.set_label(f"Biztosan törlöd ezt a kulcsot ({item['comment']})? Koppints újra (4 mp)")
            self.refresh_ssh(keep_fps=True)

            def reset():
                self._ssh_key_arm_srcs.pop(kid, None)
                if self._ssh_key_armed.pop(kid, False):
                    self.refresh_ssh(keep_fps=True)
                return False
            old_tid = self._ssh_key_arm_srcs.pop(kid, 0)
            if old_tid:
                GLib.source_remove(old_tid)
            self._ssh_key_arm_srcs[kid] = GLib.timeout_add_seconds(4, reset)
            return

        old_tid = self._ssh_key_arm_srcs.pop(kid, 0)
        if old_tid:
            GLib.source_remove(old_tid)
        self._ssh_key_armed.pop(kid, None)
        pw_auth = self._ssh_state.get("password_auth", True)

        # az authorized_keys olvasása/írása háttérszálon, az eredmény a fő szálon jelenik meg
        def work():
            _ok, msg = delete_authorized_key(item["blob"], pw_auth)
            GLib.idle_add(done, msg)

        def done(msg):
            self.ssh_status.set_label(msg)
            self.refresh_ssh(keep_fps=True)
            return False
        threading.Thread(target=work, daemon=True).start()

    def _ssh_import_keys(self):
        self.ssh_status.set_label("Kulcsok beolvasása a ~/Könyvtár/SSH mappából…")

        def work():
            res = import_pub_keys_from_dir()
            GLib.idle_add(self._ssh_import_done, res)
        threading.Thread(target=work, daemon=True).start()

    def _ssh_import_done(self, res):
        if res["files_found"] == 0:
            self.ssh_status.set_label(f"Nincs új .pub fájl a ~/{pth_settings.LIBRARY_NAME}/SSH mappában")
        else:
            parts = []
            if res["added"]:
                parts.append(f"{res['added']} új kulcs hozzáadva")
            if res["duplicates"]:
                parts.append(f"{res['duplicates']} duplikátum kihagyva")
            if res["moved"]:
                parts.append(f"{res['moved']} fájl áthelyezve a beolvasva mappába")
            if res["invalid_files"]:
                parts.append("hibás formátum: " + ", ".join(res["invalid_files"][:3]))
            self.ssh_status.set_label(" · ".join(parts) or "Nem történt módosítás")
        self.refresh_ssh(keep_fps=True)
        return False

    def _ssh_enable(self):
        if self._ssh_busy or self._ssh_state.get("active"):
            return
        self._ssh_busy = True
        self.ssh_status.set_label("SSH bekapcsolása…")

        def done(rc, _o, err):
            self._ssh_busy = False
            if rc == 0:
                # a mentett VNC beállítás szerint a távoli képernyő is újraindul
                self._vnc_sync_with_ssh(True)
                self.ssh_status.set_label("SSH bekapcsolva")
            else:
                e = err.strip().splitlines()
                self.ssh_status.set_label("SSH hiba: " + (e[-1] if e else "nem sikerült"))
            self.refresh_ssh(keep_fps=True)
        self.m.run_async(self.m.root_cmd("ssh", "enable"), done, 15)

    def _ssh_disable_clicked(self):
        if self._ssh_busy or not self._ssh_state.get("active"):
            return
        if not self._ssh_disable_armed:
            self._ssh_disable_armed = True
            self.ssh_off_btn.add_css_class("danger")
            self.m.btn_label(self.ssh_off_btn, "Biztos? Koppints újra")
            self.ssh_status.set_label("Figyelem: távoli elérés és VNC is megszűnik! Koppints újra 4 mp-en belül.")

            def reset():
                self._ssh_disable_src = 0
                if self._ssh_disable_armed:
                    self._ssh_disable_armed = False
                    self.ssh_off_btn.remove_css_class("danger")
                    self.m.btn_label(self.ssh_off_btn, "Kikapcsolva")
                return False
            if self._ssh_disable_src:
                GLib.source_remove(self._ssh_disable_src)
            self._ssh_disable_src = GLib.timeout_add_seconds(4, reset)
            return

        if self._ssh_disable_src:
            GLib.source_remove(self._ssh_disable_src)
            self._ssh_disable_src = 0
        self._ssh_disable_armed = False
        self.ssh_off_btn.remove_css_class("danger")
        self._ssh_busy = True
        self.ssh_status.set_label("SSH és VNC leállítása…")

        def done(rc, _o, err):
            self._ssh_busy = False
            if rc == 0:
                # VNC is megszűnik, mert SSH kell hozzá (a VNC beállítás megmarad)
                self._vnc_sync_with_ssh(False)
                self.ssh_status.set_label("SSH kikapcsolva (a távoli képernyő / VNC is leállt)")
            else:
                e = err.strip().splitlines()
                self.ssh_status.set_label("SSH hiba: " + (e[-1] if e else "nem sikerült"))
            self.refresh_ssh(keep_fps=True)
        self.m.run_async(self.m.root_cmd("ssh", "disable"), done, 15)

    def _ssh_set_password_auth(self, enable):
        if self._ssh_busy:
            return
        if self._ssh_keys_count is None:
            # még nincs friss kulcsszám: háttérszálon számoljuk, majd ugyanide térünk vissza
            def count():
                n = len(parse_authorized_keys())
                GLib.idle_add(retry, n)

            def retry(n):
                if self._ssh_keys_count is None:
                    self._ssh_keys_count = n
                self._ssh_set_password_auth(enable)
                return False
            threading.Thread(target=count, daemon=True).start()
            return
        keys_cnt = self._ssh_keys_count
        if not enable and keys_cnt < 1:
            self.ssh_status.set_label("Legalább egy érvényes SSH kulcs szükséges a kikapcsoláshoz")
            return
        user = pth_settings.login_user()
        self._ssh_busy = True
        self.ssh_status.set_label("Jelszavas SSH belépés beállítása…")

        def done(rc, _o, err):
            self._ssh_busy = False
            if rc == 0:
                self.ssh_status.set_label(
                    "Belépés jelszóval bekapcsolva" if enable else "Belépés jelszóval kikapcsolva (csak kulcs)")
            else:
                e = err.strip().splitlines()
                self.ssh_status.set_label("SSH hiba: " + (e[-1] if e else "nem sikerült"))
            self.refresh_ssh(keep_fps=True)
        self.m.run_async(self.m.root_cmd("ssh", "password", "on" if enable else "off", user), done, 15)

    def _ssh_pair_toggle(self):
        if self._ssh_busy:
            return
        now_ep = int(time.time())
        if self._ssh_state.get("pairing_until", 0) > now_ep:
            self._ssh_pair_stop(auto=False)
            return
        user = pth_settings.login_user()
        self._ssh_busy = True
        self.ssh_status.set_label("Párosítási mód indítása (10 perc)…")

        def done(rc, _o, err):
            self._ssh_busy = False
            if rc == 0:
                self.ssh_status.set_label("Párosítási mód aktív 10 percig – futtasd a parancsot a gépedről")
            else:
                e = err.strip().splitlines()
                self.ssh_status.set_label("Párosítás hiba: " + (e[-1] if e else "nem sikerült"))
            self.refresh_ssh(keep_fps=True)
        self.m.run_async(self.m.root_cmd("ssh", "pair-start", user), done, 15)

    def _ssh_pair_stop(self, auto=False):
        if self._ssh_busy:
            return
        self._ssh_busy = True
        self.ssh_status.set_label("Párosítási mód lezárása…")

        def done(rc, _o, err):
            self._ssh_busy = False
            if rc == 0:
                self.ssh_status.set_label(
                    "Párosítási mód lejárt – visszazárva" if auto else "Párosítási mód lezárva")
            else:
                e = err.strip().splitlines()
                self.ssh_status.set_label("Párosítás lezárás hiba: " + (e[-1] if e else "nem sikerült"))
            self.refresh_ssh(keep_fps=True)
        self.m.run_async(self.m.root_cmd("ssh", "pair-stop"), done, 15)
