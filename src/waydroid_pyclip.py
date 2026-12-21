#!/usr/bin/env python3
"""Pi5 Touch Home – Wayland vágólap-híd a Waydroid clipboard_manager számára.

A Waydroid beépített clipboard_manager szolgáltatása a `pyclip` modult keresi
(`pyclip.copy(value)` és `pyclip.paste()`). Mivel a Debian/Pi OS tárolóban nincs
`python3-pyclip`, ez a modul a `wl-clipboard` (`wl-copy`, `wl-paste`) segítségével
valósítja meg ugyanezt az interfészt Wayland alatt.

- Méretkorlát: legfeljebb 1 MB szöveg megy át egy irányban (a nagyobbat nem
  másolja / nem adja át, és naplózza), így egy óriási vágólap nem fogyasztja el a
  memóriát és nem akasztja meg a Waydroid szolgáltatást.
- Wayland socket: ha a WAYLAND_DISPLAY nincs megadva vagy nem él, a
  $XDG_RUNTIME_DIR/wayland-* socketek közül az első élőt használja (wayland-0
  előnyben), nem csak a beégetett wayland-0-t.
- Hibanapló: ~/.cache/pi5-touch-home/clipboard.log (ismétlődő hiba percenként
  legfeljebb egyszer, 64 KB felett forgatva).
"""
import os
import select
import socket
import stat
import subprocess
import time

WL_COPY = os.environ.get("PTH_WL_COPY", "wl-copy")
WL_PASTE = os.environ.get("PTH_WL_PASTE", "wl-paste")
MAX_CLIP_BYTES = 1024 * 1024
LOG_MAX_BYTES = 64 * 1024
_LOG_REPEAT_S = 60.0
_last_log = {}


def _log(msg):
    """Hiba naplózása (ugyanaz az üzenet percenként legfeljebb egyszer)."""
    now_m = time.monotonic()
    if now_m - _last_log.get(msg, -_LOG_REPEAT_S) < _LOG_REPEAT_S:
        return
    _last_log[msg] = now_m
    p = os.path.expanduser("~/.cache/pi5-touch-home/clipboard.log")
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if os.path.exists(p) and os.path.getsize(p) > LOG_MAX_BYTES:
            os.replace(p, p + ".1")
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%F %T')} pyclip: {msg}\n")
    except OSError:
        pass


def _runtime_dir():
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


def _socket_alive(path):
    try:
        if not stat.S_ISSOCK(os.stat(path).st_mode):
            return False
    except OSError:
        return False
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.2)
    try:
        s.connect(path)
        return True
    except OSError:
        return False
    finally:
        s.close()


def find_wayland_display(runtime_dir=None):
    """Az élő Wayland socket neve (pl. „wayland-0”), vagy None.

    Sorrend: a megadott WAYLAND_DISPLAY, majd wayland-0, majd a többi wayland-*
    név szerint. Elavult (nem válaszoló) socketet kihagy."""
    rd = runtime_dir or _runtime_dir()
    cands = []
    cur = os.environ.get("WAYLAND_DISPLAY")
    if cur:
        cands.append(cur)
    cands.append("wayland-0")
    try:
        names = sorted(n for n in os.listdir(rd)
                       if n.startswith("wayland-") and not n.endswith(".lock"))
    except OSError:
        names = []
    cands.extend(names)
    seen = set()
    for name in cands:
        if name in seen:
            continue
        seen.add(name)
        path = name if os.path.isabs(name) else os.path.join(rd, name)
        if _socket_alive(path):
            return name
    return None


def _wayland_env():
    env = dict(os.environ)
    env.setdefault("LC_ALL", "C")
    env.setdefault("LANG", "C")
    if not env.get("XDG_RUNTIME_DIR"):
        env["XDG_RUNTIME_DIR"] = _runtime_dir()
    disp = find_wayland_display(env["XDG_RUNTIME_DIR"])
    if disp:
        env["WAYLAND_DISPLAY"] = disp
    else:
        _log(f"nincs élő Wayland socket ({env['XDG_RUNTIME_DIR']}/wayland-*)")
        env.setdefault("WAYLAND_DISPLAY", "wayland-0")
    return env


