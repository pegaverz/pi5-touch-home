#!/usr/bin/env python3
"""Pi5 Touch Home – központi navigációs vezérlő (tablet-szerű navigáció).

A tiszta állapotgép (`NavigationState`) GTK és Wayland nélkül is importálható és
egységtesztelhető. A futó launcherben a `NavigationController` köti össze a GTK4
felülettel, a Wayland toplevel műveletekkel és az Android/Waydroid kezelővel.

Szabályok (docs/DESIGN.md):
  - App alatt mindig a Kezdőlap legyen (a gazda döntése): ha egy app (Android,
    Linux, böngésző) megnyílt és takar, a launcher alatta a Kezdőlapra vált
    (bárhonnan indították: Beállítások, Appváltó). Ha az indítás nem
    sikerül, marad a kiinduló oldal a hibaüzenettel.
  - Ház gomb: mindig Kezdőlap (minden app lerakva, overlay bezárva, OSK le).
  - Lerakás (_), Bezárás (X), gyökér-Vissza és külső kilépés/összeomlás:
    mindig a Kezdőlap jön elő; több nyitott appnál más háttérapp nem ugorhat elő.
    Kivétel: ha a nem teljes méretű (kis, félre vagy negyedbe tett) ablak mellett más
    is látszik, csak az az egy megy el, a többi a helyén marad (`_others_seen`).
  - App nélkül a launcheren belüli Vissza: overlay -> Beállítások aloldal ->
    szülő oldal -> Kezdőlap.
  - Appváltó: `Layer.OVERLAY` rétegben nyílik a futó app fölé, anélkül hogy
    lerakná vagy átméretezné az ablakot.
"""
import copy
import json
import os
import subprocess
import tempfile
import threading
import time

import android as pth_android
import android_bars as pth_bars
import app_exit as pth_app_exit
import close_question as pth_close
import event_log as pth_event_log
import fs_transition as pth_fs_tr
import fullscreen_watch as pth_fs
import toplevels as pth_toplevels
import window_thumbs as pth_thumbs

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib  # noqa: E402
    import ds as pth_ds  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    GLib = None
    pth_ds = None


ORIGIN_PAGES = ("home", "settings")
TRANSIENT_PAGES = ("clean", "ask", "first_run")
CLOSE_COVER_WAIT_S = 0.6  # ennyit várunk takarás alatt a bezárt ablak eltűnésére
HOME_REPEAT_S = 0.6       # ennyin belül a második Kezdőlap-kérés ugyanaz a mozdulat


def home_place():
    return {"kind": "launcher", "page": "home", "path": ""}


def launcher_place(page, path=""):
    p = str(page or "home")
    if p not in ORIGIN_PAGES:
        return home_place()
    return {
        "kind": "launcher",
        "page": p,
        "path": str(path or "") if p == "settings" else "",
    }


def app_place(app_key, app_id="", package=""):
    return {
        "kind": "app",
        "app_key": str(app_key or ""),
        "app_id": str(app_id or ""),
        "package": str(package or ""),
    }


def make_app_key(kind, identifier):
    ident = str(identifier or "").strip()
    if not ident:
        return ""
    if kind == "android":
        return f"android:{ident}"
    low = ident.lower()
    if low.endswith(".desktop"):
        low = low[:-len(".desktop")]
    return f"win:{low}"


def app_key_for_window(win, android_active_pkg=""):
    """Meghatározza egy Wayland toplevel ablak egységes navigációs app_key kulcsát."""
    if not isinstance(win, dict):
        return "", "", ""
    aid = str(win.get("app_id") or "").strip()
    if pth_toplevels.is_android_app_id(aid):
        pkg = str(android_active_pkg or "").strip()
        if not pkg and aid.lower().startswith("waydroid."):
            pkg = aid.split(".", 1)[1].strip()
        if pkg:
            return make_app_key("android", pkg), aid, pkg
        return make_app_key("android", "waydroid"), aid, ""
    if aid:
        return make_app_key("win", aid), aid, ""
    return "", "", ""


def place_label(place):
    if not isinstance(place, dict):
        return "home"
    if place.get("kind") == "app":
        return f"app:{place.get('app_key') or '?'}"
    p = place.get("page") or "home"
    if p == "settings" and place.get("path"):
        return f"settings:{place['path']}"
    return str(p)


def controller_state_path():
    rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid() if hasattr(os, 'getuid') else 1000}"
    return os.path.join(rdir, "pi5-touch-home", "nav-controller.json")


class NavigationState:
    """Tiszta, GTK- és Wayland-független navigációs állapotgép."""

    def __init__(self, logger=None):
        self.launcher_page = "home"
        self.settings_path = ""
        self.nav_stack = []
        self.active_app = None
        self.switcher_open = False
        self.pre_switcher_place = None
        self.overlay = None
        self._logger = logger

    def _log(self, ev, **data):
        if callable(self._logger):
            self._logger("nav", ev, data)
        else:
            pth_event_log.log_event("nav", ev, "navigation", **data)

    def snapshot_launcher_place(self):
        if self.launcher_page in ORIGIN_PAGES:
            return launcher_place(
                self.launcher_page,
                path=self.settings_path if self.launcher_page == "settings" else "",
            )
        return home_place()

    def current_place(self):
        if self.active_app is not None:
            return copy.deepcopy(self.active_app)
        return self.snapshot_launcher_place()

    def set_settings_path(self, path):
        self.settings_path = str(path or "").strip("/")

    def open_overlay(self, name, active_app_override=None):
        nm = str(name or "").strip()
        if nm == "app_switcher":
            if active_app_override is not None:
                self.pre_switcher_place = copy.deepcopy(active_app_override)
            else:
                self.pre_switcher_place = self.current_place()
            self.switcher_open = True
            self._log(
                "overlay_open",
                overlay="app_switcher",
                pre=place_label(self.pre_switcher_place),
            )
        else:
            self.overlay = nm
            self._log("overlay_open", overlay=nm, page=self.launcher_page)

    def close_overlay(self, name=None):
        if name == "app_switcher" or (name is None and self.switcher_open):
            self.switcher_open = False
            self._log("overlay_close", overlay="app_switcher")
        elif name is None or self.overlay == name:
            prev = self.overlay
            self.overlay = None
            if prev:
                self._log("overlay_close", overlay=prev)

    def go_home(self, reason="home_btn"):
        if self.launcher_page == "first_run":
            self._log("home_blocked", reason=reason, page="first_run")
            return {
                "dest": {"kind": "launcher", "page": "first_run", "path": ""},
                "minimize_all": False,
                "hide_osk": False,
                "blocked": True,
            }
        prev = self.current_place()
        self.nav_stack.clear()
        self.active_app = None
        self.switcher_open = False
        self.pre_switcher_place = None
        self.overlay = None
        self.launcher_page = "home"
        dest = home_place()
        self._log(
            "home",
            **{
                "from": place_label(prev),
                "to": "home",
                "reason": reason,
            },
        )
        return {
            "dest": dest,
            "minimize_all": True,
            "hide_osk": True,
        }

    def open_page(self, page, path="", push=True, reason="ui"):
        prev = self.current_place()
        cur_p = self.launcher_page
        self.switcher_open = False
        self.pre_switcher_place = None
        self.overlay = None
        self.active_app = None

        if page == "home":
            self.nav_stack.clear()
        elif push and cur_p and cur_p != page and cur_p not in TRANSIENT_PAGES:
            snap = self.snapshot_launcher_place()
            if not self.nav_stack or self.nav_stack[-1].get("page") != cur_p:
                self.nav_stack.append(snap)

        self.launcher_page = str(page or "home")
        if self.launcher_page == "settings" and path is not None:
            if path:
                self.settings_path = str(path).strip("/")

        dest = self.snapshot_launcher_place() if self.launcher_page in ORIGIN_PAGES else {
            "kind": "launcher", "page": self.launcher_page, "path": ""
        }
        self._log(
            "transition",
            **{
                "from": place_label(prev),
                "to": place_label(dest),
                "reason": reason,
            },
        )
        return {"dest": dest}

    def commit_home_underneath(self, reason="app_covered"):
        """Némán Kezdőlapra állítja a launcher állapotát a futó app / Appváltó alatt."""
        if self.launcher_page == "first_run":
            return False
        prev_page = self.launcher_page
        self.nav_stack.clear()
        self.launcher_page = "home"
        if prev_page != "home":
            self._log(
                "transition",
                **{
                    "from": prev_page,
                    "to": "home",
                    "reason": reason,
                    "underneath": True,
                },
            )
            return True
        return False

    def launch_app(self, app_key, app_id="", package="", source="ui"):
        """Rögzíti egy app elindítását vagy előtérbe hozását.

        A `launcher_page` csak akkor vált Kezdőlapra (`commit_home_underneath`), amikor
        az app ténylegesen megjelent és takar – így sikertelen indításkor a felhasználó
        a kiinduló oldalon marad a hibaüzenettel.
        """
        app_key = str(app_key or "").strip()
        if not app_key:
            return {"dest": home_place(), "app": None}
        prev = self.current_place()

        if source == "switcher":
            self.switcher_open = False
            self.pre_switcher_place = None

        self.active_app = app_place(app_key, app_id=app_id, package=package)
        self.overlay = None
        self._log(
            "launch",
            **{
                "from": place_label(prev),
                "to": place_label(self.active_app),
                "source": source,
                "app_key": app_key,
                "pkg": package or "",
            },
        )
        return {"dest": home_place(), "app": copy.deepcopy(self.active_app)}

    def minimize_app(self, app_key=None, live_app_keys=(), reason="minimize"):
        """Aktuális app lerakása: mindig a Kezdőlap jön elő, más háttérapp nem ugrik elő."""
        _ = live_app_keys
        prev = self.current_place()
        dest = home_place()
        self.active_app = None
        self.switcher_open = False
        self.pre_switcher_place = None
        self.overlay = None
        self.nav_stack.clear()
        self.launcher_page = "home"
        self._log(
            "transition",
            **{
                "from": place_label(prev),
                "to": "home",
                "reason": reason,
            },
        )
        return {
            "dest": dest,
            "minimize_all": True,
            "minimize_only": None,
            "activate_app": None,
        }

    def close_app(self, app_key=None, live_app_keys=(), reason="close"):
        """Aktuális app bezárása: csak ezt zárja be, a többi lerakva marad, Kezdőlap jön elő."""
        _ = live_app_keys
        key = str(app_key or (self.active_app or {}).get("app_key") or "").strip()
        prev = self.current_place()
        dest = home_place()
        self.active_app = None
        self.switcher_open = False
        self.pre_switcher_place = None
        self.overlay = None
        self.nav_stack.clear()
        self.launcher_page = "home"
        self._log(
            "transition",
            **{
                "from": place_label(prev),
                "to": "home",
                "reason": reason,
                "closed": key,
            },
        )
        return {
            "dest": dest,
            "close_target": key,
            "minimize_all": True,
            "activate_app": None,
        }

    def app_back_root(self, app_key=None, live_app_keys=()):
        """Ha az app a gyökerén Vissza-t kapott és háttérbe lépett -> Kezdőlap."""
        return self.minimize_app(app_key=app_key, live_app_keys=live_app_keys, reason="app_back_root")

    def launcher_back(self, settings_can_pop=False, first_run_step=0, reason="back"):
        """Vissza gomb a launcheren: overlay -> Beállítások aloldal -> előző oldal -> Kezdőlap."""
        prev = self.current_place()
        if self.launcher_page == "clean":
            self._log("back", **{"from": "clean", "to": "stop_clean", "reason": reason})
            return {"action": "stop_clean"}
        if self.launcher_page == "first_run":
            if first_run_step > 0:
                self._log("back", **{"from": "first_run", "to": "first_run_prev", "reason": reason})
                return {"action": "first_run_prev"}
            return {"action": "noop"}
        if self.switcher_open:
            self.switcher_open = False
            self._log("back", **{"from": "app_switcher", "to": place_label(self.pre_switcher_place), "reason": reason})
            return {"action": "close_overlay", "overlay": "app_switcher"}
        if self.overlay:
            ov = self.overlay
            self.overlay = None
            self._log("back", **{"from": ov, "to": place_label(prev), "reason": reason})
            return {"action": "close_overlay", "overlay": ov}
        if self.launcher_page == "settings" and settings_can_pop:
            self._log("back", **{"from": place_label(prev), "to": "settings_parent", "reason": reason})
            return {"action": "settings_back"}
        if self.launcher_page != "home":
            target = home_place()
            while self.nav_stack:
                cand = self.nav_stack.pop()
                if isinstance(cand, dict) and cand.get("page") != self.launcher_page:
                    target = cand
                    break
            self.active_app = None
            self.launcher_page = target.get("page", "home")
            if self.launcher_page == "settings":
                self.settings_path = target.get("path", "")
            self._log(
                "transition",
                **{
                    "from": place_label(prev),
                    "to": place_label(target),
                    "reason": reason,
                },
            )
            return {
                "action": "show_page",
                "dest": target,
            }
        self._log("back", **{"from": "home", "to": "home", "reason": reason})
        return {"action": "noop_home"}

    def to_dict(self):
        return {
            "launcher_page": self.launcher_page,
            "settings_path": self.settings_path,
            "active_app": self.active_app,
            "switcher_open": self.switcher_open,
            "pre_switcher_place": self.pre_switcher_place,
            "nav_stack": self.nav_stack,
        }


