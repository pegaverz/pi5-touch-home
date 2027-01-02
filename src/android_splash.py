#!/usr/bin/env python3
"""Pi5 Touch Home – Android (Waydroid) indítókép és villanásmentes átmeneti takarás.

Fix Android-módban indításkor, lerakásból visszahozáskor, app-váltáskor és teljes
képernyőre lépéskor/kilépéskor egy `gtk4-layer-shell` (`Layer.OVERLAY`) takaróréteget
jelenít meg a fix Android-terület és a fejléc helyén:
  - Háttérszín a témához (világos / sötét `design.palette`), középen az app ikonja és neve.
  - Amint az Android-ablak a VÉGLEGES méretben van ÉS kirajzolta a tartalmát, előbb a
    takaróréteg ALATT megjeleníti a fejlécet (`Layer.TOP`), majd 180 ms alatt elhalványul,
    így a fejléc és a kész ablak pontosan egyszerre jelenik meg.
  - Időkorlát (alapból 8 mp; átmeneteknél 2,5 mp): ha addig nem jön kész jel, az indítókép
    garantáltan eltűnik és toast jelzi a hibát.

A `SplashStateMachine` osztály GTK és Wayland nélkül is importálható és egységtesztelhető.
"""
import fnmatch
import os
import time

import android as pth_android
import design as pth_design
import event_log as pth_event_log
import running_apps as pth_running
import settings as pth_settings
import toplevels as pth_toplevels
import window_thumbs as pth_thumbs

try:
    import fs_transition as pth_fs_transition
except Exception:  # pragma: no cover - izolált tesztkörnyezet
    pth_fs_transition = None

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402
    import ds as pth_ds  # noqa: E402
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LS  # noqa: E402
    except Exception:
        LS = None
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    Gdk = None
    Gio = None
    GLib = None
    Gtk = None
    pth_ds = None
    LS = None

DEFAULT_TIMEOUT_S = 45.0
DEFAULT_LINUX_TIMEOUT_S = 15.0
TRANSITION_TIMEOUT_S = 2.5
TIMEOUT_CHECK_WAIT_S = 2.0
MIN_SHOW_LAUNCH_MS = 500
MIN_SHOW_SWITCH_MS = 500
MIN_SHOW_RESUME_MS = 0
MIN_SHOW_TRANSITION_MS = 80
REVEAL_COMMIT_MS = 24     # ~1-2 kompozitor képkocka a Layer.TOP fejléc kirajzolásához
SPINNER_DELAY_MS = 600
LINUX_SIZE_SETTLE_MS = 60
LINUX_BLANK_WAIT_MS = 600

# Rendszer-párbeszédablakok és engedély-/jelszókérők előtagjai (indítókép nem takarhatja őket)
DIALOG_APP_ID_PREFIXES = (
    "xdg-desktop-portal",
    "org.freedesktop.impl.portal",
    "org.gnome.shell.portal",
    "polkit",
    "org.gnome.polkit",
    "gcr-prompter",
    "pinentry",
    "zenity",
    "kdialog",
    "lxqt-sudo",
    "ssh-askpass",
    "org.gnome.keyring",
)


def is_dialog_or_system_prompt(app_id, title=""):
    """Igaz, ha az ablak ismert rendszer-kérdésablak (engedély, jelszó, portál, hiba)."""
    aid = str(app_id or "").strip().lower()
    if any(aid == p or aid.startswith(p) for p in DIALOG_APP_ID_PREFIXES):
        return True
    ttl = str(title or "").strip().lower()
    if ttl and any(k in ttl for k in ("hitelesítés", "jelszó", "authentication", "password", "engedély")):
        return True
    return False


def _desktop_search_dirs():
    home = os.path.expanduser("~")
    return (
        os.path.join(home, ".local/share/applications"),
        os.path.join(home, "snap/chromium/current/.local/share/applications"),
        "/usr/local/share/applications",
        "/usr/share/applications",
        "/var/lib/snapd/desktop/applications",
        "/var/lib/flatpak/exports/share/applications",
    )


def read_desktop_startup_wm_class(desktop_id):
    """Kiolvassa a .desktop fájl StartupWMClass értékét (ha elérhető)."""
    did = str(desktop_id or "").strip()
    if not did:
        return ""
    fname = did if did.endswith(".desktop") else f"{did}.desktop"
    for d in _desktop_search_dirs():
        p = os.path.join(d, fname)
        if not os.path.isfile(p):
            continue
        try:
            in_entry = False
            with open(p, encoding="utf-8", errors="replace") as f:
                for ln in f:
                    s = ln.strip()
                    if s.startswith("["):
                        in_entry = (s == "[Desktop Entry]")
                        continue
                    if in_entry and s.startswith("StartupWMClass="):
                        return s.split("=", 1)[1].strip()
        except OSError:
            continue
    return ""


def extract_desktop_spec(desktop_id="", name="", url="", match="", kind="linux",
                         app_info=None, tile=None, cfg=None):
    """Összeállít egy egységes ablak-illesztési leírót Linux / böngésző / webapp indításhoz."""
    tile = tile or {}
    did = str(desktop_id or tile.get("desktop_id") or "").strip()
    if not did and app_info is not None:
        try:
            did = str(app_info.get_id() or "").strip()
        except Exception:
            did = ""
    wm_class = ""
    if app_info is not None:
        try:
            wm_class = str(app_info.get_startup_wm_class() or "").strip()
        except Exception:
            wm_class = ""
    if not wm_class and did:
        wm_class = read_desktop_startup_wm_class(did)
    eff_url = str(url or "").strip()
    if not eff_url and tile and cfg is not None:
        try:
            eff_url = str(pth_settings.resolve_tile_url(tile, cfg) or "").strip()
        except Exception:
            eff_url = ""
    url_aid = ""
    if eff_url:
        try:
            url_aid = str(pth_settings.webapp_app_id(eff_url) or "").strip()
        except Exception:
            url_aid = ""
    eff_match = str(match or "").strip()
    if not eff_match and tile and cfg is not None:
        try:
            eff_match = str(pth_settings.tile_match(tile, cfg) or "").strip()
        except Exception:
            eff_match = ""
    crx_id = ""
    low_did = did.removesuffix(".desktop").lower()
    if low_did.startswith("chrome-"):
        core = low_did[len("chrome-"):].rsplit("-", 1)[0]
        if core and "_" not in core and "." not in core:
            crx_id = f"crx_{core}"
    eff_kind = str(kind or tile.get("type") or "linux").strip().lower()
    if eff_kind == "app":
        eff_kind = "linux"
    if eff_kind not in ("linux", "webapp", "browser", "command"):
        eff_kind = "linux"
    ident = did or wm_class or url_aid or eff_match or str(name or "").strip()
    if eff_kind == "browser" and not did:
        ident = "chromium"
    low_ident = ident.removesuffix(".desktop").lower()
    return {
        "kind": eff_kind,
        "desktop_id": did,
        "wm_class": wm_class,
        "url": eff_url,
        "url_app_id": url_aid,
        "match": eff_match,
        "crx_id": crx_id,
        "name": str(name or tile.get("name") or "").strip(),
        "app_key": f"win:{low_ident}" if low_ident else "",
        "app_id": (wm_class or url_aid or did.removesuffix(".desktop") or ("chromium" if eff_kind == "browser" else "")),
    }