def copy(data):
    """Szöveg másolása a Linux Wayland vágólapra (Android -> Linux)."""
    if data is None:
        text = ""
    elif isinstance(data, (bytes, bytearray)):
        text = bytes(data).decode("utf-8", errors="replace")
    else:
        text = str(data)

    raw = text.encode("utf-8")
    if len(raw) > MAX_CLIP_BYTES:
        _log(f"copy: túl nagy szöveg ({len(raw)} bájt > {MAX_CLIP_BYTES}), nem másolva")
        return

    wl_copy = os.environ.get("PTH_WL_COPY", WL_COPY)
    env = _wayland_env()
    try:
        if text == "":
            r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                [wl_copy, "--clear"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
                env=env,
            )
        else:
            # Fontos: a wl-copy háttérfolyamatot indít a Wayland kiválasztás kiszolgálására,
            # ezért stdout/stderr MINDIG DEVNULL kell legyen (különben a pipe blokkolna).
            r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                [wl_copy, "--type", "text/plain;charset=utf-8"],
                input=raw,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
                env=env,
            )
        if r.returncode != 0:
            _log(f"copy: a wl-copy hibakóddal lépett ki ({r.returncode})")
    except subprocess.TimeoutExpired:
        _log("copy: a wl-copy nem válaszolt 2 mp alatt")
    except OSError as e:
        _log(f"copy: a wl-copy nem indítható ({e.strerror or e})")


def _read_limited(cmd, env, limit, timeout):
    """A parancs kimenete legfeljebb limit bájtig; több / időtúllépés → None."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                         stdin=subprocess.DEVNULL, env=env)
    buf = bytearray()
    deadline = time.monotonic() + timeout
    too_big = False
    try:
        fd = p.stdout.fileno()
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                _log(f"paste: a {os.path.basename(cmd[0])} nem válaszolt {timeout:g} mp alatt")
                return None, None
            ready, _w, _x = select.select([fd], [], [], left)
            if not ready:
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            buf += chunk
            if len(buf) > limit:
                too_big = True
                break
    finally:
        if p.poll() is None:
            p.kill()
        try:
            p.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass
        p.stdout.close()
    if too_big:
        _log(f"paste: túl nagy vágólap (> {limit} bájt), nem adjuk át")
        return None, None
    return p.returncode, bytes(buf)


def paste():
    """Szöveg olvasása a Linux Wayland vágólapról (Linux -> Android). Mindig str-t ad."""
    wl_paste = os.environ.get("PTH_WL_PASTE", WL_PASTE)
    env = _wayland_env()
    try:
        lt = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            [wl_paste, "--list-types"],
            capture_output=True, text=True, timeout=1.5, env=env,
        )
    except subprocess.TimeoutExpired:
        _log("paste: a wl-paste --list-types nem válaszolt 1,5 mp alatt")
        return ""
    except OSError as e:
        _log(f"paste: a wl-paste nem indítható ({e.strerror or e})")
        return ""
    if lt.returncode != 0 or not lt.stdout:
        return ""      # üres vágólap: nem hiba

    types = [t.strip() for t in lt.stdout.splitlines() if t.strip()]
    chosen = None
    for cand in ("text/plain;charset=utf-8", "text/plain", "UTF8_STRING", "STRING"):
        if cand in types:
            chosen = cand
            break
    if chosen is None:
        chosen = next((t for t in types if t.startswith("text/")), None)
    if chosen is None:
        return ""

    try:
        rc, out = _read_limited([wl_paste, "--no-newline", "--type", chosen], env,
                                MAX_CLIP_BYTES, 1.5)
    except OSError as e:
        _log(f"paste: a wl-paste nem indítható ({e.strerror or e})")
        return ""
    if rc is None:
        return ""
    if rc != 0:
        _log(f"paste: a wl-paste hibakóddal lépett ki ({rc})")
        return ""
    return out.decode("utf-8", errors="replace")
