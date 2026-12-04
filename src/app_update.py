#!/usr/bin/env python3
"""Pi5 Touch Home – GitHub frissítés-ellenőrzés (token nélkül, stabil és dev ág).

GTK-független modul, amelyet az updates.py és a homokozó tesztek is használnak.
- Stabil csatorna: GET /repos/<owner>/<repo>/releases/latest
- Fejlesztői (dev) csatorna: GET /repos/<owner>/<repo>/commits/dev
"""
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

GITHUB_REPO = os.environ.get("PTH_GITHUB_REPO", "pegaverz/pi5-touch-home")
GITHUB_API = os.environ.get("PTH_GITHUB_API", "https://api.github.com").rstrip("/")
VERSION_FILE = os.environ.get("PTH_VERSION", "/opt/pi5-touch-home/VERSION")
APP_UPDATE_FILE = os.environ.get(
    "PTH_APP_UPDATE_FILE",
    os.path.expanduser("~/.cache/pi5-touch-home/app-update.json"),
)
CHECK_INTERVAL_SEC = 24 * 3600
MAX_RESPONSE_BYTES = 1024 * 1024

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-.]([A-Za-z0-9.]+))?$")
_HEX_RE = re.compile(r"^[0-9a-f]{7,40}$", re.I)


def parse_semver(tag):
    """'v0.1.0' -> (0, 1, 0, ''); ha nem érvényes, None."""
    if not tag or not isinstance(tag, str):
        return None
    m = _SEMVER_RE.match(tag.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) or "")


def is_newer_version(latest_tag, current_tag):
    """Igaz, ha latest_tag szigorúan újabb, mint current_tag."""
    lv = parse_semver(latest_tag)
    if lv is None:
        return False
    cv = parse_semver(current_tag)
    if cv is None:
        return True
    if lv[:3] != cv[:3]:
        return lv[:3] > cv[:3]
    # Prerelease (pl. 0.2.0-rc1) régebbi a végleges 0.2.0-nál
    if cv[3] and not lv[3]:
        return True
    if not cv[3] and lv[3]:
        return False
    return _prerelease_key(lv[3]) > _prerelease_key(cv[3])


def _prerelease_key(pre):
    """Prerelease összehasonlító kulcs számértékkel: rc2 < rc10, alpha < beta,
    a szám-azonosító kisebb a betűsnél (semver), rövidebb előtag kisebb."""
    key = []
    for ident in pre.split("."):
        for tok in re.findall(r"\d+|\D+", ident):
            key.append((0, int(tok), "") if tok.isdigit() else (1, 0, tok))
        key.append((-1, 0, ""))  # azonosító-határ
    return key


def same_version(a, b):
    pa, pb = parse_semver(a), parse_semver(b)
    return (pa is not None and pb is not None and pa[:3] == pb[:3]
            and _prerelease_key(pa[3]) == _prerelease_key(pb[3]))


def _tag_commit(api, rep, tag, timeout=10):
    """A kiadási címke commitja (rövid sha), vagy None, ha nem kérdezhető le."""
    try:
        code, data = _http_get_json(f"{api}/repos/{rep}/commits/{tag}", timeout=timeout)
    except RuntimeError:
        return None
    if code != 200 or not isinstance(data, dict):
        return None
    sha = str(data.get("sha") or "")[:7].lower()
    return sha if _HEX_RE.fullmatch(sha) else None


def read_installed_version(version_path=None):
    """Beolvassa a /opt/pi5-touch-home/VERSION fájlt.

    Visszaad: {"version": "v0.1.0", "commit": "f79c604", "date": "2026-12-03", "modified": False, "raw": "..."}
    """
    p = version_path or os.environ.get("PTH_VERSION", VERSION_FILE)
    raw = ""
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            raw = f.read().strip()
    except OSError:
        pass
    tokens = raw.split()
    mod = "modified" in tokens or "modositva" in tokens
    clean = [t for t in tokens if t not in ("modified", "modositva", "-")]
    version = ""
    commit = ""
    datum = ""
    for t in clean:
        if t == "ismeretlen":
            continue
        if not version and parse_semver(t) is not None:
            version = t if t.startswith("v") else f"v{t}"
        elif not datum and re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
            datum = t
        elif not commit and _HEX_RE.fullmatch(t):
            commit = t[:7].lower()
    return {
        "version": version,
        "commit": commit,
        "date": datum,
        "modified": mod,
        "raw": raw,
    }


def _format_iso_date(iso_str):
    if not iso_str or not isinstance(iso_str, str):
        return ""
    try:
        s = iso_str.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso_str[:16].replace("T", " ")