def desktop_app_id_matches(win_aid, spec):
    """Igaz, ha a Wayland `app_id` az adott Linux / Chromium / webapp leíróhoz tartozik."""
    wa = str(win_aid or "").strip().lower()
    if not wa or pth_toplevels.is_ignored_window(wa, "") or pth_toplevels.is_android_app_id(wa):
        return False
    spec = spec or {}
    kind = str(spec.get("kind") or "linux").lower()
    did = str(spec.get("desktop_id") or "").strip()
    wm_class = str(spec.get("wm_class") or "").strip().lower()
    url_aid = str(spec.get("url_app_id") or "").strip().lower()
    crx_id = str(spec.get("crx_id") or "").strip().lower()
    match = str(spec.get("match") or "").strip().lower()
    url = str(spec.get("url") or "").strip().lower()

    if wm_class and wa == wm_class:
        return True
    if url_aid and wa == url_aid:
        return True
    if crx_id and wa == crx_id:
        return True
    if did and pth_running._matches_desktop_app_id(wa, did):
        return True
    if kind == "browser":
        if wa in ("chromium", "chromium-browser", "google-chrome"):
            return True
        if wa.startswith("chromium") and not wa.startswith("chrome-"):
            return True
    if match:
        if wa == match:
            return True
        if "*" in match or "?" in match:
            if kind == "webapp" or wa.startswith("chrome-"):
                if pth_running._match_wildcard_webapp(wa, match, url):
                    return True
            elif fnmatch.fnmatchcase(wa, match):
                return True
    # Webapp host egyezés: pl. chrome-www.youtube.com__-Default vs chrome-youtube.com*
    if kind == "webapp" and url_aid and wa.startswith("chrome-"):
        host = url_aid.removeprefix("chrome-").split("__", 1)[0].removeprefix("www.")
        if host and host in wa:
            return True
    return False


def find_existing_desktop_window(wins, spec):
    """Megkeresi a már létező (előtérben vagy lerakva) ablakot a Linux/böngésző/webapp leíróhoz."""
    if not wins or not spec:
        return None
    matches = []
    for w in wins:
        aid = str(w.get("app_id") or "")
        ttl = str(w.get("title") or "")
        if pth_toplevels.is_ignored_window(aid, ttl) or pth_toplevels.is_android_app_id(aid):
            continue
        if desktop_app_id_matches(aid, spec):
            matches.append(w)
    if not matches:
        return None
    # Előnyben: aktív → nem minimalizált → első találat
    act = next((w for w in matches if w.get("active") and not w.get("minimized")), None)
    if act is not None:
        return act
    vis = next((w for w in matches if not w.get("minimized")), None)
    if vis is not None:
        return vis
    return matches[0]


def match_launched_desktop_window(win, spec, before_ids=(), before_active_id=None,
                                  before_minimized_ids=(), suppressed_ids=(),
                                  allow_unmatched_new_active=False):
    """Eldönti, hogy egy Wayland ablak lezárhatja-e a Linux/böngésző indítókép várakozását.

    Visszaadja: 'exact' | 'dialog' | 'single_instance' | 'new_active' | None
    """
    if not isinstance(win, dict):
        return None
    aid = str(win.get("app_id") or "").strip()
    ttl = str(win.get("title") or "").strip()
    if pth_toplevels.is_ignored_window(aid, ttl) or pth_toplevels.is_android_app_id(aid):
        return None
    wid = win.get("id")
    if wid in suppressed_ids:
        return None
    is_new = wid not in before_ids
    is_min = bool(win.get("minimized"))
    if is_new and not is_min:
        if desktop_app_id_matches(aid, spec):
            return "exact"
        if is_dialog_or_system_prompt(aid, ttl) or win.get("parent") is not None:
            return "dialog"
        if allow_unmatched_new_active and win.get("active"):
            return "new_active"
        return None
    # Egypéldányos app: új ablak helyett a meglévő jött előre vagy lett visszaállítva
    if not is_new and not is_min and desktop_app_id_matches(aid, spec):
        if win.get("active") and (wid != before_active_id or wid in before_minimized_ids):
            return "single_instance"
        if wid in before_minimized_ids:
            return "single_instance"
    return None


def _is_window_content_drawn(app_id, identifier=None, ident_map=None):
    """Korlátos, legjobb erőfeszítésű PNG ellenőrzés Linux ablakhoz (saját Wayland capture).

    A Pi OS grim 1.4 nem támogatja a `-T` kapcsolót, ezért a `toplevels.capture_toplevel_png`
    (ext-image-copy-capture + wl_shm) eljárást használjuk, amelyet az Appváltó is használ.
    """
    if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return True
    try:
        ident = str(identifier or "").strip()
        if not ident and ident_map is not None:
            aid_low = str(app_id or "").strip().lower()
            for it in (ident_map or ()):
                if str(it.get("app_id") or "").strip().lower() == aid_low and it.get("identifier"):
                    ident = str(it["identifier"])
                    break
        if not ident and not app_id:
            return True
        import tempfile
        fd, tmp = tempfile.mkstemp(prefix=".pth-draw-", suffix=".png")
        os.close(fd)
        try:
            ok = pth_toplevels.capture_toplevel_png(
                tmp, app_id=app_id, identifier=ident, scale=0.25, timeout=0.35,
            )
            if not ok:
                return True
            return not pth_thumbs.is_blank_png(tmp)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except Exception:
        return True


