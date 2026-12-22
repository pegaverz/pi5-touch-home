#!/usr/bin/env python3
"""Pi5 Touch Home – GitHub frissítés-ellenőrzés (token nélkül, stabil és dev ág).

GTK-független modul, amelyet az updates.py és a homokozó tesztek is használnak.
- Stabil csatorna: GET /repos/<owner>/<repo>/releases/latest (+ PLATFORM ellenőrzés)
- Fejlesztői (dev) csatorna: GET /repos/<owner>/<repo>/commits/<branch> (+ PLATFORM és compare ellenőrzés)
"""
import base64
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

try:
    import settings as _pth_settings
except ImportError:  # pragma: no cover - izolált futtatás
    _pth_settings = None

GITHUB_REPO = os.environ.get(
    "PTH_GITHUB_REPO",
    _pth_settings.DEFAULT_GITHUB_REPO if _pth_settings is not None else "pegaverz/pi5-touch-home",
)
GITHUB_API = os.environ.get("PTH_GITHUB_API", "https://api.github.com").rstrip("/")
DEV_BRANCH = os.environ.get("PTH_DEV_BRANCH", "dev")
REQUIRED_PLATFORM = os.environ.get("PTH_REQUIRED_PLATFORM", "debian-trixie-arm64")
PLATFORM_FILE = "PLATFORM"
VERSION_FILE = os.environ.get("PTH_VERSION", "/opt/pi5-touch-home/VERSION")
APP_INSTALLED_FILE = os.environ.get("PTH_APP_INSTALLED", "/var/lib/pi5-touch-home/app-installed")
APP_UPDATE_FILE = os.environ.get(
    "PTH_APP_UPDATE_FILE",
    os.path.expanduser("~/.cache/pi5-touch-home/app-update.json"),
)
ETAG_FILE = os.path.expanduser("~/.cache/pi5-touch-home/github-etag.json")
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


def clean_release_notes(text, max_chars=1200):
    """Markdown jelölők (##, **, *, `, linkek) eltávolítása olvasható magyar szöveggé."""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return ""
    out_lines = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s:
            if out_lines and out_lines[-1] != "":
                out_lines.append("")
            continue
        # Címsorok: ## ... -> tiszta sor (ha vX.Y.Z dátum fejléc a legelső sorban, kihagyható vagy letisztítva marad)
        s = re.sub(r"^#{1,6}\s+", "", s)
        # Markdown link: [szöveg](url) -> szöveg
        s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
        # Kódkijelölés és félkövér / dőlt jelölők
        s = re.sub(r"`([^`]+)`", r"\1", s)
        s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
        s = re.sub(r"__([^_]+)__", r"\1", s)
        s = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"\1", s)
        # Listajelek -> egységes pont
        s = re.sub(r"^[-*+]\s+", "• ", s)
        s = s.strip()
        if s:
            out_lines.append(s)
    while out_lines and out_lines[-1] == "":
        out_lines.pop()
    cleaned = "\n".join(out_lines)
    if max_chars and len(cleaned) > max_chars:
        cut = cleaned[:max_chars]
        # Ne vágjon szót vagy sort félbe
        nl = cut.rfind("\n")
        sp = cut.rfind(" ")
        pos = nl if nl >= max_chars // 2 else (sp if sp >= max_chars // 2 else max_chars)
        cleaned = cut[:pos].rstrip(" ,;:-•\n") + "…"
    return cleaned


def platform_supports_target(content, required=None):
    """Igaz, ha a PLATFORM fájl tartalma tartalmazza a kötelező célplatform-jelölőt."""
    req = (required or os.environ.get("PTH_REQUIRED_PLATFORM", REQUIRED_PLATFORM)).strip().lower()
    if not req:
        return True
    for ln in str(content or "").splitlines():
        tok = ln.split("#", 1)[0].strip().lower()
        if tok == req:
            return True
    return False


def _check_ref_platform(api, rep, ref, timeout=10, etags=None):
    """Ellenőrzi a tároló PLATFORM fájlját az adott ref-nél.

    Visszaad:
      True  – támogatja a jelenlegi Raspberry Pi OS (Debian 13 trixie arm64) platformot,
      False – hiányzik a PLATFORM fájl (pl. régi kiadás/ág) vagy más platform,
      None  – átmeneti API/hálózati hiba (nem minősíthető inkompatibilisnek).
    """
    if not ref:
        return False
    qref = urllib.parse.quote(str(ref), safe="")
    url = f"{api}/repos/{rep}/contents/{PLATFORM_FILE}?ref={qref}"
    try:
        code, data = _http_get_json(url, timeout=timeout, etags=etags)
    except RuntimeError:
        return None
    if code == 404:
        return False
    if code != 200 or not isinstance(data, dict):
        return None
    raw_content = data.get("content")
    if not isinstance(raw_content, str):
        return False
    enc = str(data.get("encoding") or "").lower()
    if enc == "base64":
        try:
            decoded = base64.b64decode(raw_content).decode("utf-8", errors="replace")
        except Exception:
            return False
    else:
        decoded = raw_content
    return platform_supports_target(decoded)


