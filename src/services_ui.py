#!/usr/bin/env python3
"""Pi5 Touch Home – Szolgáltatások háttérlogikája (GTK nélkül).

A felület a settings_services.py-ban van (Beállítások › Szolgáltatások: Bemondások, SMB,
VNC, SSH). Ez a modul csak az állapotolvasást és a fájlműveleteket adja: SSH-kulcsok
(authorized_keys, .pub import, metaadatok, törlés), ujjlenyomatok, VNC-kliensek, IP-cím.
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
import subprocess
import time

import settings as pth_settings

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