def wait_desktop_visual_ready(spec, before_ids, before_active_id=None,
                              before_minimized_ids=(), suppressed_check=None,
                              proc=None, timeout_s=DEFAULT_LINUX_TIMEOUT_S,
                              cancel_ev=None, settle_ms=LINUX_SIZE_SETTLE_MS,
                              blank_wait_ms=LINUX_BLANK_WAIT_MS,
                              wl_cli=None, close_cli=True,
                              command_exit_grace_s=0.25):
    """Megvárja, míg a Linux/Chromium/webapp ablak megjelenik, végleges méretben van és rajzol.

    Fontos (A2): ha `wl_cli` adott, a `before_ids` / `before_active_id` / `before_minimized_ids`
    halmazok ugyanezen a Wayland-kapcsolaton készüljenek, így két külön kapcsolat objektum-ID-i
    soha nem keverednek.

    Visszaadja: (ok_bool, reason_str, matched_win_or_none)
      reason: 'ready' | 'dialog' | 'single_instance' | 'command_done' | 'cancelled' | 'crashed' | 'timeout'
    """
    if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        if wl_cli is not None and close_cli:
            try:
                wl_cli.close_conn()
            except Exception:
                pass
        return True, "ready", None
    t_start = time.monotonic()
    deadline = t_start + max(0.5, float(timeout_s))
    matched_id = None
    matched_kind = ""
    matched_win = None
    last_sz = None
    sz_stable_since = None
    no_proto_count = 0
    blank_wait_start = None
    cmd_exited_at = None
    suppressed_ids = set()
    is_command = str((spec or {}).get("kind") or "").lower() == "command"

    if wl_cli is None:
        try:
            c = pth_toplevels.WaylandToplevelClient()
            c.connect(timeout=0.5)
            wl_cli = c
            close_cli = True
        except OSError:
            wl_cli = None

    try:
        while True:
            if cancel_ev is not None and cancel_ev.is_set():
                return False, "cancelled", None
            now = time.monotonic()
            # Ha a folyamat kilépett és még nincs ablak
            if matched_id is None and proc is not None:
                rc = proc.poll()
                if rc is not None:
                    if rc != 0 and (now - t_start) >= 0.15:
                        return False, "crashed", None
                    if rc == 0 and is_command:
                        # Ablak nélküli parancs-csempe: rövid türelmi idő után hiba nélkül kész
                        if cmd_exited_at is None:
                            cmd_exited_at = now
                        elif (now - cmd_exited_at) >= float(command_exit_grace_s):
                            return True, "command_done", None

            if wl_cli is not None:
                try:
                    wl_cli.pump_nonblocking()
                    wins = wl_cli.snapshot()
                except OSError:
                    try:
                        wl_cli.close_conn()
                    except Exception:
                        pass
                    wl_cli = None
                    wins = pth_toplevels.list_windows()
            else:
                wins = pth_toplevels.list_windows()

            if callable(suppressed_check):
                for w in wins:
                    if w.get("id") not in before_ids and suppressed_check(w):
                        suppressed_ids.add(w.get("id"))

            if matched_id is None:
                allow_unmatched = (now - t_start) >= 0.35
                for w in wins:
                    mk = match_launched_desktop_window(
                        w, spec,
                        before_ids=before_ids,
                        before_active_id=before_active_id,
                        before_minimized_ids=before_minimized_ids,
                        suppressed_ids=suppressed_ids,
                        allow_unmatched_new_active=allow_unmatched,
                    )
                    if mk is not None:
                        matched_id = w.get("id")
                        matched_kind = mk
                        matched_win = dict(w)
                        break
            else:
                cur_w = next((w for w in wins if w.get("id") == matched_id), None)
                if cur_w is None:
                    # Az ablak még a várakozás alatt bezárult (összeomlás / rögtöni kilépés)
                    if (now - t_start) < 2.0 and proc is not None and proc.poll() not in (None, 0):
                        return False, "crashed", None
                    matched_id = None
                    matched_win = None
                    sz_stable_since = None
                    blank_wait_start = None
                    last_sz = None
                else:
                    matched_win = dict(cur_w)

            if matched_win is not None:
                # Párbeszédablak: azonnal le kell venni a takarást, ne maradjon mögötte!
                if matched_kind == "dialog":
                    return True, "dialog", matched_win
                aid = matched_win.get("app_id") or ""
                sz = pth_toplevels.query_toplevel_size(app_id=aid, timeout=0.2)
                size_ready = False
                if sz is None:
                    no_proto_count += 1
                    if no_proto_count >= 2:
                        size_ready = True
                elif sz[0] >= 50 and sz[1] >= 50:
                    if last_sz is None or abs(sz[0] - last_sz[0]) > 4 or abs(sz[1] - last_sz[1]) > 4:
                        last_sz = sz
                        sz_stable_since = now
                    elif (now - sz_stable_since) * 1000.0 >= float(settle_ms):
                        size_ready = True
                if size_ready:
                    if blank_wait_start is None:
                        blank_wait_start = now
                    if _is_window_content_drawn(aid, identifier=matched_win.get("identifier")):
                        out_reason = "single_instance" if matched_kind == "single_instance" else "ready"
                        return True, out_reason, matched_win
                    if (now - blank_wait_start) * 1000.0 >= float(blank_wait_ms):
                        return True, "ready", matched_win

            if now >= deadline:
                if matched_win is not None:
                    return True, "ready", matched_win
                return False, "timeout", None
            time.sleep(0.04)
    finally:
        if wl_cli is not None and close_cli:
            try:
                wl_cli.close_conn()
            except Exception:
                pass