def _compare_commits(api, rep, base_ref, head_ref, timeout=10, etags=None):
    """Összeveti a telepített (base_ref) és a távoli (head_ref) commitot GitHub compare API-val.

    Visszaad: (status, ahead_by, behind_by) vagy None hiba / ismeretlen commit esetén.
    status értékei: 'ahead' (head újabb), 'identical', 'behind' (base újabb), 'diverged'.
    """
    if not base_ref or not head_ref:
        return None
    b = urllib.parse.quote(str(base_ref), safe="")
    h = urllib.parse.quote(str(head_ref), safe="")
    url = f"{api}/repos/{rep}/compare/{b}...{h}"
    try:
        code, data = _http_get_json(url, timeout=timeout, etags=etags)
    except RuntimeError:
        return None
    if code != 200 or not isinstance(data, dict):
        return None
    status = str(data.get("status") or "").strip().lower()
    if status not in ("ahead", "behind", "identical", "diverged"):
        return None
    try:
        ahead = int(data.get("ahead_by") or 0)
        behind = int(data.get("behind_by") or 0)
    except (TypeError, ValueError):
        return None
    return status, ahead, behind


def _commit_tree_sha(data):
    """Kinyeri a GitHub commit objektum fa-azonosítóját (tree SHA), vagy None."""
    if not isinstance(data, dict):
        return None
    commit = data.get("commit")
    if not isinstance(commit, dict):
        return None
    tree = commit.get("tree")
    if not isinstance(tree, dict):
        return None
    sha = str(tree.get("sha") or "").strip().lower()
    return sha if _HEX_RE.fullmatch(sha) else None


def _tag_commit(api, rep, tag, timeout=10, etags=None):
    """A kiadási címke commitja (rövid sha), vagy None, ha nem kérdezhető le."""
    sha, _tree = _commit_info(api, rep, tag, timeout=timeout, etags=etags)
    return sha


def _commit_info(api, rep, ref, timeout=10, etags=None):
    """(rövid commit sha, teljes tree sha) az adott ref-re, vagy (None, None)."""
    if not ref:
        return None, None
    qref = urllib.parse.quote(str(ref), safe="")
    try:
        code, data = _http_get_json(f"{api}/repos/{rep}/commits/{qref}", timeout=timeout, etags=etags)
    except RuntimeError:
        return None, None
    if code != 200 or not isinstance(data, dict):
        return None, None
    sha = str(data.get("sha") or "")[:7].lower()
    sha = sha if _HEX_RE.fullmatch(sha) else None
    tree = _commit_tree_sha(data)
    return sha, tree