# ------------------------------------------------------------------ Launcher adapter
class NavigationController:
    """A futó GTK4 Launcher központi navigációs vezérlője."""

    def __init__(self, launcher):
        self.app = launcher
        self.state = NavigationState()
        self._pending_launch = None
        self._seen_active_window = False
        self._suppress_win_until = 0.0
        self._home_at = -10.0
        self._closing = []        # bezárni kért, de még nyitott ablakok (kérdeznek vagy lassan zárulnak)
        self.question_open = False
        self._last_persisted_payload = None
        self._suppressed_launches = []

    def persist_state(self):
        """Kiírja a navigációs állapot pillanatképét ($XDG_RUNTIME_DIR/pi5-touch-home/nav-controller.json)."""
        if os.environ.get("PTH_TEST") and not os.environ.get("XDG_RUNTIME_DIR"):
            return
        payload = json.dumps(self.state.to_dict(), ensure_ascii=False) + "\n"
        if payload == self._last_persisted_payload:
            return
        p = controller_state_path()
        parent = os.path.dirname(p) or "."
        try:
            os.makedirs(parent, mode=0o700, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".nav-ctl.", suffix=".tmp", dir=parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(payload)
                os.chmod(tmp, 0o600)
                os.replace(tmp, p)
                self._last_persisted_payload = payload
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        except OSError:
            pass

    def _current_windows(self):
        mon = getattr(self.app, "_toplevel_monitor_wins", None)
        if isinstance(mon, list):
            return list(mon)
        return pth_toplevels.list_windows()

    def _live_app_keys(self, wins=None):
        wins = self._current_windows() if wins is None else wins
        keys = set()
        rt = pth_android.get_runtime_state() or {}
        apkg = str(rt.get("package") or "").strip()
        open_pkgs = pth_android.get_open_packages()
        open_set = set(open_pkgs)
        for w in wins or ():
            if pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title")):
                continue
            aid = str(w.get("app_id") or "").strip()
            if pth_toplevels.is_android_app_id(aid):
                wp = aid.split(".", 1)[1].strip() if aid.lower().startswith("waydroid.") else ""
                if not wp or wp not in open_set:
                    continue
            k, _aid, _pkg = app_key_for_window(w, android_active_pkg=apkg)
            if k:
                keys.add(k)
        if any(pth_toplevels.is_android_app_id(w.get("app_id")) for w in (wins or ())):
            for p in open_pkgs:
                keys.add(make_app_key("android", p))
        return keys

    def _detect_foreground_app(self, wins=None):
        """Megkeresi a jelenleg elöl lévő (nem minimalizált) appot, ha van."""
        wins = self._current_windows() if wins is None else wins
        visible = [
            w for w in (wins or ())
            if not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))
            and not w.get("minimized")
        ]
        if not visible:
            return None
        w = next((x for x in visible if x.get("active")), visible[0])
        apkg = str((pth_android.get_runtime_state() or {}).get("package") or "").strip()
        k, aid, pkg = app_key_for_window(w, android_active_pkg=apkg)
        if not k:
            return None
        return app_place(k, app_id=aid, package=pkg)

    def _focus_launcher_window(self):
        if getattr(self.app, "win", None) is not None:
            try:
                self.app.win.present()
                self.app.win.set_focus(None)
            except Exception:  # noqa: S110  # ablaktálcára emelés legjobb erőfeszítéssel
                pass
        if not os.environ.get("PTH_TEST") and os.environ.get("WAYLAND_DISPLAY"):
            def _focus_bg():
                try:
                    import subprocess
                    subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                        ["wlrctl", "toplevel", "focus", pth_toplevels.LAUNCHER_APP_ID],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        timeout=2.0,
                    )
                except (OSError, subprocess.SubprocessError):
                    pass
            try:
                threading.Thread(target=_focus_bg, daemon=True).start()
            except Exception:  # noqa: S110  # háttérszál indítása legjobb erőfeszítéssel
                pass

    def _apply_launcher_dest(self, dest):
        page = dest.get("page", "home")
        if page == "settings":
            path = dest.get("path") or ""
            self.app._show_raw("settings", push=False)
            if path and getattr(self.app, "settings_frame", None) is not None:
                self.app.settings_frame.open(path, animate=False)
        else:
            self.app._show_raw(page, push=False)
        self._focus_launcher_window()
        self.persist_state()

    def _prune_suppressed(self):
        now = time.monotonic()
        self._suppressed_launches = [
            it for it in self._suppressed_launches if it.get("until", 0.0) > now
        ]

    def suppress_launch(self, app_key="", app_id="", package="", spec=None, mode="minimize", ttl_s=25.0):
        """Rögzít egy megszakított/háttérbe küldött indítást, hogy megjelenéskor ne ugorjon elő."""
        self._prune_suppressed()
        ak = str(app_key or "").strip()
        aid = str(app_id or "").strip()
        pkg = str(package or "").strip()
        if not (ak or aid or pkg or spec):
            return
        self.clear_suppressed(app_key=ak, app_id=aid, package=pkg)
        self._suppressed_launches.append({
            "app_key": ak,
            "app_id": aid,
            "pkg": pkg,
            "spec": spec,
            "mode": "close" if mode == "close" else "minimize",
            "until": time.monotonic() + max(1.0, float(ttl_s)),
        })

    def clear_suppressed(self, app_key="", app_id="", package="", clear_android=False):
        ak = str(app_key or "").strip().lower()
        aid = str(app_id or "").strip().lower()
        pkg = str(package or "").strip().lower()
        if not (ak or aid or pkg or clear_android):
            return
        kept = []
        for it in self._suppressed_launches:
            same = (
                (ak and str(it.get("app_key") or "").lower() == ak)
                or (pkg and str(it.get("pkg") or "").lower() == pkg)
                or (aid and str(it.get("app_id") or "").lower() == aid)
                or (clear_android and (
                    bool(it.get("pkg"))
                    or str(it.get("app_key") or "").lower().startswith("android:")
                    or pth_toplevels.is_android_app_id(it.get("app_id"))
                ))
            )
            if not same:
                kept.append(it)
        self._suppressed_launches = kept

    def match_suppressed_window(self, win):
        """Visszaadja 'minimize' | 'close' | None, ha az ablak egy elnyomott indításhoz tartozik."""
        self._prune_suppressed()
        if not self._suppressed_launches or not isinstance(win, dict):
            return None
        aid = str(win.get("app_id") or "").strip()
        if pth_toplevels.is_ignored_window(aid, win.get("title")):
            return None
        is_andr = pth_toplevels.is_android_app_id(aid)
        win_pkg = aid.split(".", 1)[1].strip().lower() if aid.lower().startswith("waydroid.") else ""
        eff_pkg = win_pkg
        if is_andr and not eff_pkg:
            eff_pkg = str((pth_android.get_runtime_state() or {}).get("package") or "").strip().lower()
        for it in self._suppressed_launches:
            if is_andr:
                ip = str(it.get("pkg") or "").strip().lower()
                if not ip:
                    iak = str(it.get("app_key") or "").strip()
                    if iak.lower().startswith("android:"):
                        ip = iak.split(":", 1)[1].strip().lower()
                if ip and ip != "waydroid":
                    if eff_pkg and eff_pkg == ip:
                        return it.get("mode", "minimize")
                elif str(it.get("app_key") or "").lower().startswith("android:") and not eff_pkg:
                    return it.get("mode", "minimize")
            else:
                spec = it.get("spec")
                if spec:
                    try:
                        import android_splash as pth_splash
                        if pth_splash.desktop_app_id_matches(aid, spec):
                            return it.get("mode", "minimize")
                    except Exception:
                        pass
                ia = str(it.get("app_id") or "").strip().lower().removesuffix(".desktop")
                wa = aid.lower()
                if ia and (wa == ia or wa.endswith("." + ia) or ia.endswith("." + wa)):
                    return it.get("mode", "minimize")
        return None

    def _suspend_android_splash(self):
        """Elrejti az indítóképet (pl. Appváltó nyílt fölé), de az indítás zavartalanul megy tovább."""
        splash = getattr(self.app, "android_splash", None)
        if splash is not None and hasattr(splash, "suspend_overlay"):
            return splash.suspend_overlay()
        return False

    def _cancel_android_splash(self, reason="cancel", suppress_mode=None):
        """Megszakítja az indítóképet ÉS a folyamatban lévő indítás megjelenítését."""
        splash = getattr(self.app, "android_splash", None)
        if suppress_mode in ("minimize", "close"):
            cur_meta = None
            if splash is not None and hasattr(splash, "loading_entry"):
                cur_meta = splash.loading_entry()
            if isinstance(cur_meta, dict):
                self.suppress_launch(
                    app_key=cur_meta.get("app_key") or "",
                    app_id=cur_meta.get("app_id") or "",
                    package=cur_meta.get("android_pkg") or "",
                    spec=cur_meta.get("spec"),
                    mode=suppress_mode,
                )
            elif self._pending_launch is not None:
                pk = self._pending_launch[1]
                pkg = pk.split(":", 1)[1] if pk.startswith("android:") else ""
                aid = pk.split(":", 1)[1] if pk.startswith("win:") else ""
                self.suppress_launch(app_key=pk, app_id=aid, package=pkg, mode=suppress_mode)
        ev = getattr(self.app, "_android_launch_cancel", None)
        if ev is not None:
            ev.set()
        if suppress_mode in ("minimize", "close"):
            self.app._android_cancel_reason = suppress_mode
        elif reason == "switch_app":
            self.app._android_cancel_reason = "switch"
        dev = getattr(self.app, "_desktop_launch_cancel", None)
        if dev is not None:
            dev.set()
        st_a = getattr(self.app, "_android_launch_state", None)
        if isinstance(st_a, dict):
            st_a["active"] = False
            if st_a.get("spinner") and st_a.get("btn") is not None and hasattr(self.app, "finish_tile_launch"):
                self.app.finish_tile_launch(st_a["btn"], None)
        st_d = getattr(self.app, "_desktop_launch_state", None)
        if isinstance(st_d, dict):
            st_d["active"] = False
            if st_d.get("spinner") and st_d.get("btn") is not None and hasattr(self.app, "finish_tile_launch"):
                self.app.finish_tile_launch(st_d["btn"], None)
        if splash is not None:
            # Bezárásnál a még el nem kezdett teljes képernyő elmarad; Háznál és Lerakásnál beáll
            splash.cancel(drop_enter=suppress_mode == "close")

    def cancel_loading_app(self, entry=None):
        """Appváltó kártyájának bezárása töltés közben: megszakítja az indítást és bezárja."""
        ent = entry or {}
        pkg = str(ent.get("android_pkg") or "").strip()
        aid = str(ent.get("real_app_id") or ent.get("app_id") or "").strip()
        ak = str(ent.get("app_key") or (make_app_key("android", pkg) if pkg else make_app_key("win", aid)))
        self.suppress_launch(app_key=ak, app_id=aid, package=pkg, spec=ent.get("spec"), mode="close")
        self._cancel_android_splash(reason="switcher_close_loading", suppress_mode="close")
        self._pending_launch = None
        self.state.active_app = None
        self.commit_home_underneath(reason="switcher_close_loading")
        self.persist_state()

    def cancel_reopening(self):
        """Újranyitás közben mást kértek: az Android-app előhozása ne ugorjon utólag a másik elé."""
        splash = getattr(self.app, "android_splash", None)
        if splash is not None and splash.is_bare_loading() is True:
            self._cancel_android_splash(reason="reopen_replaced", suppress_mode="minimize")

    def _cancel_live_home(self):
        live = getattr(self.app, "live_home", None)
        if live is not None:
            live.abort()

    def _cancel_exit_cover(self):
        self._cancel_live_home()
        self._exit_seq = getattr(self, "_exit_seq", 0) + 1
        exit_cover = getattr(self.app, "app_exit", None)
        if exit_cover is not None:
            exit_cover.cancel()

    def _activate_app_dest(self, dest):
        app_key = str(dest.get("app_key") or "")
        pkg = str(dest.get("package") or "")
        aid = str(dest.get("app_id") or "")
        if app_key.startswith("android:") and hasattr(self.app, "launch_android_app"):
            p = pkg or app_key.split(":", 1)[1]
            self.app.launch_android_app(p, source="switcher")
            self.persist_state()
            return

        def work():
            try:
                if app_key.startswith("android:"):
                    p = pkg or app_key.split(":", 1)[1]
                    if not pth_android.activate_existing_window(p):
                        pth_android.launch_app(p)
                elif aid:
                    pth_toplevels.activate_window({"app_id": aid})
                elif app_key.startswith("win:"):
                    pth_toplevels.activate_window({"app_id": app_key.split(":", 1)[1]})
            except Exception as e:
                pth_event_log.log_event("nav", "bg_error", "navigation", ok=False, fn="activate_app_place", err=str(e))
            finally:
                if GLib is not None and getattr(self.app, "android_header", None) is not None:
                    GLib.idle_add(self.app.android_header.refresh)

        threading.Thread(target=work, daemon=True).start()
        self.persist_state()

    def _is_osk_visible(self):
        # Elsőként a proxy valódi láthatósági állapotát nézzük (visszatartott / auto-fókusz
        # billentyűzetnél a D-Bus Visible=true, de a képernyőn nincs semmi!).
        try:
            import osk_proxy as pth_osk_proxy
            shown = pth_osk_proxy.read_osk_shown_state()
            if shown is not None:
                return bool(shown)
        except Exception:
            pass
        return bool(getattr(self.app, "_osk_visible", False))

    def _is_osk_settling(self, grace_s=0.6):
        """Igaz, ha a billentyűzet nyitva van vagy az elmúlt 0,6 mp-ben zárult be (ablak visszanövés alatt)."""
        if self._is_osk_visible():
            return True
        closed_at = float(getattr(self.app, "_osk_closed_at", -10.0) or -10.0)
        return (time.monotonic() - closed_at) < float(grace_s)

    def _hide_osk_if_open(self):
        dbus_vis = bool(getattr(self.app, "_osk_dbus_visible", False))
        if not self._is_osk_visible() and not dbus_vis:
            return False
        if hasattr(self.app, "_set_osk_visible_helper"):
            self.app._set_osk_visible_helper(False)
            return True
        return False

    def _close_quick_settings(self):
        """A sáv gombja előbb a nyitott panelt zárja be, és csak utána teszi a dolgát."""
        qs = getattr(self.app, "quick_settings", None)
        if qs is not None and qs.is_visible():
            qs.close(immediate=True)
            self.state.close_overlay("quick_settings")
        panel = getattr(self.app, "home_panel", None)
        if panel is not None and panel.is_visible() is True:
            # App fölött azonnal: a kilépő takarás képén ne legyen rajta; a Kezdőlapon visszahúzódik a gombba
            panel.close(immediate=pth_toplevels.has_visible_app_window(self._current_windows()))
        dock = getattr(self.app, "dock", None)
        if dock is not None:
            dock.hide_menu()
        apps = getattr(self.app, "apps_panel", None)
        if apps is not None and apps.is_visible() is True:
            apps.close(immediate=pth_toplevels.has_visible_app_window(self._current_windows()))

    # ---- nyilvános hívási pontok ----
    def _capture_fg_thumb(self, wins=None, sync=False, allow_screen=True):
        if os.environ.get("PTH_TEST"):
            return ""
        try:
            splash = getattr(self.app, "android_splash", None)
            if splash is not None and splash.is_active():
                return ""
            w = pth_toplevels.active_window(wins if wins is not None else self._current_windows())
            if not w or w.get("minimized"):
                return ""
            aid = str(w.get("app_id") or "").strip()
            if not aid or pth_toplevels.is_ignored_window(aid, w.get("title")):
                return ""
            osk_busy = self._is_osk_settling()
            is_andr = pth_toplevels.is_android_app_id(aid)
            # Nyitott vagy épp bezáruló billentyűzetnél Linux-ablak még zsugorított lehet:
            # ne írjuk felül a legutóbbi jó előnézetet torz/alacsony képpel! Androidnál nem
            # zsugorodik, de a teljes képernyős grim-tartalékot letiltjuk.
            if osk_busy and not is_andr:
                return ""
            k = pth_thumbs.thumb_key(aid)
            if k:
                pth_thumbs.record_mru(k)
                if sync:
                    return pth_thumbs.capture_window(
                        k, app_id=aid, is_active=True, allow_screen_fallback=allow_screen and not osk_busy,
                        is_fullscreen=bool(w.get("fullscreen")),
                    ) or ""
                pth_thumbs.capture_window_async(
                    k, app_id=aid, is_active=True, allow_screen_fallback=allow_screen and not osk_busy,
                    is_fullscreen=bool(w.get("fullscreen")),
                )
        except Exception as e:
            pth_event_log.log_event("nav", "thumb_capture_err", "navigation", ok=False, err=str(e))
        return ""

    def _exit_info_for_fg(self, fg, app_key="", wins=None):
        w = None
        for cand in (wins or ()):
            if not pth_toplevels.is_ignored_window(cand.get("app_id"), cand.get("title")) and not cand.get("minimized"):
                if cand.get("active"):
                    w = cand
                    break
                if w is None:
                    w = cand
        aid = str((fg or {}).get("app_id") or (w or {}).get("app_id") or "").strip()
        pkg = str((fg or {}).get("package") or "").strip()
        if not pkg and app_key.startswith("android:"):
            pkg = app_key.split(":", 1)[1].strip()
        if not pkg and aid.lower().startswith("waydroid."):
            pkg = aid.split(".", 1)[1].strip()
        k = pth_thumbs.thumb_key(aid, pkg) or app_key
        is_andr = bool(pkg or pth_toplevels.is_android_app_id(aid))
        has_hdr = is_andr
        full_cov = bool((w or {}).get("fullscreen", False))
        title = str((w or {}).get("title") or "").strip()
        return {
            "key": k, "app_id": aid, "pkg": pkg, "title": title,
            "has_header": has_hdr, "full_cover": full_cov,
        }

    def _active_win_dict(self, wins=None):
        lst = wins if wins is not None else self._current_windows()
        act = pth_toplevels.active_window(lst)
        if act is not None and not act.get("minimized"):
            return act
        for w in lst or ():
            if not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title")) and not w.get("minimized"):
                return w
        return None

    def _header_dims(self):
        """A teljes méretű ablak fejléce a képernyő tetején: (szélesség, magasság)."""
        import design as pth_design
        import ds as pth_ds
        return self._cover_dims(full=True)[0], pth_ds.dp(pth_design.SIZE["wm_bar"])

    def _cover_dims(self, full=False):
        """Az app helye a képernyőn: a sáv fölött, vagy (`full`) az egész."""
        try:
            import design as pth_design
            import ds as pth_ds
            w, h = 1280, 720
            mon = None
            win = getattr(self.app, "win", None)
            if win is not None:
                disp = win.get_display()
                if disp is not None:
                    mons = disp.get_monitors()
                    if mons is not None and mons.get_n_items() > 0:
                        mon = mons.get_item(0)
            if mon is not None:
                g = mon.get_geometry()
                w, h = int(g.width), int(g.height)
            dock_h = 0 if full else pth_ds.dp(pth_design.SIZE["wb_height"])
            return w, max(200, h - dock_h)
        except Exception:
            return 1280, 664

    def _others_seen(self, wins, win):
        """Az elöl lévő `win` mellett látszó többi ablak: ezek a lerakásakor és a bezárásakor a helyükön maradnak. Teljes
        méretűnél üres, akkor is, ha épp a billentyűzet fölé húzódott."""
        others = pth_toplevels.seen_beside(wins, win)
        if others and win.get("identifier"):
            try:
                import osk_proxy as pth_osk_proxy
                if pth_osk_proxy.read_osk_lifted() == win["identifier"]:
                    return []
            except ImportError:
                pass
        return others

    def _front_is_small(self, wins=None):
        """Igaz, ha elöl nem teljes méretű linuxos ablak van. Nyitott billentyűzetnél hamis: olyankor a teljes
        méretű ablak is kisebb, és a képernyő képe takar."""
        win = self._active_win_dict(wins)
        return bool(
            win and not win.get("maximized") and not win.get("fullscreen")
            and not pth_toplevels.is_android_app_id(win.get("app_id")) and not self._is_osk_settling()
        )

    def _run_with_exit_cover(self, fg, app_key="", wins=None, action_name="exit",
                             capture_before=True, allow_cached=True, pre_texture=None, need_image=False,
                             snapshot=False,
                             on_covered=None, hide_fn=None, on_done=None, on_stay=None):
        """Egyetlen atomi, animált kilépési folyamat: takarás -> fejléc/ablak elrejtés -> zsugorodó/halványuló eltűnés.

        Nyitott billentyűzetnél a takarás a képernyő pillanatképe: a rövidebb ablakról készült előnézet
        torz lenne, az app ikonja pedig köztes felvillanás.
        `need_image`: friss kép híján (pl. fekete videókocka) nincs takarás, hanem egyetlen váltás:
        az app ikonja vagy egy régi kép köztes felvillanás lenne.
        `snapshot`: a takarás mindig a képernyő friss képe. Ha a `hide_fn` hamisat ad (az ablak maradt), a
        takarás nyom nélkül eltűnik, és `on_stay` jön: a kép és az ablak ugyanaz, így semmi nem villan.
        Kis (nem teljes méretű) ablaknál nincs takarás: a képe teljes méretűre fújódna, mögötte pedig úgyis a
        Kezdőlap él."""
        exit_cover = getattr(self.app, "app_exit", None)
        use_cover = (
            fg is not None
            and exit_cover is not None
            and getattr(exit_cover, "_layer_mode", False)
            and not os.environ.get("PTH_TEST")
            and GLib is not None
            and not self._front_is_small(wins)
        )
        live = getattr(self.app, "live_home", None)
        if snapshot and callable(hide_fn) and live is not None and not os.environ.get("PTH_TEST"):
            # Bezárás: a kis ablak helyben tűnik el, a méretváltás közepén onnan, ahol tart
            if live.vanish(hide_fn, on_done, on_stay, lambda: self._run_with_exit_cover(
                    fg, app_key=app_key, wins=wins, action_name=action_name, capture_before=capture_before,
                    allow_cached=allow_cached, need_image=need_image, on_covered=on_covered, hide_fn=hide_fn,
                    on_done=on_done, on_stay=on_stay)) is True:
                return
        if not use_cover:
            if callable(on_covered):
                on_covered()
            if callable(hide_fn):
                def _plain():
                    gone = None
                    try:
                        if capture_before:
                            self._capture_fg_thumb(wins=wins, sync=True)
                        gone = hide_fn()
                    except Exception as e:
                        pth_event_log.log_event("nav", "bg_error", "navigation", ok=False, fn="_plain", err=str(e))
                    finally:
                        after = on_stay if gone is False and callable(on_stay) else on_done
                        if callable(after) and GLib is not None:
                            GLib.idle_add(lambda: (after(), False)[1])
                if not os.environ.get("PTH_TEST"):
                    threading.Thread(target=_plain, daemon=True).start()
                else:
                    _plain()
            elif callable(on_done):
                on_done()
            return

        info = self._exit_info_for_fg(fg, app_key=app_key, wins=wins)
        seq = getattr(self, "_exit_seq", 0) + 1
        self._exit_seq = seq

        def _settled(gone, egen=None):
            if seq != getattr(self, "_exit_seq", 0):
                return False        # közben más művelet vette át
            if gone is False:
                exit_cover.cancel()
                if callable(on_stay):
                    on_stay()
                return False
            if callable(on_done):
                on_done()
            if egen is not None:
                exit_cover.reveal(egen)
            return False

        def _present_cover(cap_path="", screen=None, header=None):
            if seq != getattr(self, "_exit_seq", 0):
                return
            screen_tex = pth_fs_tr.region_texture(screen)
            if need_image and not cap_path and screen_tex is None:
                if callable(hide_fn):
                    threading.Thread(target=lambda: GLib.idle_add(_settled, hide_fn()), daemon=True).start()
                if callable(on_covered):
                    on_covered()
                return
            pv_path = cap_path or (pth_thumbs.get_thumb_path(info["key"]) if (allow_cached and info["key"]) else "")

            def _after_commit(egen):
                if callable(on_covered):
                    on_covered()
                if callable(hide_fn):
                    def _bg_hide():
                        gone = None
                        try:
                            gone = hide_fn()
                        except Exception as e:
                            pth_event_log.log_event("nav", "bg_error", "navigation", ok=False, fn="_bg_hide", err=str(e))
                        finally:
                            GLib.idle_add(_settled, gone, egen)
                    threading.Thread(target=_bg_hide, daemon=True).start()
                else:
                    if callable(on_done):
                        on_done()
                    exit_cover.reveal(egen)

            exit_cover.show_cover(
                app_key=info["key"],
                app_id=info["app_id"],
                pkg=info["pkg"],
                title=info["title"],
                texture=screen_tex or pre_texture,
                preview_path=pv_path,
                header=pth_fs_tr.region_texture(header),
                has_header=info["has_header"],
                full_cover=info["full_cover"],
                action=action_name,
                on_committed=_after_commit,
            )

        if capture_before:
            osk_open = self._is_osk_settling()

            def _bg_cap():
                cap, screen, header = "", None, None
                try:
                    if (osk_open or snapshot) and not info["pkg"]:
                        screen = pth_fs_tr.capture_region(0, 0, *self._cover_dims(full=info["full_cover"]))
                    if screen is None and not snapshot:
                        if not info["full_cover"]:      # a fejléc maga, így mozgás közben sem ugrik
                            header = pth_fs_tr.capture_region(0, 0, *self._header_dims())
                        cap = self._capture_fg_thumb(wins=wins, sync=True)
                except Exception as e:
                    pth_event_log.log_event("nav", "bg_error", "navigation", ok=False, fn="_bg_cap", err=str(e))
                    cap = ""
                finally:
                    GLib.idle_add(lambda: (_present_cover(cap, screen, header), False)[1])
            threading.Thread(target=_bg_cap, daemon=True).start()
        else:
            _present_cover("")

    def is_first_run(self):
        """Igaz, ha jelenleg az első indítási varázsló aktív."""
        if self.state.launcher_page == "first_run":
            return True
        stack = getattr(self.app, "stack", None)
        return stack is not None and stack.get_visible_child_name() == "first_run"

    def _reopening(self, live):
        """Egy lerakott app képe épp a csempéjéből nő ki."""
        splash = getattr(self.app, "android_splash", None)
        return live.opening() is True or (splash is not None and splash.is_bare_loading() is True)

    def go_home(self, reason="home_btn", minimize_windows=True, on_gone=None, live_ok=True):
        """`on_gone`: az élő kép (`live_home.py`) hívja, amely már takar: nincs kilépő takarás, és szól, ha az app lekerült.
        `live_ok`: ha van app elöl, az élő kép viheti a Kezdőlapra; ha mégsem tudja, hamissal hív vissza."""
        live = getattr(self.app, "live_home", None)
        if on_gone is None and live is not None:
            if live.busy():
                return
            if self._reopening(live):
                # Újranyitás közben nincs mit eltakarni: a mozgás megáll, és takarás nélkül jön a Kezdőlap
                on_gone, live_ok = (lambda: None), False
            if live.moving() is not True or not (live_ok and minimize_windows):
                live.abort()
            if (live_ok and minimize_windows
                    and live.press(lambda: self.go_home(reason=reason, live_ok=False)) is True):
                return
        self._close_quick_settings()
        if self.is_first_run():
            self.state._log("home_blocked", reason=reason, page="first_run")
            return
        board = getattr(self.app, "home_board", None)
        if board is not None:
            board.home_button()
        # A Kezdőlap gombról indított felhúzás kétszer szól (gomb + kézmozdulat): a második ne kezdje
        # újra a folyamatban lévő kilépést (lassabb lenne, és az app ikonja villanna be)
        now = time.monotonic()
        place = self.state.current_place()
        if (on_gone is None and now - self._home_at < HOME_REPEAT_S and place.get("kind") == "launcher" and place.get("page") == "home"):
            return
        self._home_at = now
        self._cancel_android_splash(reason=f"home:{reason}", suppress_mode="minimize")
        self._pending_launch = None
        self._seen_active_window = False
        self._suppress_win_until = time.monotonic() + 2.0
        wins = self._current_windows() if (minimize_windows and not os.environ.get("PTH_TEST")) else None
        fg = self._detect_foreground_app(wins) if wins is not None else None
        self.state.go_home(reason=reason)
        if not minimize_windows or os.environ.get("PTH_TEST"):
            if getattr(self.app, "android_header", None) is not None:
                self.app.android_header.hide_immediate()
            self.app._show_raw("home", push=False)
            self._capture_fg_thumb()
            self._focus_launcher_window()
            self.persist_state()
            return

        def _covered():
            if getattr(self.app, "android_header", None) is not None:
                self.app.android_header.hide_immediate()
            self._hide_osk_if_open()
            self.app._show_raw("home", push=False)

        fs_wins = [w for w in (wins or ()) if w.get("fullscreen") and not w.get("minimized")]

        def _hide_home():
            fs_back = self._forget_fullscreen(fs_wins)
            pth_toplevels.minimize_all_app_windows()
            if fs_wins:
                threading.Thread(target=self._finish_fullscreen_exit, args=(fs_wins, fs_back), daemon=True).start()

        if on_gone is not None:
            self._leave_under_live(wins, _covered, _hide_home, on_gone, thumb=reason == "live")
            self.persist_state()
            return

        self._run_with_exit_cover(
            fg,
            app_key=(fg or {}).get("app_key") or "",
            wins=wins,
            action_name=f"home:{reason}",
            capture_before=True,
            need_image=bool(fs_wins),
            on_covered=_covered,
            hide_fn=_hide_home,
            on_done=self._focus_launcher_window,
        )
        self.persist_state()

    def wait_left(self, timeout_s=0.6):
        """Háttérszálból: a folyamatban lévő lerakás vége. Az újranyitott appot különben az még visszatenné."""
        done = getattr(self, "_left", None)
        if done is not None:
            done.wait(timeout_s)

    def _leave_under_live(self, wins, covered, hide_fn, on_gone, thumb=True):
        """Az app lerakása az élő kép alatt; az Appváltó kártyájának képe az ablakból készül, nem a képernyőről."""
        self._exit_seq = getattr(self, "_exit_seq", 0) + 1
        self._left = left = threading.Event()
        live = getattr(self.app, "live_home", None)
        covered()

        def _gone():
            self._focus_launcher_window()
            on_gone()
            return False

        def _work():
            try:
                if thumb:
                    self._capture_fg_thumb(wins=wins, sync=True, allow_screen=False)
            except (OSError, ValueError, RuntimeError) as e:
                pth_event_log.log_event("nav", "bg_error", "navigation", ok=False, fn="live_thumb", err=str(e))
            try:
                if live is not None:
                    live.scenes.wait_placed()
                hide_fn()
            except Exception as e:
                pth_event_log.log_event("nav", "bg_error", "navigation", ok=False, fn="live_hide", err=str(e))
            finally:
                left.set()
                GLib.idle_add(_gone)
        threading.Thread(target=_work, daemon=True).start()

    @staticmethod
    def _forget_fullscreen(fs_wins):
        """A lerakás ELŐTT: a figyelő ne vigye vissza teljes képernyőre az appot. Igaz, ha Vissza is kell."""
        need_back = False
        for w in fs_wins:
            if pth_toplevels.is_android_app_id(w.get("app_id")):
                st, need_back = pth_fs.leave_for_home(w)
                pth_fs.write_state(st)
        return need_back

    @staticmethod
    def _finish_fullscreen_exit(fs_wins, need_back):
        """A már lerakott ablakok kilépése a teljes képernyőből: a felhasználó ebből nem lát semmit."""
        for w in fs_wins:
            pth_toplevels.set_window_fullscreen(w, on=False)
        if need_back:
            try:
                subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                    ["sudo", "-n", pth_toplevels.ROOT_HELPER, "waydroid-back"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=16.0,
                )
            except (OSError, subprocess.SubprocessError) as e:
                pth_event_log.log_event("nav", "bg_error", "navigation", ok=False, fn="_finish_fullscreen_exit", err=str(e))
        if any(pth_toplevels.is_android_app_id(w.get("app_id")) for w in fs_wins):
            pth_bars.apply("")      # visszahozáskor az app már a fejléc alatt kezdődjön

    def show_page(self, page, path="", push=True, reason="ui"):
        if page == "home" and push:
            self.state.open_page("home", push=False, reason=reason)
            self.app._show_raw("home", push=False)
            self.persist_state()
            return
        self.state.open_page(page, path=path, push=push, reason=reason)
        self.app._show_raw(page, push=False)
        self._uncover_page(reason)
        self.persist_state()

    def _uncover_page(self, reason="ui"):
        """App fölött megnyitott lapnál lerakja az appot: különben a lap láthatatlanul, mögötte nyílna meg."""
        if os.environ.get("PTH_TEST"):
            return
        wins = self._current_windows()
        if not pth_toplevels.has_visible_app_window(wins):
            return
        self._suppress_win_until = time.monotonic() + 2.0
        fg = self._detect_foreground_app(wins)

        def _covered():
            if getattr(self.app, "android_header", None) is not None:
                self.app.android_header.hide_immediate()
            self._hide_osk_if_open()

        self._run_with_exit_cover(
            fg, app_key=(fg or {}).get("app_key") or "", wins=wins, action_name=f"page:{reason}",
            on_covered=_covered, hide_fn=pth_toplevels.minimize_all_app_windows, on_done=self._focus_launcher_window,
        )

    def open_settings(self, path, reason="ui"):
        self.state.open_page("settings", path=path, push=True, reason=reason)
        self.app._show_raw("settings", push=False)
        if path and getattr(self.app, "settings_frame", None) is not None:
            self.app.settings_frame.open(path, animate=False)
        self._uncover_page(reason)
        self.persist_state()

    def commit_home_underneath(self, reason="app_covered"):
        """Némán Kezdőlapra állítja a launchert az elöl lévő app / Appváltó alatt."""
        if self.is_first_run():
            return False
        changed = self.state.commit_home_underneath(reason=reason)
        if hasattr(self.app, "_switch_page_underneath"):
            self.app._switch_page_underneath("home")
        if changed:
            self.persist_state()
        return changed

    def note_app_launch(self, app_key, app_id="", package="", source="ui"):
        self._cancel_exit_cover()
        is_new_andr = bool(package or str(app_key or "").startswith("android:"))
        # Ha másik app éppen töltődik, nyomjuk el a megjelenését, hogy ne ugorjon az új app elé
        splash = getattr(self.app, "android_splash", None)
        if splash is not None and hasattr(splash, "is_loading") and splash.is_loading():
            cur_meta = splash.loading_entry() if hasattr(splash, "loading_entry") else None
            if isinstance(cur_meta, dict):
                cur_key = str(cur_meta.get("app_key") or "")
                if cur_key and cur_key != str(app_key or "") and not (is_new_andr and cur_key.startswith("android:")):
                    self.suppress_launch(
                        app_key=cur_key,
                        app_id=cur_meta.get("app_id") or "",
                        package=cur_meta.get("android_pkg") or "",
                        spec=cur_meta.get("spec"),
                        mode="minimize",
                    )
        self.clear_suppressed(app_key=app_key, app_id=app_id, package=package, clear_android=is_new_andr)
        self._capture_fg_thumb()
        k = pth_thumbs.thumb_key(app_id, package)
        if k:
            pth_thumbs.record_mru(k)
        self.state.launch_app(app_key, app_id=app_id, package=package, source=source)
        self._pending_launch = (time.monotonic(), app_key)
        self._seen_active_window = False
        self._suppress_win_until = 0.0
        self.persist_state()

    def open_switcher_over_app(self):
        """Appváltó megnyitása Layer.OVERLAY rétegben a futó app vagy indítókép fölé, lerakás nélkül.

        A futó ablak nem rakódik le és nem változik a mérete (a videó/hang folyamatosan megy).
        Ha éppen egy app indítóképe látszik, az indítás zavartalanul megy tovább, az Appváltó
        pedig azonnal fölé nyílik (töltőképernyőről nem készül pillanatkép).
        """
        if self.is_first_run():
            return
        live = getattr(self.app, "live_home", None)
        if live is not None and live.scenes.busy() is True:         # az ablak előbb a helyére ér
            live.scenes.later(self.open_switcher_over_app)
            return
        if live is not None and live.opening() is True:
            live.stop_opening()
        self._cancel_live_home()
        splash = getattr(self.app, "android_splash", None)
        is_splash_loading = bool(splash is not None and hasattr(splash, "is_loading") and splash.is_loading())
        if splash is not None and not is_splash_loading and splash.is_active():
            if splash.sm.mode in ("fs_enter", "fs_exit"):
                splash.cancel()
        sw = getattr(self.app, "app_switcher", None)
        if sw is None:
            return
        wins = self._current_windows() if not os.environ.get("PTH_TEST") else None
        if is_splash_loading:
            # Töltőképernyőről nem készül kép, az Appváltó azonnal fölé nyílik
            meta = splash.loading_entry() if hasattr(splash, "loading_entry") else None
            override = (
                app_place(meta.get("app_key") or "", app_id=meta.get("app_id") or "", package=meta.get("android_pkg") or "")
                if isinstance(meta, dict) else self.state.current_place()
            )
            self.state.open_overlay("app_switcher", active_app_override=override)
            self.persist_state()
            sw.open(wins_snapshot=wins, notify_nav=False)
            return
        fg = self._detect_foreground_app(wins) if wins is not None else self._detect_foreground_app()
        if fg is None or os.environ.get("PTH_TEST") or GLib is None:
            sw.open(wins_snapshot=wins)
            return
        self._switcher_open_seq = getattr(self, "_switcher_open_seq", 0) + 1
        seq = self._switcher_open_seq
        self.state.open_overlay("app_switcher", active_app_override=fg)
        self.persist_state()
        self._hide_osk_if_open()

        def _bg_cap_then_open():
            try:
                # Előnézet rögzítése még az Appváltó megjelenítése előtt (sync, háttérszál)
                self._capture_fg_thumb(wins=wins, sync=True)
            except Exception as e:
                pth_event_log.log_event("nav", "bg_error", "navigation", ok=False, fn="switcher_pre_cap", err=str(e))
            finally:
                def _show():
                    if seq != getattr(self, "_switcher_open_seq", 0):
                        return False
                    if not sw.is_visible() and self.state.switcher_open:
                        sw.open(wins_snapshot=wins, notify_nav=False)
                    return False
                GLib.idle_add(_show)

        threading.Thread(target=_bg_cap_then_open, daemon=True).start()

    def open_switcher_from_live(self, live):
        """Felhúzás és megállás: az élő kép a saját kártyájába simul (`switcher_flight.py`). Az app a helyén marad."""
        sw, wins = self.app.app_switcher, self._current_windows()
        self._switcher_open_seq = getattr(self, "_switcher_open_seq", 0) + 1
        self.state.open_overlay("app_switcher", active_app_override=self._detect_foreground_app(wins))
        self.persist_state()
        win = self._active_win_dict(wins)
        key = pth_thumbs.thumb_key((win or {}).get("app_id"))
        if key:
            pth_thumbs.record_mru(key)
        osk_h = self._osk_height()
        self._hide_osk_if_open()
        sw.open_from_live(live, wins, osk_h)

    def _osk_height(self):
        """A kint lévő billentyűzet magassága képpontban, vagy 0."""
        try:
            import osk_proxy as pth_osk_proxy
            return pth_osk_proxy.read_osk_height() if self._is_osk_visible() else 0
        except ImportError:
            return 0

    def open_switcher_with_cover(self):
        """Visszafelé kompatibilis név: az Appváltó már lerakás nélkül fölé nyílik."""
        self.open_switcher_over_app()

    def on_switcher_open(self):
        if self.is_first_run():
            return
        splash = getattr(self.app, "android_splash", None)
        is_splash_loading = bool(splash is not None and hasattr(splash, "is_loading") and splash.is_loading())
        if splash is not None and not is_splash_loading and splash.is_active():
            if splash.sm.mode in ("fs_enter", "fs_exit"):
                splash.cancel()
        if is_splash_loading and hasattr(splash, "loading_entry"):
            meta = splash.loading_entry()
            override = (
                app_place(meta.get("app_key") or "", app_id=meta.get("app_id") or "", package=meta.get("android_pkg") or "")
                if isinstance(meta, dict) else self.state.current_place()
            )
        else:
            fg = self._detect_foreground_app()
            override = fg if fg is not None else self.state.snapshot_launcher_place()
        self.state.open_overlay("app_switcher", active_app_override=override)
        self.persist_state()

    def on_switcher_close(self):
        self._switcher_open_seq = getattr(self, "_switcher_open_seq", 0) + 1
        self._cancel_exit_cover()
        self.state.close_overlay("app_switcher")
        self.persist_state()

    def activate_from_switcher(self, entry):
        self._switcher_open_seq = getattr(self, "_switcher_open_seq", 0) + 1
        self._cancel_exit_cover()
        pkg = str(entry.get("android_pkg") or "").strip()
        aid = str(entry.get("real_app_id") or entry.get("app_id") or "").strip()
        if pkg:
            app_key = make_app_key("android", pkg)
        else:
            app_key = make_app_key("win", aid)
        is_new_andr = bool(pkg or app_key.startswith("android:"))
        # Ha másik app éppen töltődik, nyomjuk el a megjelenését
        splash = getattr(self.app, "android_splash", None)
        if splash is not None and hasattr(splash, "is_loading") and splash.is_loading():
            cur_meta = splash.loading_entry() if hasattr(splash, "loading_entry") else None
            if isinstance(cur_meta, dict):
                cur_key = str(cur_meta.get("app_key") or "")
                if cur_key and cur_key != app_key and not (is_new_andr and cur_key.startswith("android:")):
                    self.suppress_launch(
                        app_key=cur_key,
                        app_id=cur_meta.get("app_id") or "",
                        package=cur_meta.get("android_pkg") or "",
                        spec=cur_meta.get("spec"),
                        mode="minimize",
                    )
        self.clear_suppressed(app_key=app_key, app_id=aid, package=pkg, clear_android=is_new_andr)
        self.state.launch_app(app_key, app_id=aid, package=pkg, source="switcher")
        self._pending_launch = (time.monotonic(), app_key)
        self._seen_active_window = False
        self._suppress_win_until = 0.0
        self.persist_state()

    def minimize_active(self, source="ui", live_ok=True):
        """Lerakás: ugyanaz a mozgás, mint a Kezdőlap gombnál. `live_ok`: hamissal az élő kép hív vissza, ha mégsem
        tudja vinni; akkor (és ahol el sem indulhat) a kilépő takarás jön. Ha a kis vagy félre tett ablak mellett más is
        látszik, csak az az egy kerül le."""
        live = getattr(self.app, "live_home", None)
        if live_ok and live is not None:
            if live.busy() is True:
                return
            if self._reopening(live):
                self.go_home(reason=f"minimize:{source}")
                return
        wins = self._current_windows()
        win = self._active_win_dict(wins)
        if self._others_seen(wins, win):
            self._put_down(win, wins, source)
            return
        if live_ok and live is not None:
            if live.moving() is not True:
                live.abort()
            if live.press(lambda: self.minimize_active(source=source, live_ok=False)) is True:
                return
        self._cancel_android_splash(reason=f"minimize:{source}", suppress_mode="minimize")
        self._pending_launch = None
        self._seen_active_window = False
        self._suppress_win_until = time.monotonic() + 2.0
        fg = self._detect_foreground_app(wins)
        app_key = fg["app_key"] if fg else ((self.state.active_app or {}).get("app_key") or "")
        live = self._live_app_keys(wins)
        res = self.state.minimize_app(app_key=app_key, live_app_keys=live, reason=f"minimize:{source}")

        if res["dest"]["kind"] == "launcher":
            def _covered():
                if getattr(self.app, "android_header", None) is not None:
                    self.app.android_header.hide_immediate()
                self._hide_osk_if_open()
                self._apply_launcher_dest(res["dest"])

            if os.environ.get("PTH_TEST"):
                _covered()
                return
            self._run_with_exit_cover(
                fg,
                app_key=app_key,
                wins=wins,
                action_name=f"minimize:{source}",
                capture_before=True,
                on_covered=_covered,
                hide_fn=pth_toplevels.minimize_all_app_windows,
                on_done=self._focus_launcher_window,
            )
        else:
            # Vissza az origin appra (pl. Appváltóból váltottunk másik appra)
            if os.environ.get("PTH_TEST") or not fg:
                if getattr(self.app, "android_header", None) is not None:
                    self.app.android_header.hide_immediate()
                self._activate_app_dest(res["dest"])
                return

            def _hide_fg():
                if fg["app_key"].startswith("android:") and not res["dest"]["app_key"].startswith("android:"):
                    pth_toplevels.minimize_android_windows()
                elif fg.get("app_id"):
                    pth_toplevels.minimize_window({"app_id": fg["app_id"]})

            self._run_with_exit_cover(
                fg,
                app_key=app_key,
                wins=wins,
                action_name=f"minimize_switch:{source}",
                capture_before=True,
                on_covered=lambda: (
                    self.app.android_header.hide_immediate()
                    if getattr(self.app, "android_header", None) is not None else None,
                    self._hide_osk_if_open(),
                ),
                hide_fn=_hide_fg,
                on_done=lambda: self._activate_app_dest(res["dest"]),
            )

    def _put_down(self, win, wins, source):
        """Egyetlen ablak lerakása: a mellette látszó a helyén marad, a Kezdőlap nem jön elő."""
        self.state._log("put_down", app=str(win.get("app_id") or ""), reason=f"minimize:{source}")
        self._pending_launch = None

        def _hide():
            self._capture_fg_thumb(wins=wins, sync=True, allow_screen=False)
            pth_toplevels.minimize_window(win)

        def _plain():
            def _work():
                _hide()
                GLib.idle_add(lambda: (self._hide_osk_if_open(), False)[1])
            threading.Thread(target=_work, daemon=True).start()
        live = getattr(self.app, "live_home", None)
        if live is None or live.put_down(_hide, self._hide_osk_if_open, _plain) is not True:
            _plain()

    def _close_target(self, wins):
        """(app, ablak): a legfelső látható ablak, ugyanaz, amelyet az Android-fejléc is mutat."""
        hdr = getattr(self.app, "android_header", None)
        if hdr is not None and hasattr(type(hdr), "front_target"):
            w, pkg = hdr.front_target(wins)
        else:
            w, pkg = pth_toplevels.front_window(wins)[0], ""
        if w is None:
            return None, None
        k, aid, pkg = app_key_for_window(w, android_active_pkg=pkg)
        return (app_place(k, app_id=aid, package=pkg) if k else None), w

    def close_active(self, source="ui"):
        self._close_quick_settings()
        self._cancel_android_splash(reason=f"close:{source}", suppress_mode="close")
        self._pending_launch = None
        self._seen_active_window = False
        self._suppress_win_until = time.monotonic() + 2.0
        wins = self._current_windows()
        fg, w_fg = self._close_target(wins)
        app_key = fg["app_key"] if fg else ((self.state.active_app or {}).get("app_key") or "")
        self._closing = []
        self._set_question(False)
        if fg is not None and w_fg is not None and not app_key.startswith("android:") and not os.environ.get("PTH_TEST"):
            self._close_window(fg, w_fg, wins, reason=f"close:{source}")
            return
        info = self._exit_info_for_fg(fg, app_key=app_key, wins=wins)
        pre_tex = None
        if info["key"] and not os.environ.get("PTH_TEST"):
            pre_tex = pth_app_exit.load_texture_from_path(pth_thumbs.get_thumb_path(info["key"]))
        if app_key:
            pth_thumbs.delete_thumb(app_key)
        if w_fg is not None:
            pth_thumbs.delete_window_thumbs(w_fg, also_plain=False)
        live = self._live_app_keys(wins)
        res = self.state.close_app(app_key=app_key, live_app_keys=live, reason=f"close:{source}")
        dest = res["dest"]
        going_launcher = (dest.get("kind") == "launcher")

        close_pkg = (
            ((fg or {}).get("package") or app_key.split(":", 1)[1])
            if app_key.startswith("android:") else ""
        )
        if app_key.startswith("android:") and not pth_android.valid_package(close_pkg):
            close_pkg = pth_android.read_running_state()[0]
        hdr = getattr(self.app, "android_header", None)
        if close_pkg and hdr is not None and hasattr(hdr, "mark_closed"):
            hdr.mark_closed(close_pkg)
        close_ticket = (
            pth_android.begin_close_app(close_pkg, keep_hidden=True)
            if app_key.startswith("android:") and pth_android.valid_package(close_pkg) else None
        )

        def _covered():
            if getattr(self.app, "android_header", None) is not None:
                if close_pkg:
                    self.app.android_header.hide_immediate(closed_pkg=close_pkg)
                else:
                    self.app.android_header.hide_immediate()
            self._hide_osk_if_open()
            if going_launcher:
                self._apply_launcher_dest(dest)

        if os.environ.get("PTH_TEST"):
            _covered()
            if not going_launcher:
                self._activate_app_dest(dest)
            return

        def _do_close():
            if app_key.startswith("android:"):
                if close_ticket is not None:
                    if not pth_android.is_close_superseded(close_ticket):
                        if going_launcher and not pth_android.is_any_opened_since(close_ticket):
                            pth_toplevels.minimize_all_app_windows()
                        pth_android.close_app(close_pkg, keep_hidden=True, wait=False, ticket=close_ticket)
                else:
                    if going_launcher:
                        pth_toplevels.minimize_all_app_windows()
                    pth_android.close_active()
            elif w_fg is not None:
                pth_toplevels.close_window(w_fg)
            elif fg and fg.get("app_id"):
                pth_toplevels.close_window({"app_id": fg["app_id"]})
            if going_launcher and not app_key.startswith("android:"):
                pth_toplevels.minimize_all_app_windows()

        def _done():
            if going_launcher:
                self._focus_launcher_window()
                if getattr(self.app, "android_header", None) is not None:
                    self.app.android_header.refresh()
            else:
                self._activate_app_dest(dest)

        self._run_with_exit_cover(
            fg,
            app_key=app_key,
            wins=wins,
            action_name=f"close:{source}",
            capture_before=False,
            allow_cached=(pre_tex is not None),
            pre_texture=pre_tex,
            on_covered=_covered,
            hide_fn=_do_close,
            on_done=_done,
        )

    def _close_window(self, fg, win, wins, reason):
        """Linux- vagy Chromium-ablak bezárása: a Kezdőlap csak akkor jön, ha az ablak tényleg eltűnt. Ha az app kérdez vagy
        lassan zárul, minden a helyén marad. Ami a kis vagy félre tett ablak mellett látszik, az a helyén marad, és a
        Kezdőlap sem jön elő."""
        one = bool(self._others_seen(wins, win))

        def _close():
            pth_toplevels.close_window(win)
            left, _asks = pth_close.wait_closed([win], CLOSE_COVER_WAIT_S)
            if not one:
                # A maradó ablak mögül is: ha a kérdés után bezárul, ne egy másik app villanjon elő
                self._minimize_others(left)
            return not left

        def _stay():
            self._suppress_win_until = 0.0
            self._seen_active_window = True
            self._closing = [dict(win)]
            self._set_question(True)
            self._closing_changed(self._current_windows())

        def _done():
            self._window_closed(win, fg["app_key"], wins, reason, not one)

        def _cover():
            self._run_with_exit_cover(
                fg, app_key=fg["app_key"], wins=wins, action_name=reason,
                capture_before=True, allow_cached=False, need_image=True, snapshot=True,
                hide_fn=_close, on_done=_done, on_stay=_stay,
            )

        def _plain():
            def _work():
                gone = _close()
                GLib.idle_add(lambda: ((_done if gone else _stay)(), False)[1])
            threading.Thread(target=_work, daemon=True).start()
        if not one:
            _cover()
            return
        live = getattr(self.app, "live_home", None)
        if live is None or live.vanish(_close, _done, _stay, _plain, one=True) is not True:
            _plain()

    def _set_question(self, on):
        """A billentyűzet kapujának: a kérdés gombjára tett koppintás ne hozza fel a billentyűzetet."""
        if self.question_open != on:
            self.question_open = on
            if hasattr(self.app, "sync_nav_state"):
                self.app.sync_nav_state(notify=False)

    def _minimize_others(self, keep):
        refs = [pth_toplevels.stable_ref(w) for w in keep]
        pth_toplevels.minimize_matching_windows(
            lambda h: not any(pth_toplevels.ref_matches_window(r, h, strict_identifier=False) for r in refs))

    def _window_closed(self, win, app_key, wins, reason, to_home):
        """Az ablak eltűnt: előnézet törlése, és ha nem látszik mellette más, a Kezdőlap."""
        pth_thumbs.delete_thumb(app_key)
        pth_thumbs.delete_window_thumbs(win, also_plain=False)
        if not to_home:                 # az ott maradó ablak az aktív app
            self._hide_osk_if_open()
            self._suppress_win_until = 0.0
            self.on_windows_changed(self._current_windows())
            return
        res = self.state.close_app(app_key=app_key, live_app_keys=self._live_app_keys(wins), reason=reason)
        if getattr(self.app, "android_header", None) is not None:
            self.app.android_header.hide_immediate()
        self._hide_osk_if_open()
        self._apply_launcher_dest(res["dest"])
        if getattr(self.app, "android_header", None) is not None:
            self.app.android_header.refresh()

    def _closing_changed(self, wins):
        """A kérdező vagy lassan záruló ablak sorsa. Igaz, ha épp most zárult be: jön a következő kérdező app,
        vagy ha nincs több, a Kezdőlap. Ha a felhasználó lerakta, többé nem figyeljük."""
        if not self._closing:
            return False
        first = self._closing[0]
        left = pth_close.windows_left(self._closing, wins or ())
        if first in left:
            if any(w.get("minimized") for w in wins if w.get("identifier") and w.get("identifier") == first.get("identifier")):
                self._closing = []
                self._set_question(False)
            return False
        self._closing = left
        self._pending_launch = None
        key = app_key_for_window(first)[0]
        if left:
            pth_thumbs.delete_window_thumbs(first, also_plain=False)
            self._suppress_win_until = 0.0
            threading.Thread(target=pth_toplevels.activate_window, args=(left[0],), daemon=True).start()
            return True
        self._seen_active_window = False
        self._set_question(False)
        self._cancel_exit_cover()
        # Ami mellette látszott, azt a bezárás nem rakta le: olyankor az marad elöl
        self._window_closed(first, key, wins, "close:answered", not pth_toplevels.has_visible_app_window(wins))
        return True

    def show_questions(self, windows):
        """Az Appváltóból bezárt, kérdező appok: az első elöl, a többi sorban mögötte. Az Appváltó a hívóé."""
        if not windows:
            return
        self.activate_from_switcher(windows[0])

        def _front():
            for w in reversed(windows):
                pth_toplevels.activate_window(w)
            self._minimize_others(windows)
            GLib.idle_add(_shown)

        def _shown():
            self._closing = [dict(w) for w in windows]
            self._set_question(True)
            if getattr(self.app, "app_switcher", None) is not None:
                self.app.app_switcher.close(notify_nav=False, immediate=True)
            self._closing_changed(self._current_windows())
            return False

        threading.Thread(target=_front, daemon=True).start()

    def return_home_for(self, app_key, reason="app_back_root"):
        """Külső esemény (pl. Android gyökér-Vissza) után mindig a Kezdőlapra tér vissza."""
        self._cancel_android_splash(reason=reason, suppress_mode="minimize")
        self._pending_launch = None
        self._seen_active_window = False
        self._suppress_win_until = time.monotonic() + 2.0
        wins = self._current_windows()
        fg = self._detect_foreground_app(wins)
        live = self._live_app_keys(wins)
        key = str(app_key or (self.state.active_app or {}).get("app_key") or "").strip()
        res = self.state.app_back_root(app_key=key, live_app_keys=live)

        def _covered():
            if getattr(self.app, "android_header", None) is not None:
                self.app.android_header.hide_immediate()
            self._hide_osk_if_open()
            self._apply_launcher_dest(res["dest"])

        # Ha az Android már bezárta az ablakot, a Kezdőlap látszik: a kilépő takarás ilyenkor az
        # eltűnt appot villantaná vissza egy pillanatra
        gone = not any(
            not w.get("minimized") and not pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title"))
            for w in (wins or ())
        )
        if gone or os.environ.get("PTH_TEST"):
            _covered()
            self._focus_launcher_window()
            return
        self._run_with_exit_cover(
            fg or {"app_key": key, "app_id": ""},
            app_key=key,
            wins=wins,
            action_name=reason,
            need_image=True,        # friss kép nélkül egyetlen váltás, az ikon köztes villanás lenne
            on_covered=_covered,
            hide_fn=pth_toplevels.minimize_all_app_windows,
            on_done=self._focus_launcher_window,
        )

    def return_to_origin_for(self, app_key, reason="app_back_root"):
        """Visszafelé kompatibilis név: mindig a Kezdőlapra tér vissza."""
        self.return_home_for(app_key, reason=reason)

    def handle_edge_back(self):
        """Szélről behúzás a launcher felületén: ha az ujj épp egy csúszkát vagy a kártyasort húzta, az marad."""
        if pth_ds is not None and pth_ds.h_drag_recent():
            self.state._log("back_ignored", reason="h_drag")
            return False
        return self.handle_launcher_back(reason="gesture")

    def handle_launcher_back(self, reason="back"):
        cur = self.app.stack.get_visible_child_name() if hasattr(self.app, "stack") else "home"
        self.state.launcher_page = cur or "home"
        if getattr(self.app, "tiles_mgr", None) and self.app.tiles_mgr.ctx_menu.visible:
            self.app.tiles_mgr.ctx_menu.hide()
            self.state.close_overlay("ctx_menu")
            return True
        dock = getattr(self.app, "dock", None)
        if dock is not None and dock.hide_menu() is True:
            return True
        if getattr(self.app, "vol_popover", None) and self.app.vol_popover.visible:
            self.app.vol_popover.close()
            self.state.close_overlay("vol_popover")
            return True
        if getattr(self.app, "quick_settings", None) and self.app.quick_settings.is_visible():
            if not self.app.quick_settings.go_back():       # előbb a belső lap, csak utána a panel
                self.app.quick_settings.close()
                self.state.close_overlay("quick_settings")
            return True
        if getattr(self.app, "apps_panel", None) and self.app.apps_panel.is_visible():
            self.app.apps_panel.back()          # előbb a hosszú nyomás menüje, csak utána a panel
            self.state._log("back", **{"from": "apps_panel", "to": cur, "reason": reason})
            return True
        if getattr(self.app, "home_panel", None) and self.app.home_panel.is_visible():
            self.app.home_panel.back()          # előbb a részletablak, csak utána az Otthon ablak
            self.state._log("back", **{"from": "home_panel", "to": cur, "reason": reason})
            return True
        if getattr(self.app, "app_switcher", None) and self.app.app_switcher.is_visible():
            self.app.app_switcher.close()
            self.state.close_overlay("app_switcher")
            return True

        board = getattr(self.app, "home_board", None)
        if board is not None and board.close_window():
            self.state._log("back", **{"from": "widget_window", "to": cur, "reason": reason})
            return True
        if board is not None and board.arranging:
            board.finish()
            self.state._log("back", **{"from": "arrange", "to": cur, "reason": reason})
            return True

        sf = getattr(self.app, "settings_frame", None)
        can_pop = False
        if cur == "settings" and sf is not None:
            cat = sf.cats.get(sf.current)
            impl = cat.get("impl") if cat else None
            if impl is not None and hasattr(impl, "dismiss_modal") and impl.dismiss_modal():
                return True
            if cat and cat["nav"].current() != cat["nav"].root:
                can_pop = True
        fr_step = getattr(getattr(self.app, "first_run", None), "step_idx", 0)
        res = self.state.launcher_back(settings_can_pop=can_pop, first_run_step=fr_step, reason=reason)
        act = res.get("action")
        if act == "stop_clean":
            if sf is not None:
                sf.stop_clean_lock()
        elif act == "first_run_prev":
            self.app.first_run._go(-1)
        elif act == "settings_back":
            if sf is not None:
                sf.back()
        elif act == "show_page":
            self._apply_launcher_dest(res["dest"])
        elif act == "noop_home":
            if getattr(self.app, "alarm_on", False):
                self.app._alarm_stop()
        self.persist_state()
        return True

    def on_windows_changed(self, wins):
        """A közös Wayland toplevel-figyelő visszahívása: szinkronizálja az aktív appot."""
        if self.is_first_run():
            # Az első indítási varázslót semmilyen idegen ablak nyitása vagy bezárása nem szakíthatja meg
            self._seen_active_window = False
            self._pending_launch = None
            self.state.active_app = None
            return
        splash = getattr(self.app, "android_splash", None)
        if (
            splash is not None
            and splash.is_active()
            and splash.sm.mode in ("fs_enter", "fs_exit")
            and not any(
                pth_toplevels.is_android_app_id(w.get("app_id")) and not w.get("minimized")
                for w in (wins or ())
            )
        ):
            splash.cancel()
        # Megszakított / háttérbe küldött indítások kordában tartása (ne ugorjanak elő)
        if self._suppressed_launches and not os.environ.get("PTH_TEST"):
            for w in (wins or ()):
                if w.get("minimized"):
                    continue
                act = self.match_suppressed_window(w)
                if act == "close":
                    threading.Thread(
                        target=lambda ww=dict(w): pth_toplevels.close_window(ww),
                        daemon=True,
                    ).start()
                elif act == "minimize":
                    threading.Thread(
                        target=lambda ww=dict(w): pth_toplevels.minimize_window(ww),
                        daemon=True,
                    ).start()
        sw = getattr(self.app, "app_switcher", None)
        if sw is not None and sw.is_visible() and hasattr(sw, "note_windows"):
            sw.note_windows(wins)
        if self._closing_changed(wins):
            self.persist_state()
            return
        if time.monotonic() < self._suppress_win_until:
            return
        fg = self._detect_foreground_app(wins)
        prev_app = self.state.active_app
        switcher_open = bool(
            (sw is not None and sw.is_visible())
            or self.state.switcher_open
            or self.state.overlay == "app_switcher"
        )
        if fg is not None:
            if self.match_suppressed_window(
                next((w for w in (wins or ()) if w.get("app_id") == fg.get("app_id") and not w.get("minimized")), fg)
            ):
                # Elnyomott indítás jelent meg: ne írjuk felül az aktív appot
                self.persist_state()
                return
            if self._pending_launch is not None:
                ts = self._pending_launch[0]
                if time.monotonic() - ts > 12.0:
                    self._pending_launch = None
                elif fg.get("app_key"):
                    self._pending_launch = None
            self._seen_active_window = True
            self.state.active_app = fg
            live = getattr(self.app, "live_home", None)
            if live is not None:        # az app változik: a korábbi képe már nem friss
                top = str((pth_toplevels.front_window(wins)[0] or {}).get("identifier") or "")
                # A sávról váltva az elhagyott app még elöl van, amikor a képe már el van téve: csak az avul el, aki most jött elő
                if top != getattr(self, "_top_ident", "") or not getattr(getattr(self.app, "dock", None), "on", False):
                    live.pics.take(top, None)
                self._top_ident = top
            # Az app már megjelent és takar: alatta némán váltsunk Kezdőlapra (nincs villanás).
            if not switcher_open and self.state.launcher_page != "home":
                self.commit_home_underneath(reason="app_covered")
        elif prev_app is not None and self._seen_active_window:
            prev_key = prev_app.get("app_key") or ""
            live_keys = self._live_app_keys(wins)
            # Lerakott (minimalizált) ablak nem tűnt el: pl. külső lerakásnál háttérbe kerül.
            if prev_key and prev_key in live_keys:
                self.persist_state()
                return
            if switcher_open:
                # Nyitott Appváltó mellett valóban eltűnt az app: ne zárjuk be az Appváltót,
                # alatta álljunk Kezdőlapra és frissítsük a kártyákat.
                self._seen_active_window = False
                self._pending_launch = None
                self.state.active_app = None
                self.commit_home_underneath(reason="win_vanished_switcher")
                if getattr(self.app, "android_header", None) is not None:
                    self.app.android_header.hide_immediate()
                if sw is not None and sw.is_visible() and hasattr(sw, "_populate"):
                    sw._populate(wins_snapshot=wins)
                self.persist_state()
                return
            # Ha a splash éppen egy indítást vár (pl. előző app zárult be közben), ne szakítsuk meg
            if splash is not None and hasattr(splash, "is_loading") and splash.is_loading():
                meta = splash.loading_entry() if hasattr(splash, "loading_entry") else None
                if isinstance(meta, dict) and meta.get("app_key") and meta.get("app_key") != prev_key:
                    self.persist_state()
                    return
            # Az app külsőleg (pl. saját menüből / Ctrl+Q / összeomlás) bezárult: mindig Kezdőlap
            self._seen_active_window = False
            self._pending_launch = None
            self._cancel_android_splash(reason="win_vanished")
            self._cancel_exit_cover()
            res = self.state.close_app(
                app_key=prev_key,
                live_app_keys=live_keys,
                reason="win_vanished",
            )
            if prev_key.startswith("android:"):
                _pkg = prev_key.split(":", 1)[1]
                threading.Thread(
                    target=pth_android.log_vanished_diagnostics,
                    args=(_pkg,),
                    daemon=True,
                ).start()
            if getattr(self.app, "android_header", None) is not None:
                self.app.android_header.hide_immediate()
            self._apply_launcher_dest(res["dest"])
        self.persist_state()