class SplashStateMachine:
    """Tiszta, GTK-független állapotgép az egységes (Android + Linux + web) indítóképhez."""

    def __init__(self, animations=True, fade_ms=None, default_timeout_s=DEFAULT_TIMEOUT_S):
        self.state = "idle"       # 'idle' | 'showing' | 'checking' | 'fading'
        self.gen = 0
        self.pkg = ""
        self.title = ""
        self.mode = "launch"      # 'launch' | 'switch' | 'resume' | 'fs_enter' | 'fs_exit'
        self.app_kind = "android" # 'android' | 'linux' | 'webapp' | 'browser' | 'command'
        self.app_key = ""
        self.shown_at = 0.0
        self.timeout_s = float(default_timeout_s)
        self.animations = bool(animations)
        self.overlay_hidden = False
        self._fade_ms = (
            int(fade_ms) if fade_ms is not None
            else int(pth_design.MOTION.get("splash_fade", 180))
        )

    def set_animations(self, on):
        self.animations = bool(on)

    def _effective_fade_ms(self):
        return self._fade_ms if self.animations else 0

    def _min_show_ms(self, mode):
        # Valódi indítás ('launch' és 'switch' egyaránt) kikapcsolt animációnál is min. 500 ms
        if mode in ("launch", "switch"):
            return MIN_SHOW_LAUNCH_MS
        if mode == "resume":
            return MIN_SHOW_RESUME_MS
        if not self.animations:
            return 0
        return MIN_SHOW_TRANSITION_MS

    def begin(self, pkg="", title="", mode="launch", timeout_s=None, now=None,
              app_kind="android", app_key=""):
        """Megjeleníti az indítóképet és új generációszámot ad vissza."""
        t = time.monotonic() if now is None else float(now)
        self.gen += 1
        self.state = "showing"
        self.pkg = str(pkg or "").strip()
        self.title = str(title or "").strip()
        self.mode = str(mode or "launch")
        self.app_kind = str(app_kind or "android").strip().lower()
        self.app_key = str(app_key or (f"android:{self.pkg}" if self.pkg else "")).strip()
        self.shown_at = t
        self.overlay_hidden = False
        if timeout_s is not None:
            self.timeout_s = max(0.5, float(timeout_s))
        elif self.mode in ("fs_enter", "fs_exit"):
            self.timeout_s = TRANSITION_TIMEOUT_S
        elif self.app_kind != "android":
            self.timeout_s = DEFAULT_LINUX_TIMEOUT_S
        else:
            self.timeout_s = DEFAULT_TIMEOUT_S
        return self.gen

    def extend_timeout(self, gen, timeout_s):
        """Időkorlát frissítése az aktív generáción (pl. hideg Android-boot alatt)."""
        if gen != self.gen or self.state != "showing":
            return False
        self.timeout_s = max(0.5, float(timeout_s))
        return True

    def begin_timeout_check(self, gen):
        """Időkorlát előtti háttérellenőrzés megkezdése ('döntés folyamatban')."""
        if gen != self.gen or self.state != "showing":
            return False
        self.state = "checking"
        return True

    def suspend_overlay(self):
        """Elrejti az indítóképet (pl. Appváltó nyílt fölé), de az indítás zavartalanul megy tovább."""
        if self.state not in ("showing", "checking", "fading"):
            return False
        self.overlay_hidden = True
        return True

    def resume_overlay(self):
        """Visszaállítja az indítókép láthatóságát overlay bezárásakor; True, ha még látszania kell."""
        if not self.overlay_hidden:
            return False
        self.overlay_hidden = False
        return self.state in ("showing", "checking", "fading")

    def mark_ready(self, gen=None, now=None):
        """Kész jel feldolgozása: 'noop' | 'reveal_and_fade' | 'reveal_under_overlay'."""
        if self.state not in ("showing", "checking"):
            return {"action": "noop"}
        if gen is not None and gen != self.gen:
            return {"action": "noop"}
        t = time.monotonic() if now is None else float(now)
        elapsed_ms = max(0.0, (t - self.shown_at) * 1000.0)
        if self.overlay_hidden:
            # Az Appváltó nyitva van: az app kész, ne ugorjon semmi az Appváltó elé!
            self.state = "idle"
            self.overlay_hidden = False
            return {
                "action": "reveal_under_overlay",
                "gen": self.gen,
                "pkg": self.pkg,
                "app_kind": self.app_kind,
                "app_key": self.app_key,
                "mode": self.mode,
                "elapsed_ms": int(round(elapsed_ms)),
                "delay_ms": 0,
                "fade_ms": 0,
            }
        delay_ms = max(0, int(round(self._min_show_ms(self.mode) - elapsed_ms)))
        fade_ms = self._effective_fade_ms()
        self.state = "fading"
        return {
            "action": "reveal_and_fade",
            "gen": self.gen,
            "pkg": self.pkg,
            "app_kind": self.app_kind,
            "app_key": self.app_key,
            "mode": self.mode,
            "elapsed_ms": int(round(elapsed_ms)),
            "delay_ms": delay_ms,
            "fade_ms": fade_ms,
        }

    def finish_fade(self, gen):
        """Elhalványulás vége: visszaáll 'idle'-be, ha a generáció még egyezik."""
        if gen != self.gen or self.state != "fading":
            return False
        self.state = "idle"
        self.overlay_hidden = False
        return True

    def on_timeout(self, gen):
        """Időkorlát lejárta: kényszerített eltűnés + magyar toast üzenet."""
        if gen != self.gen or self.state not in ("showing", "checking"):
            return {"action": "noop"}
        pkg, title, mode, app_kind = self.pkg, self.title, self.mode, self.app_kind
        self.state = "idle"
        self.overlay_hidden = False
        if mode in ("fs_enter", "fs_exit"):
            toast = ""
        elif title:
            toast = f"Nem sikerült megnyitni: {title}"
        elif app_kind == "android":
            toast = "Az Android-alkalmazás nem válaszolt időben"
        else:
            toast = "Az alkalmazás nem indult el időben"
        return {
            "action": "timeout",
            "gen": gen,
            "pkg": pkg,
            "app_kind": app_kind,
            "title": title,
            "mode": mode,
            "toast": toast,
        }

    def cancel(self):
        """Azonnali megszakítás (pl. Ház / Lerakás / Bezárás / hiba)."""
        was = self.state != "idle"
        self.gen += 1
        self.state = "idle"
        self.overlay_hidden = False
        return was

    def is_active(self):
        return self.state in ("showing", "checking", "fading")

    def is_loading(self):
        """Igaz, amíg egy valódi appindítás / előhozás még folyamatban van (átmenetnél hamis)."""
        return self.state in ("showing", "checking") and self.mode not in ("fs_enter", "fs_exit")

    def is_blocking_header(self):
        """Igaz, amíg a splash 100%-osan takar és a fejléc még nem jelenhet meg."""
        return self.state in ("showing", "checking") and not self.overlay_hidden

    def is_checking_timeout(self):
        """Igaz, amíg az időkorlát előtti háttérellenőrzés folyamatban van."""
        return self.state == "checking"