def read_installed_version(version_path=None, installed_path=None):
    """Beolvassa a /opt/pi5-touch-home/VERSION fájlt (és tartalékként az app-installed fájlt).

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
    if not commit:
        ip = installed_path or os.environ.get("PTH_APP_INSTALLED", APP_INSTALLED_FILE)
        try:
            with open(ip, encoding="utf-8", errors="replace") as f:
                cand = f.readline().strip()
            if _HEX_RE.fullmatch(cand):
                commit = cand[:7].lower()
        except OSError:
            pass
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


def _slim(data):
    """Csak a használt mezők kerülnek az ETag gyorsítótárba (a commit válasz diffje nem)."""
    if not isinstance(data, dict):
        return None
    out = {
        k: data[k]
        for k in ("sha", "tag_name", "body", "published_at", "encoding", "status", "ahead_by", "behind_by")
        if k in data
    }
    if isinstance(data.get("content"), str) and len(data["content"]) <= 2048:
        out["content"] = data["content"]
    c = data.get("commit")
    if isinstance(c, dict):
        out["commit"] = {k: c[k] for k in ("message", "committer", "author", "tree") if k in c}
    return out


def load_etags(path=None):
    p = path or os.environ.get("PTH_GITHUB_ETAG_FILE", ETAG_FILE)
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_etags(etags, path=None):
    p = path or os.environ.get("PTH_GITHUB_ETAG_FILE", ETAG_FILE)
    keep = dict(list(etags.items())[-16:])
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        _atomic_write(p, json.dumps(keep, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _http_get_json(url, timeout=10, etags=None):
    """GET + JSON. Ha etags (dict) meg van adva, feltételes kérés (If-None-Match): a 304
    válasz nem fogyasztja a GitHub API korlátját, ilyenkor a gyorsítótárazott adat jön vissza."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "pi5-touch-home",
    }
    ent = etags.get(url) if isinstance(etags, dict) else None
    if isinstance(ent, dict) and ent.get("etag") and isinstance(ent.get("data"), dict):
        headers["If-None-Match"] = str(ent["etag"])
    else:
        ent = None
    req = urllib.request.Request(url, headers=headers)  # noqa: S310  # kizárólag konstans https://api.github.com URL
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310  # kizárólag konstans https://api.github.com URL  # nosec B310
            # Méretkorlát: egy hibás / rosszindulatú válasz ne töltse fel a memóriát
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise RuntimeError("túl nagy válasz a GitHubtól")
            data = json.loads(raw.decode("utf-8", errors="replace"))
            et = resp.headers.get("ETag")
            if isinstance(etags, dict) and resp.status == 200 and et and _slim(data) is not None:
                etags.pop(url, None)
                etags[url] = {"etag": et, "data": _slim(data)}
            return resp.status, data
    except urllib.error.HTTPError as e:
        if e.code == 304 and ent is not None:
            return 200, ent["data"]
        return e.code, None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise RuntimeError(str(e)) from e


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
    """Egyedi tmp fájl + fsync + os.replace (settings.atomic_write közös segéd)."""
    if _pth_settings is not None:
        _pth_settings.atomic_write(path, text, mode=mode)
        return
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