def _http_get_json(url, timeout=10):
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "pi5-touch-home",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            # Méretkorlát: egy hibás / rosszindulatú válasz ne töltse fel a memóriát
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise RuntimeError("túl nagy válasz a GitHubtól")
            return resp.status, json.loads(raw.decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise RuntimeError(str(e))


def read_cached_state(cache_path=None):
    """Beolvassa az elmentett GitHub frissítési állapotot (vagy demo módot)."""
    if os.environ.get("PTH_DEMO_APP_UPDATE") == "1":
        dev = os.environ.get("PTH_DEMO_APP_DEV") == "1"
        if dev:
            return {
                "channel": "dev",
                "current_version": "v0.1.0",
                "current_commit": "f79c604",
                "latest_version": "dev",
                "latest_commit": "a9c4e12",
                "latest_date": "2026-12-03 18:20",
                "ref": "a9c4e12",
                "notes": "Fejlesztői tesztváltozat: új GitHub frissítő és javítások.",
                "available": True,
                "status": "update_available",
                "checked": "2026-12-03 18:25",
                "epoch": int(time.time()),
                "error": "",
            }
        return {
            "channel": "stable",
            "current_version": "v0.1.0",
            "current_commit": "f79c604",
            "latest_version": "v0.2.0",
            "latest_commit": "",
            "latest_date": "2026-12-03 18:20",
            "ref": "v0.2.0",
            "notes": "- Beépített GitHub frissítés\n- Stabilitási javítások\n- Gyorsabb indulás",
            "available": True,
            "status": "update_available",
            "checked": "2026-12-03 18:25",
            "epoch": int(time.time()),
            "error": "",
        }
    p = cache_path or os.environ.get("PTH_APP_UPDATE_FILE", APP_UPDATE_FILE)
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except (OSError, ValueError):
        pass
    return None


def _atomic_write(path, text, mode=None):
    """Egyedi tmp fájl + fsync + os.replace: párhuzamos mentés vagy áramszünet sem
    hagy félkész/összekevert fájlt. A jogosultság a meglévő fájlé (új fájlnál 0644)."""
    if mode is None:
        try:
            mode = os.stat(path).st_mode & 0o7777
        except OSError:
            mode = 0o644
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_cached_state(state, cache_path=None):
    p = cache_path or os.environ.get("PTH_APP_UPDATE_FILE", APP_UPDATE_FILE)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        _atomic_write(p, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    except OSError:
        pass


def check_github(dev_channel=False, api_base=None, repo=None, version_path=None, cache_path=None, timeout=10):
    """Lekérdezi a GitHub API-t (token nélkül), összeveti a telepített verzióval és menti a cache-be."""
    api = (api_base or os.environ.get("PTH_GITHUB_API", GITHUB_API)).rstrip("/")
    rep = repo or os.environ.get("PTH_GITHUB_REPO", GITHUB_REPO)
    inst = read_installed_version(version_path)
    channel = "dev" if dev_channel else "stable"
    now_str = time.strftime("%Y-%m-%d %H:%M")
    now_ep = int(time.time())

    base = {
        "channel": channel,
        "current_version": inst["version"] or "ismeretlen",
        "current_commit": inst["commit"],
        "current_date": inst["date"],
        "latest_version": "",
        "latest_commit": "",
        "latest_date": "",
        "ref": "",
        "notes": "",
        "available": False,
        "status": "up_to_date",
        "checked": now_str,
        "epoch": now_ep,
        "error": "",
    }

    try:
        if channel == "dev":
            url = f"{api}/repos/{rep}/commits/dev"
            code, data = _http_get_json(url, timeout=timeout)
            if code == 404:
                base["status"] = "no_release"
                base["error"] = "A dev ág nem található a GitHubon."
            elif code == 403:
                base["status"] = "error"
                base["error"] = "GitHub API korlát elérve – próbáld meg később."
            elif code != 200 or not isinstance(data, dict):
                base["status"] = "error"
                base["error"] = f"GitHub API hiba (HTTP {code})"
            else:
                sha = str(data.get("sha") or "")[:7].lower()
                commit_obj = data.get("commit") or {}
                committer = commit_obj.get("committer") or commit_obj.get("author") or {}
                cdate = _format_iso_date(committer.get("date") or "")
                msg = str(commit_obj.get("message") or "").strip()
                base["latest_version"] = "dev"
                base["latest_commit"] = sha
                base["latest_date"] = cdate
                base["ref"] = sha or "dev"
                base["notes"] = msg[:600]
                if sha and sha != inst["commit"]:
                    base["available"] = True
                    base["status"] = "update_available"
                else:
                    base["available"] = False
                    base["status"] = "up_to_date"
        else:
            url = f"{api}/repos/{rep}/releases/latest"
            code, data = _http_get_json(url, timeout=timeout)
            if code == 404:
                base["status"] = "no_release"
                base["notes"] = ""
                base["available"] = False
            elif code == 403:
                base["status"] = "error"
                base["error"] = "GitHub API korlát elérve – próbáld meg később."
            elif code != 200 or not isinstance(data, dict):
                base["status"] = "error"
                base["error"] = f"GitHub API hiba (HTTP {code})"
            else:
                tag = str(data.get("tag_name") or "").strip()
                notes = str(data.get("body") or "").strip()
                pub = _format_iso_date(data.get("published_at") or "")
                base["latest_version"] = tag
                base["latest_date"] = pub
                base["ref"] = tag
                base["notes"] = notes[:1200]
                if tag and is_newer_version(tag, inst["version"]):
                    base["available"] = True
                    base["status"] = "update_available"
                elif (tag and inst["commit"] and same_version(tag, inst["version"])
                        and (tag_sha := _tag_commit(api, rep, tag, timeout))
                        and tag_sha != inst["commit"]):
                    # Azonos verziószám, de más commit (pl. dev ágról jött): a stabil
                    # kiadás visszaállítását ajánljuk fel
                    base["available"] = True
                    base["status"] = "update_available"
                    base["reinstall"] = True
                    base["latest_commit"] = tag_sha
                else:
                    base["available"] = False
                    base["status"] = "up_to_date"
    except RuntimeError as e:
        base["status"] = "error"
        base["error"] = f"Nem sikerült elérni a GitHubot: {e}"

    if base["status"] != "error":
        write_cached_state(base, cache_path)
    return base


if __name__ == "__main__":
    import sys
    dev = "--dev" in sys.argv[1:]
    res = check_github(dev_channel=dev)
    print(json.dumps(res, ensure_ascii=False, indent=2))