class AndroidSplash:
    """Fix módú Android-indítókép és átmeneti takarás (`gtk4-layer-shell` `Layer.OVERLAY`)."""

    bare = False        # az app élő képe takar, nem az indítókép

    def __init__(self, launcher):
        self.app = launcher
        self.sm = SplashStateMachine(
            animations=bool((launcher.settings_dict().get("display") or {}).get("animations", True))
            if hasattr(launcher, "settings_dict") else True,
        )
        self.win = None
        self.bg = None
        self.center_box = None
        self.icon_slot = None
        self.title_lbl = None
        self.sub_lbl = None
        self.spinner = None
        self._layer_mode = False
        self._timeout_tid = 0
        self._timeout_check_tid = 0
        self._delay_tid = 0
        self._fade_tid = 0
        self._spin_tid = 0
        self._margin_bottom_px = -1
        self._loading_meta = None
        self._pending_on_reveal = None
        self.fs_transition = None
        if pth_fs_transition is not None and Gtk is not None and LS is not None:
            try:
                self.fs_transition = pth_fs_transition.FullscreenTransition(launcher)
            except Exception:
                self.fs_transition = None
        self._build()

    def _build(self):
        if Gtk is None or pth_ds is None or pth_design is None:
            return
        if not pth_ds.layer_shell_supported(LS):
            return
        dp = pth_ds.dp
        theme = self.app.current_ds_theme()
        self.win = Gtk.Window(
            application=self.app,
            title="AndroidInditokep",
            decorated=False,
            css_classes=["ds", f"ds-{theme}", "ds-splash-win"],
        )
        self.win.set_can_focus(False)
        self.win.set_hide_on_close(True)

        try:
            LS.init_for_window(self.win)
            LS.set_layer(self.win, LS.Layer.OVERLAY)
            for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(self.win, edge, True)
            LS.set_exclusive_zone(self.win, -1)
            LS.set_keyboard_mode(self.win, LS.KeyboardMode.NONE)
            LS.set_namespace(self.win, "pi5-touch-home-android-splash")
            self._layer_mode = True
        except Exception:
            self._layer_mode = False
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None
            return

        self.bg = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            hexpand=True,
            vexpand=True,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.FILL,
            css_classes=["ds-splash-bg"],
        )
        self.center_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=dp(14),
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            hexpand=True,
            vexpand=True,
            css_classes=["ds-splash-center"],
        )
        self.icon_slot = Gtk.Box(
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        self.title_lbl = pth_ds.label("", ("ds-splash-title",), xalign=0.5, ellipsize=False)
        self.sub_lbl = pth_ds.label("", ("ds-splash-sub",), xalign=0.5, ellipsize=False)
        self.sub_lbl.set_visible(False)
        self.spinner = Gtk.Spinner(
            css_classes=["ds-spinner"],
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            width_request=dp(24),
            height_request=dp(24),
        )
        self.spinner.set_visible(False)

        self.center_box.append(self.icon_slot)
        self.center_box.append(self.title_lbl)
        self.center_box.append(self.sub_lbl)
        self.center_box.append(self.spinner)
        self.bg.append(self.center_box)
        self.win.set_child(self.bg)
        self.win.set_visible(False)
        self._set_bottom_margin(dp(pth_design.SIZE["wb_height"]))

    def _set_bottom_margin(self, px):
        if not self._layer_mode or self.win is None:
            return
        px = max(0, int(px))
        if px == self._margin_bottom_px:
            return
        self._margin_bottom_px = px
        try:
            LS.set_margin(self.win, LS.Edge.BOTTOM, px)
        except Exception:
            pass

    def _clear_timers(self):
        if GLib is None:
            return
        for attr in ("_timeout_tid", "_timeout_check_tid", "_delay_tid", "_fade_tid", "_spin_tid"):
            tid = getattr(self, attr, 0)
            if tid:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
                setattr(self, attr, 0)

    def _arm_timeout(self, gen, timeout_s):
        if GLib is None:
            return
        if self._timeout_tid:
            try:
                GLib.source_remove(self._timeout_tid)
            except Exception:
                pass
            self._timeout_tid = 0
        ms = max(500, int(round(float(timeout_s) * 1000.0)))
        self._timeout_tid = GLib.timeout_add(ms, self._on_timeout, gen)

    def _populate_icon(self, pkg, title, mode, app_kind="android", tile=None, desktop_id="", app_info=None):
        if self.icon_slot is None:
            return
        ch = self.icon_slot.get_first_child()
        while ch is not None:
            nxt = ch.get_next_sibling()
            self.icon_slot.remove(ch)
            ch = nxt
        if mode in ("fs_enter", "fs_exit"):
            self.icon_slot.set_visible(False)
            return
        self.icon_slot.set_visible(True)
        icon_dp = 84
        tmgr = getattr(self.app, "tiles_mgr", None)
        if app_kind == "android":
            if pkg and tmgr is not None:
                try:
                    syn = {"type": "android", "package": pkg, "name": title or pkg}
                    badge = tmgr.build_tile_badge(syn, icon_dp, async_fetch=False)
                    if badge is not None:
                        self.icon_slot.append(badge)
                        return
                except Exception:
                    pass
            icon_path = pth_android.resolve_app_icon_path(pkg) if pkg else None
            if icon_path and os.path.isfile(icon_path):
                try:
                    px = pth_ds.dp(icon_dp)
                    img = Gtk.Image.new_from_file(icon_path)
                    img.set_pixel_size(px)
                    img.set_size_request(px, px)
                    self.icon_slot.append(img)
                    return
                except Exception:
                    pass
            ic_name = "android"
        else:
            if tile is not None and tmgr is not None:
                try:
                    badge = tmgr.build_tile_badge(tile, icon_dp, async_fetch=False)
                    if badge is not None:
                        self.icon_slot.append(badge)
                        return
                except Exception:
                    pass
            did = str(desktop_id or (tile or {}).get("desktop_id") or "").strip()
            if did and tmgr is not None:
                try:
                    syn_tile = {"type": "app", "desktop_id": did, "name": title or did}
                    badge = tmgr.build_tile_badge(syn_tile, icon_dp, async_fetch=False)
                    if badge is not None:
                        self.icon_slot.append(badge)
                        return
                except Exception:
                    pass
            if app_kind == "browser" and tmgr is not None:
                try:
                    badge = tmgr.build_tile_badge({"type": "browser", "name": title or "Chromium"}, icon_dp, async_fetch=False)
                    if badge is not None:
                        self.icon_slot.append(badge)
                        return
                except Exception:
                    pass
            if app_info is not None:
                try:
                    gicon = app_info.get_icon()
                    if gicon is not None:
                        px = pth_ds.dp(icon_dp)
                        img = Gtk.Image.new_from_gicon(gicon)
                        img.set_pixel_size(px)
                        img.set_size_request(px, px)
                        self.icon_slot.append(img)
                        return
                except Exception:
                    pass
            if Gio is not None and did:
                for cand in (did if did.endswith(".desktop") else did + ".desktop", did):
                    try:
                        info = Gio.DesktopAppInfo.new(cand)
                    except Exception:
                        info = None
                    if info is not None and info.get_icon() is not None:
                        px = pth_ds.dp(icon_dp)
                        img = Gtk.Image.new_from_gicon(info.get_icon())
                        img.set_pixel_size(px)
                        img.set_size_request(px, px)
                        self.icon_slot.append(img)
                        return
            ic_name = "app_browser" if app_kind in ("webapp", "browser") else "nav_switcher"
        ic = pth_ds.Icon(ic_name, size_dp=56)
        pal = pth_design.palette(self.app.current_ds_theme())
        ic.set_color(pal["fg"])
        self.icon_slot.append(ic.widget)

    def set_theme(self, ds_theme):
        if self.win is None:
            return
        pth_ds.set_theme_class(self.win, ds_theme)

    def set_animations(self, on):
        self.sm.set_animations(on)
        if self.win is not None:
            pth_ds.set_class(self.win, "no-anim", not bool(on))

    def is_active(self):
        ft = getattr(self, "fs_transition", None)
        return self.sm.is_active() or (ft is not None and ft.is_active())

    def is_loading(self):
        return self.sm.is_loading()

    def is_blocking_header(self):
        ft = getattr(self, "fs_transition", None)
        return self.sm.is_blocking_header() or (ft is not None and ft.is_blocking_header())

    def loading_entry(self):
        """Appváltó-kompatibilis metaadat az éppen betöltődő app kártyájához."""
        if not self.sm.is_loading() or not isinstance(self._loading_meta, dict):
            return None
        ent = dict(self._loading_meta)
        ent["loading"] = True
        ent["active"] = True
        ent["minimized"] = False
        return ent

    def suspend_overlay(self):
        """Elrejti az indítóképet (pl. Appváltó nyílt fölé), de az indítás megy tovább."""
        if not self.sm.suspend_overlay():
            return False
        if self.sm.state == "fading":
            # Félbehagyott elhalványulást ne játszunk újra az Appváltó bezárásakor
            cb = self._pending_on_reveal
            self._pending_on_reveal = None
            cur_gen = self.sm.gen
            for attr in ("_delay_tid", "_fade_tid", "_spin_tid", "_timeout_tid"):
                tid = getattr(self, attr, 0)
                if tid and GLib is not None:
                    try:
                        GLib.source_remove(tid)
                    except Exception:
                        pass
                    setattr(self, attr, 0)
            self.sm.finish_fade(cur_gen)
            if callable(cb):
                try:
                    cb()
                except Exception:
                    pass
        if self.win is not None:
            self.win.set_visible(False)
        pth_event_log.log_event(
            self.sm.app_kind, "splash_suspend", "android_splash",
            pkg=self.sm.pkg, app_key=self.sm.app_key,
        )
        return True

    def resume_overlay(self):
        """Visszahozza az indítóképet overlay bezárásakor, ha az app még mindig töltődik."""
        self.bare = False
        should_show = self.sm.resume_overlay()
        if not should_show:
            return False
        if self.sm.state not in ("showing", "checking"):
            return False
        if self._layer_mode and self.win is not None:
            self.bg.remove_css_class("is-fading")
            self.bg.add_css_class("is-open")
            self.win.set_visible(True)
            if (time.monotonic() - self.sm.shown_at) * 1000.0 >= SPINNER_DELAY_MS and self.spinner is not None:
                self.spinner.set_visible(True)
                self.spinner.start()
        pth_event_log.log_event(
            self.sm.app_kind, "splash_resume", "android_splash",
            pkg=self.sm.pkg, app_key=self.sm.app_key,
        )
        return True

    def show_app(self, pkg="", title="", mode="launch", timeout_s=None, full_cover=False,
                 app_kind="android", app_key="", tile=None, desktop_id="", app_info=None,
                 app_id="", spec=None, bare=False):
        """Megjeleníti az egységes indítóképet bármely (Android / Linux / böngésző / webapp) appnál.
        `bare`: az app élő képe takar (`live_home.py`), az indítókép csak akkor jön elő, ha az app késik."""
        ft = getattr(self, "fs_transition", None)
        if ft is not None and ft.is_active():
            # Új app veszi át az ablakot: a függő kilépés azonnal lefut, a belépés elmarad
            ft.cancel(drop_enter=True)
        self._clear_timers()
        self._pending_on_reveal = None
        self.bare = bool(bare)
        eff_kind = str(app_kind or ("android" if pkg else "linux")).strip().lower()
        eff_timeout = timeout_s
        if eff_timeout is None:
            if mode in ("fs_enter", "fs_exit"):
                eff_timeout = TRANSITION_TIMEOUT_S
            elif eff_kind == "android":
                eff_timeout = DEFAULT_TIMEOUT_S
            else:
                eff_timeout = DEFAULT_LINUX_TIMEOUT_S
        gen = self.sm.begin(
            pkg=pkg, title=title, mode=mode, timeout_s=eff_timeout,
            app_kind=eff_kind, app_key=app_key,
        )
        neutral = mode in ("fs_enter", "fs_exit")
        disp_title = str(title or "").strip() or (
            pth_android.display_name_for(pkg, pkg) if (pkg and eff_kind == "android")
            else (desktop_id.removesuffix(".desktop") if desktop_id else "Alkalmazás")
        )
        if not neutral:
            eff_aid = str(app_id or (f"waydroid.{pkg}" if pkg and eff_kind == "android" else desktop_id.removesuffix(".desktop"))).strip()
            self._loading_meta = {
                "id": None,
                "app_id": eff_aid,
                "android_pkg": pkg if eff_kind == "android" else "",
                "app_key": self.sm.app_key,
                "app_kind": eff_kind,
                "desktop_id": desktop_id,
                "title": disp_title,
                "subtitle": "Betöltés…",
                "tile": tile,
                "spec": spec,
                "loading": True,
                "active": True,
                "minimized": False,
                "synthetic_loading": True,
                "started_at": time.monotonic(),
            }
        else:
            self._loading_meta = None
        pth_event_log.log_event(
            "android" if eff_kind == "android" else "app",
            "splash_show", "android_splash",
            pkg=pkg or "", app_kind=eff_kind, app_key=self.sm.app_key, mode=mode,
        )
        if not self._layer_mode or self.win is None:
            return gen

        self.set_theme(self.app.current_ds_theme())
        self.set_animations(bool((self.app.settings_dict().get("display") or {}).get("animations", True)))
        cover_bottom = bool(full_cover) or neutral
        self._set_bottom_margin(0 if cover_bottom else pth_ds.dp(pth_design.SIZE["wb_height"]))

        self._populate_icon(pkg, disp_title, mode, app_kind=eff_kind, tile=tile, desktop_id=desktop_id, app_info=app_info)
        if neutral:
            self.title_lbl.set_visible(False)
            self.sub_lbl.set_visible(False)
        else:
            self.title_lbl.set_label(disp_title)
            self.title_lbl.set_visible(True)
            self.sub_lbl.set_label("")
            self.sub_lbl.set_visible(False)

        self.spinner.stop()
        self.spinner.set_visible(False)
        self.bg.remove_css_class("is-fading")
        self.bg.remove_css_class("is-open")
        if not self.bare:
            self.win.set_visible(True)
            self.bg.add_css_class("is-open")

        self._arm_timeout(gen, self.sm.timeout_s)
        if not neutral and GLib is not None:
            self._spin_tid = GLib.timeout_add(SPINNER_DELAY_MS, self._show_spinner, gen)
        return gen

    def unbare(self, gen):
        """Az app késik: az élő kép helyett mostantól az indítókép takar."""
        if gen != self.sm.gen or not self.bare or self.sm.state != "showing":
            return
        self.bare = False
        if self._layer_mode and self.win is not None and not self.sm.overlay_hidden:
            self.win.set_visible(True)
            self.bg.add_css_class("is-open")

    def is_bare_loading(self):
        return self.bare and self.sm.is_loading()

    def show_transition(self, mode="fs_enter", pkg="", title="", timeout_s=TRANSITION_TIMEOUT_S,
                        on_commit=None, app_key="", window_op=None, reflow=None):
        """Sima, valódi ikonos 250 ms-os sáv-csúsztatás teljes képernyő be/ki lépéshez.

        `reflow`: az Android sávjainak elrejtése vagy visszaadása; az app átrendeződését az átmenet takarja."""
        ft = getattr(self, "fs_transition", None)
        if self.sm.is_loading() and pth_fs_transition is not None:
            # Egy app indítóképe takar: alatta mozgás nélkül vált az ablak, a takarás marad
            # (a fejlécet a feltárás a kész állapothoz igazítja)
            for op in (window_op, reflow):
                if callable(op):
                    pth_fs_transition.run_window_op(op)
            return self.sm.gen
        if ft is not None and getattr(ft, "_layer_mode", False):
            if ft.is_running(mode, app_key):
                return self.sm.gen
            # Ha korábbi hagyományos splash futna, tüntessük el
            if self.sm.is_active() and not ft.is_active():
                self.cancel()
            gen = self.sm.begin(
                pkg=pkg, title=title, mode=mode, timeout_s=timeout_s,
                app_kind="android", app_key=app_key,
            )
            self._loading_meta = None
            pth_event_log.log_event(
                "android", "splash_show", "android_splash",
                pkg=pkg or "", app_kind="android", app_key=self.sm.app_key, mode=mode,
            )
            ft.begin(mode=mode, timeout_s=timeout_s, on_commit=on_commit, app_key=app_key,
                     window_op=window_op, on_idle=lambda: self._on_transition_idle(gen), reflow=reflow)
            return gen
        if callable(reflow) and pth_fs_transition is not None:
            pth_fs_transition.run_window_op(reflow)
        if callable(window_op):
            window_op()
        if callable(on_commit):
            on_commit()
        return self.show_app(pkg=pkg, title=title, mode=mode, timeout_s=timeout_s)

    def _on_transition_idle(self, gen):
        """A sávok átmenete véget ért: az állapotgép sem maradhat „showing”-ban, különben
        a fejléc frissítése (és vele a címe) a következő indításig beragadna."""
        if gen != self.sm.gen or self.sm.mode not in ("fs_enter", "fs_exit"):
            return
        self.sm.state = "idle"
        hdr = getattr(self.app, "android_header", None)
        if hdr is not None and GLib is not None:
            GLib.timeout_add(150, lambda: (hdr.refresh(), False)[1])

    def _show_spinner(self, gen):
        self._spin_tid = 0
        if gen != self.sm.gen or self.sm.state != "showing":
            return False
        if self.spinner is not None:
            self.spinner.set_visible(True)
            self.spinner.start()
        return False

    def set_subtitle(self, gen, text):
        if gen != self.sm.gen or self.sm.state != "showing" or self.sub_lbl is None:
            return
        txt = str(text or "").strip()
        self.sub_lbl.set_label(txt)
        self.sub_lbl.set_visible(bool(txt))

    def extend_timeout(self, gen, timeout_s):
        if self.sm.extend_timeout(gen, timeout_s):
            self._arm_timeout(gen, timeout_s)

    def _notify_switcher_loading_finished(self, app_key):
        sw = getattr(self.app, "app_switcher", None)
        if sw is not None and hasattr(sw, "on_loading_finished"):
            try:
                sw.on_loading_finished(app_key)
            except Exception:
                pass

    def reveal(self, gen=None, on_reveal=None, reason="ready"):
        """Az ablak kész: előbb megjeleníti a fejlécet a splash alatt, majd elhalványítja a splasht.
        Ha az Appváltó közben nyitva van, az Appváltó marad elöl és csak frissül a kártya."""
        ft = getattr(self, "fs_transition", None)
        if (
            ft is not None
            and ft.is_active()
            and self.sm.mode in ("fs_enter", "fs_exit")
        ):
            if gen is not None and gen != self.sm.gen:
                return False
            act = self.sm.mark_ready(gen=gen)
            if act["action"] == "noop":
                return False
            self.sm.finish_fade(act["gen"])
            self._loading_meta = None
            pth_event_log.log_event(
                "android", "splash_ready", "android_splash",
                pkg=act["pkg"], app_key=act.get("app_key", ""), mode=act["mode"],
                ms=act["elapsed_ms"], reason=reason,
            )
            ft.mark_ready(on_reveal=on_reveal)
            return True
        act = self.sm.mark_ready(gen=gen)
        if act["action"] == "reveal_under_overlay":
            self._clear_timers()
            self._pending_on_reveal = None
            self._loading_meta = None
            if self.spinner is not None:
                self.spinner.stop()
                self.spinner.set_visible(False)
            if self.bg is not None:
                self.bg.remove_css_class("is-open")
                self.bg.remove_css_class("is-fading")
            if self.win is not None:
                self.win.set_visible(False)
            pth_event_log.log_event(
                "android" if act.get("app_kind") == "android" else "app",
                "splash_ready_under_overlay", "android_splash",
                pkg=act["pkg"], app_key=act.get("app_key", ""), mode=act["mode"],
                ms=act["elapsed_ms"], reason=reason,
            )
            if callable(on_reveal):
                try:
                    on_reveal()
                except Exception:
                    pass
            self._notify_switcher_loading_finished(act.get("app_key", ""))
            return True
        if act["action"] != "reveal_and_fade":
            return False
        cur_gen = act["gen"]
        self._pending_on_reveal = on_reveal
        self._loading_meta = None
        pth_event_log.log_event(
            "android" if act.get("app_kind") == "android" else "app",
            "splash_ready", "android_splash",
            pkg=act["pkg"], app_key=act.get("app_key", ""), mode=act["mode"],
            ms=act["elapsed_ms"], reason=reason,
        )
        if self._timeout_tid and GLib is not None:
            GLib.source_remove(self._timeout_tid)
            self._timeout_tid = 0
        if self._spin_tid and GLib is not None:
            GLib.source_remove(self._spin_tid)
            self._spin_tid = 0

        def _start_reveal():
            self._delay_tid = 0
            if cur_gen != self.sm.gen:
                return False
            cb = self._pending_on_reveal
            self._pending_on_reveal = None
            if callable(cb):
                try:
                    cb()
                except Exception:
                    pass
            if not self._layer_mode or self.win is None or self.bare:
                self.bare = False
                self.sm.finish_fade(cur_gen)
                return False
            if self.spinner is not None:
                self.spinner.stop()
                self.spinner.set_visible(False)

            fade_ms = act["fade_ms"]
            if fade_ms <= 0:
                # 1 kompozitor-képkocka a Layer.TOP fejléc kirajzolásához, majd azonnali eltűnés
                self._fade_tid = GLib.timeout_add(REVEAL_COMMIT_MS, self._finish_hide, cur_gen)
                return False

            def _begin_fade():
                if cur_gen != self.sm.gen:
                    return False
                self.bg.remove_css_class("is-open")
                self.bg.add_css_class("is-fading")
                self._fade_tid = GLib.timeout_add(fade_ms + 20, self._finish_hide, cur_gen)
                return False

            self._fade_tid = GLib.timeout_add(REVEAL_COMMIT_MS, _begin_fade)
            return False

        if act["delay_ms"] > 0 and GLib is not None:
            self._delay_tid = GLib.timeout_add(act["delay_ms"], _start_reveal)
        else:
            _start_reveal()
        return True

    def _finish_hide(self, gen):
        self._fade_tid = 0
        self.sm.finish_fade(gen)
        if gen != self.sm.gen:
            return False
        self._pending_on_reveal = None
        if self.bg is not None:
            self.bg.remove_css_class("is-open")
            self.bg.remove_css_class("is-fading")
        if self.win is not None:
            self.win.set_visible(False)
        return False

    def _clear_timeout_check_timer(self):
        tid = getattr(self, "_timeout_check_tid", 0)
        if tid:
            if GLib is not None:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
            self._timeout_check_tid = 0

    def _finalize_timeout(self, gen):
        act = self.sm.on_timeout(gen)
        if act["action"] != "timeout":
            return False
        self._clear_timers()
        self._pending_on_reveal = None
        self._loading_meta = None
        if self.spinner is not None:
            self.spinner.stop()
            self.spinner.set_visible(False)
        if self.bg is not None:
            self.bg.remove_css_class("is-open")
            self.bg.remove_css_class("is-fading")
        if self.win is not None:
            self.win.set_visible(False)
        is_andr = act.get("app_kind", "android") == "android"
        pth_event_log.log_event(
            "android" if is_andr else "app", "splash_timeout", "android_splash",
            pkg=act["pkg"], app_kind=act.get("app_kind", "android"), mode=act["mode"], ok=False,
        )
        if act["toast"] and hasattr(self.app, "show_toast"):
            self.app.show_toast(act["toast"], "android" if is_andr else "nav_switcher")
        if hasattr(self.app, "android_header") and self.app.android_header is not None:
            self.app.android_header.refresh()
        self._notify_switcher_loading_finished("")
        return True

    def _on_timeout_check_expired(self, gen):
        """Védőidőzítő: ha a háttérellenőrzés nem fejeződik be 2 mp alatt, lefut az időkorlát."""
        self._timeout_check_tid = 0
        if gen != self.sm.gen or self.sm.state != "checking":
            return False
        pkg = self.sm.pkg
        self._finalize_timeout(gen)
        abort_cb = getattr(self.app, "_on_android_splash_timeout_abort", None)
        if callable(abort_cb) and pkg:
            try:
                abort_cb(pkg, gen)
            except Exception:
                pass
        return False

    def resolve_timeout_check(self, gen, ready, on_reveal=None):
        """Az időkorlát előtti háttérellenőrzés eredményének alkalmazása a fő szálon."""
        if gen != self.sm.gen or self.sm.state != "checking":
            return False
        self._clear_timeout_check_timer()
        if ready:
            return bool(self.reveal(gen, on_reveal=on_reveal, reason="late_ready"))
        self._finalize_timeout(gen)
        return False

    def _on_timeout(self, gen):
        self._timeout_tid = 0
        if gen != self.sm.gen or self.sm.state != "showing":
            return False
        # Végső védőkorlát lejárta előtt ellenőrizzük (Android), nem jelent-e meg mégis az app
        if self.sm.app_kind == "android" and self.sm.mode not in ("fs_enter", "fs_exit") and self.sm.pkg:
            cb = getattr(self.app, "_on_android_splash_before_timeout", None)
            if callable(cb):
                res = None
                try:
                    res = cb(self.sm.pkg, gen)
                except Exception:
                    res = False
                if res == "pending":
                    if self.sm.begin_timeout_check(gen):
                        if GLib is not None:
                            self._clear_timeout_check_timer()
                            self._timeout_check_tid = GLib.timeout_add(
                                int(round(TIMEOUT_CHECK_WAIT_S * 1000.0)),
                                self._on_timeout_check_expired,
                                gen,
                            )
                        return False
                elif res is True:
                    return False
        app_kind = self.sm.app_kind
        self._finalize_timeout(gen)
        if app_kind != "android":
            abort_desk = getattr(self.app, "_on_desktop_splash_timeout_abort", None)
            if callable(abort_desk):
                try:
                    abort_desk(gen)
                except Exception:
                    pass
        return False

    def abort(self, gen=None, toast_msg=None, icon_name=None):
        """Hiba esetén azonnali eltüntetés és opcionális toast."""
        if gen is not None and gen != self.sm.gen:
            return False
        ic = icon_name or ("android" if self.sm.app_kind == "android" else "nav_switcher")
        self.cancel()
        if toast_msg and hasattr(self.app, "show_toast"):
            self.app.show_toast(toast_msg, ic)
        return True

    def cancel(self, drop_enter=False):
        """Azonnali megszakítás és elrejtés (soha nem maradhat fent)."""
        was = self.sm.cancel()
        ft = getattr(self, "fs_transition", None)
        if ft is not None:
            was = ft.cancel(drop_enter=drop_enter) or was
        self._clear_timers()
        if self.bare:
            self.bare = False
            live = getattr(self.app, "live_home", None)
            if live is not None and live.opening():
                live.abort()
        self._pending_on_reveal = None
        self._loading_meta = None
        if self.spinner is not None:
            self.spinner.stop()
            self.spinner.set_visible(False)
        if self.bg is not None:
            self.bg.remove_css_class("is-open")
            self.bg.remove_css_class("is-fading")
        if self.win is not None:
            self.win.set_visible(False)
        if was:
            pth_event_log.log_event("android", "splash_cancel", "android_splash")
            self._notify_switcher_loading_finished("")
        return was

    def close(self):
        self.cancel()
        ft = getattr(self, "fs_transition", None)
        if ft is not None and getattr(ft, "win", None) is not None:
            try:
                ft.win.destroy()
            except Exception:
                pass
            ft.win = None
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None