def check_github(dev_channel=False, api_base=None, repo=None, version_path=None, cache_path=None, timeout=10,
                 write_cache=True, etag_path=None, dev_branch=None):
    """Lekérdezi a GitHub API-t (token nélkül, ETag-gel), összeveti a telepített verzióval és
    menti a cache-be (write_cache=False: a hívó menti, pl. ha az eredmény még érvényes).

    Pi OS-en kizárólag olyan kiadást vagy ágat ajánl fel, amelyben a PLATFORM jelölő
    tartalmazza a célplatformot (`debian-trixie-arm64`)."""
    etags = load_etags(etag_path)
    api = (api_base or os.environ.get("PTH_GITHUB_API", GITHUB_API)).rstrip("/")
    rep = repo or os.environ.get("PTH_GITHUB_REPO", GITHUB_REPO)
    branch = (dev_branch or os.environ.get("PTH_DEV_BRANCH", DEV_BRANCH)).strip() or "dev"
    inst = read_installed_version(version_path)
    channel = "dev" if dev_channel else "stable"
    now_str = time.strftime("%Y-%m-%d %H:%M")
    now_ep = int(time.time())

    base = {
        "channel": channel,
        "branch": branch if channel == "dev" else "main",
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
            url = f"{api}/repos/{rep}/commits/{urllib.parse.quote(branch, safe='')}"
            code, data = _http_get_json(url, timeout=timeout, etags=etags)
            if code == 404:
                base["status"] = "no_release"
                base["error"] = f"A(z) {branch} ág nem található a GitHubon."
            elif code == 403:
                base["status"] = "error"
                base["error"] = "GitHub API korlát elérve – próbáld meg később."
            elif code != 200 or not isinstance(data, dict):
                base["status"] = "error"
                base["error"] = f"GitHub API hiba (HTTP {code})"
            else:
                full_sha = str(data.get("sha") or "").strip().lower()
                sha = full_sha[:7]
                compat = _check_ref_platform(api, rep, full_sha or branch, timeout=timeout, etags=etags)
                if compat is False:
                    base["status"] = "no_release"
                    base["available"] = False
                elif compat is None:
                    base["status"] = "error"
                    base["error"] = "Nem sikerült ellenőrizni a változat platform-támogatását."
                else:
                    commit_obj = data.get("commit") or {}
                    committer = commit_obj.get("committer") or commit_obj.get("author") or {}
                    cdate = _format_iso_date(committer.get("date") or "")
                    msg = clean_release_notes(str(commit_obj.get("message") or ""), max_chars=600)
                    base["latest_version"] = branch
                    base["latest_commit"] = sha
                    base["latest_date"] = cdate
                    base["ref"] = sha or branch
                    base["notes"] = msg
                    if not sha or sha == inst["commit"]:
                        base["available"] = False
                        base["status"] = "up_to_date"
                    elif inst["commit"]:
                        remote_tree = _commit_tree_sha(data)
                        _inst_sha, inst_tree = (
                            _commit_info(api, rep, inst["commit"], timeout=timeout, etags=etags)
                            if remote_tree else (None, None)
                        )
                        if remote_tree and inst_tree and remote_tree == inst_tree:
                            # Azonos fájltartalom (pl. üres visszavezető merge commit)
                            base["available"] = False
                            base["status"] = "up_to_date"
                        else:
                            cmp_res = _compare_commits(api, rep, inst["commit"], full_sha or sha, timeout=timeout, etags=etags)
                            if cmp_res is not None:
                                cmp_st, ahead_by, _behind_by = cmp_res
                                if cmp_st in ("identical", "behind") or ahead_by <= 0:
                                    base["available"] = False
                                    base["status"] = "up_to_date"
                                else:
                                    base["available"] = True
                                    base["status"] = "update_available"
                            else:
                                # Ismeretlen helyi commit (nincs fent GitHubon): dátum alapján csak újabbra jelez
                                c_iso_day = cdate[:10]
                                if inst["date"] and c_iso_day and c_iso_day < inst["date"]:
                                    base["available"] = False
                                    base["status"] = "up_to_date"
                                else:
                                    base["available"] = True
                                    base["status"] = "update_available"
                    else:
                        base["available"] = True
                        base["status"] = "update_available"
        else:
            url = f"{api}/repos/{rep}/releases/latest"
            code, data = _http_get_json(url, timeout=timeout, etags=etags)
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
                compat = _check_ref_platform(api, rep, tag, timeout=timeout, etags=etags) if tag else False
                if compat is False:
                    # A legutóbbi stabil kiadás még nem támogatja ezt a platformot
                    base["status"] = "no_release"
                    base["notes"] = ""
                    base["available"] = False
                elif compat is None:
                    base["status"] = "error"
                    base["error"] = "Nem sikerült ellenőrizni a kiadás platform-támogatását."
                else:
                    notes = clean_release_notes(str(data.get("body") or ""), max_chars=1200)
                    pub = _format_iso_date(data.get("published_at") or "")
                    base["latest_version"] = tag
                    base["latest_date"] = pub
                    base["ref"] = tag
                    base["notes"] = notes
                    if tag and is_newer_version(tag, inst["version"]):
                        tag_sha, tag_tree = _commit_info(api, rep, tag, timeout=timeout, etags=etags) if inst["commit"] else (None, None)
                        _inst_sha, inst_tree = _commit_info(api, rep, inst["commit"], timeout=timeout, etags=etags) if tag_tree else (None, None)
                        if tag_tree and inst_tree and tag_tree == inst_tree:
                            base["available"] = False
                            base["status"] = "up_to_date"
                        else:
                            base["available"] = True
                            base["status"] = "update_available"
                    elif tag and inst["commit"] and same_version(tag, inst["version"]):
                        tag_sha, tag_tree = _commit_info(api, rep, tag, timeout=timeout, etags=etags)
                        if tag_sha and tag_sha != inst["commit"]:
                            _inst_sha, inst_tree = _commit_info(api, rep, inst["commit"], timeout=timeout, etags=etags) if tag_tree else (None, None)
                            if tag_tree and inst_tree and tag_tree == inst_tree:
                                # Azonos fájltartalom (pl. dev ág a visszavezetés után)
                                base["available"] = False
                                base["status"] = "up_to_date"
                            else:
                                # Azonos verziószám, de más tartalom (pl. dev ágról jött): a stabil
                                # kiadás visszaállítását ajánljuk fel
                                base["available"] = True
                                base["status"] = "update_available"
                                base["reinstall"] = True
                                base["latest_commit"] = tag_sha
                        else:
                            base["available"] = False
                            base["status"] = "up_to_date"
                    else:
                        base["available"] = False
                        base["status"] = "up_to_date"
    except RuntimeError as e:
        base["status"] = "error"
        base["error"] = f"Nem sikerült elérni a GitHubot: {e}"

    save_etags(etags, etag_path)
    if write_cache and base["status"] != "error":
        write_cached_state(base, cache_path)
    return base


if __name__ == "__main__":
    import sys
    dev = "--dev" in sys.argv[1:]
    res = check_github(dev_channel=dev)
    print(json.dumps(res, ensure_ascii=False, indent=2))
