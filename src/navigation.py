#!/usr/bin/env python3
"""Pi5 Touch Home – központi navigációs vezérlő (tablet-szerű navigáció és origin-kezelés).

A tiszta állapotgép (`NavigationState`) GTK és Wayland nélkül is importálható és
egységtesztelhető. A futó launcherben a `NavigationController` köti össze a GTK4
felülettel, a Wayland toplevel műveletekkel és az Android/Waydroid kezelővel.

Szabályok (docs/DESIGN.md):
  - Ház gomb: mindig Kezdőlap (minden app lerakva, overlay bezárva, OSK le).
  - Vissza: launcher-oldalon egy szinttel vissza (overlay -> Beállítások aloldal ->
    szülő oldal -> Kezdőlap). Appban az app kapja meg; ha a gyökerén van és háttérbe
    kerül, az ORIGIN-re jutunk vissza.
  - Lerakás (_) és Bezárás (X): vissza az ORIGIN-re.
      * Összes appból indított app -> Összes app ugyanazzal a görgetési pozícióval.
      * Kezdőlapról / dokkból -> Kezdőlap.
      * Appváltóból aktivált app -> ahol az Appváltó megnyitása előtt voltunk.
  - Ha az origin már nem létezik vagy értelmetlen -> Kezdőlap a tartalék.
  - Több nyitott app: lerakás / bezárás után más háttérapp nem ugorhat elő magától.
"""
import copy
import json
import os
import tempfile
import threading
import time

import android as pth_android
import app_exit as pth_app_exit
import event_log as pth_event_log
import toplevels as pth_toplevels
import window_thumbs as pth_thumbs

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib  # noqa: E402
except Exception:  # pragma: no cover - unit tesztek GTK nélkül
    GLib = None


ORIGIN_PAGES = ("home", "apps", "settings")
TRANSIENT_PAGES = ("clean", "ask", "first_run")


def home_place():
    return {"kind": "launcher", "page": "home", "path": "", "scroll_y": 0.0}


def launcher_place(page, path="", scroll_y=0.0):
    p = str(page or "home")
    if p not in ORIGIN_PAGES:
        return home_place()
    return {
        "kind": "launcher",
        "page": p,
        "path": str(path or "") if p == "settings" else "",
        "scroll_y": max(0.0, float(scroll_y or 0.0)) if p == "apps" else 0.0,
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
    if p == "apps" and place.get("scroll_y"):
        return f"apps@{int(round(place['scroll_y']))}"
    return str(p)


def controller_state_path():
    rdir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid() if hasattr(os, 'getuid') else 1000}"
    return os.path.join(rdir, "pi5-touch-home", "nav-controller.json")


class NavigationState:
    """Tiszta, GTK- és Wayland-független navigációs állapotgép."""

    def __init__(self, logger=None):
        self.launcher_page = "home"
        self.settings_path = ""
        self.apps_scroll_y = 0.0
        self.nav_stack = []
        self.active_app = None
        self.app_origins = {}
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
                scroll_y=self.apps_scroll_y if self.launcher_page == "apps" else 0.0,
            )
        return home_place()

    def current_place(self):
        if self.active_app is not None:
            return copy.deepcopy(self.active_app)
        return self.snapshot_launcher_place()

    def set_apps_scroll(self, scroll_y):
        try:
            self.apps_scroll_y = max(0.0, float(scroll_y))
        except (TypeError, ValueError):
            self.apps_scroll_y = 0.0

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
                "dest": {"kind": "launcher", "page": "first_run", "path": "", "scroll_y": 0.0},
                "minimize_all": False,
                "hide_osk": False,
                "preserve_scroll": False,
                "blocked": True,
            }
        prev = self.current_place()
        self.nav_stack.clear()
        self.active_app = None
        self.switcher_open = False
        self.pre_switcher_place = None
        self.overlay = None
        self.launcher_page = "home"
        self.apps_scroll_y = 0.0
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
            "preserve_scroll": False,
        }

    def open_page(self, page, path="", push=True, reason="ui", preserve_scroll=False, scroll_y=None):
        prev = self.current_place()
        cur_p = self.launcher_page
        self.switcher_open = False
        self.pre_switcher_place = None
        self.overlay = None
        self.active_app = None

        if page == "home":
            self.nav_stack.clear()
            self.apps_scroll_y = 0.0
        elif push and cur_p and cur_p != page and cur_p not in TRANSIENT_PAGES:
            snap = self.snapshot_launcher_place()
            if not self.nav_stack or self.nav_stack[-1].get("page") != cur_p:
                self.nav_stack.append(snap)

        self.launcher_page = str(page or "home")
        if self.launcher_page == "settings" and path is not None:
            if path:
                self.settings_path = str(path).strip("/")
        elif self.launcher_page == "apps":
            if scroll_y is not None:
                self.set_apps_scroll(scroll_y)
            elif not preserve_scroll:
                self.apps_scroll_y = 0.0

        dest = self.snapshot_launcher_place() if self.launcher_page in ORIGIN_PAGES else {
            "kind": "launcher", "page": self.launcher_page, "path": "", "scroll_y": 0.0
        }
        self._log(
            "transition",
            **{
                "from": place_label(prev),
                "to": place_label(dest),
                "reason": reason,
                "preserve_scroll": bool(preserve_scroll),
            },
        )
        return {
            "dest": dest,
            "preserve_scroll": bool(preserve_scroll),
            "scroll_y": self.apps_scroll_y if self.launcher_page == "apps" else 0.0,
        }

    def _would_cycle(self, app_key, cand_origin):
        """Igaz, ha app_key -> cand_origin origin-lánc ciklust zárna be."""
        if not isinstance(cand_origin, dict) or cand_origin.get("kind") != "app":
            return False
        seen = {app_key}
        cur = cand_origin
        while isinstance(cur, dict) and cur.get("kind") == "app":
            k = cur.get("app_key")
            if not k or k in seen:
                return True
            seen.add(k)
            cur = self.app_origins.get(k)
        return False

    def launch_app(self, app_key, app_id="", package="", source="ui", scroll_y=None, origin_override=None):
        """Rögzíti egy app elindítását vagy előtérbe hozását és annak originjét.

        A `launcher_page` szándékosan NEM vált 'home'-ra, így az Összes appból indított
        app alatt megmarad az Összes app oldal és görgetési pozíciója.
        """
        app_key = str(app_key or "").strip()
        if not app_key:
            return {"origin": home_place(), "app": None}
        prev = self.current_place()

        if scroll_y is not None and self.launcher_page == "apps":
            self.set_apps_scroll(scroll_y)

        if origin_override is not None:
            origin = copy.deepcopy(origin_override)
        elif source == "switcher":
            cand = copy.deepcopy(self.pre_switcher_place)
            if isinstance(cand, dict) and cand.get("kind") == "app":
                if cand.get("app_key") == app_key:
                    origin = copy.deepcopy(self.app_origins.get(app_key) or home_place())
                elif self._would_cycle(app_key, cand):
                    # Ciklus helyett örököljük a nem-ciklikus origint vagy Kezdőlapot
                    parent = self.app_origins.get(cand.get("app_key"))
                    if isinstance(parent, dict) and not self._would_cycle(app_key, parent):
                        origin = copy.deepcopy(parent)
                    else:
                        origin = home_place()
                else:
                    origin = cand
            elif isinstance(cand, dict) and cand.get("kind") == "launcher" and cand.get("page") in ORIGIN_PAGES:
                origin = cand
            else:
                origin = home_place()
            self.switcher_open = False
            self.pre_switcher_place = None
        elif source == "home":
            origin = home_place()
        elif source == "apps":
            origin = launcher_place("apps", scroll_y=self.apps_scroll_y)
        else:
            origin = self.snapshot_launcher_place()

        self.app_origins[app_key] = origin
        self.active_app = app_place(app_key, app_id=app_id, package=package)
        self.overlay = None
        self._log(
            "launch",
            **{
                "from": place_label(prev),
                "to": place_label(self.active_app),
                "origin": place_label(origin),
                "source": source,
                "app_key": app_key,
                "pkg": package or "",
            },
        )
        return {"origin": origin, "app": copy.deepcopy(self.active_app)}

    def resolve_origin(self, app_key, live_app_keys=()):
        """Feloldja egy app érvényes visszatérési célját; érvénytelen esetén Kezdőlap."""
        app_key = str(app_key or "").strip()
        raw = self.app_origins.get(app_key)
        if not isinstance(raw, dict):
            return home_place()
        kind = raw.get("kind")
        if kind == "launcher":
            page = raw.get("page")
            if page in ORIGIN_PAGES:
                return copy.deepcopy(raw)
            return home_place()
        if kind == "app":
            okey = str(raw.get("app_key") or "").strip()
            live = {str(k) for k in (live_app_keys or ())}
            if not okey or okey == app_key or okey not in live:
                return home_place()
            return copy.deepcopy(raw)
        return home_place()

    def minimize_app(self, app_key=None, live_app_keys=(), reason="minimize"):
        """Aktuális app lerakása: visszatér az érvényes originre.

        Ha az origin launcher oldal, `minimize_all=True`, így a háttérben lévő többi app
        nem ugorhat elő magától.
        """
        key = str(app_key or (self.active_app or {}).get("app_key") or "").strip()
        prev = self.current_place()
        dest = self.resolve_origin(key, live_app_keys=live_app_keys)
        if key:
            self.app_origins.pop(key, None)

        if dest.get("kind") == "app":
            self.active_app = copy.deepcopy(dest)
            self._log(
                "transition",
                **{
                    "from": place_label(prev),
                    "to": place_label(dest),
                    "origin": place_label(dest),
                    "reason": reason,
                },
            )
            return {
                "dest": dest,
                "minimize_all": False,
                "minimize_only": key,
                "activate_app": copy.deepcopy(dest),
                "preserve_scroll": False,
            }

        self.active_app = None
        self.switcher_open = False
        self.overlay = None
        self.launcher_page = dest.get("page", "home")
        if self.launcher_page == "apps":
            self.set_apps_scroll(dest.get("scroll_y", self.apps_scroll_y))
        elif self.launcher_page == "settings" and dest.get("path"):
            self.settings_path = dest["path"]
        self._log(
            "transition",
            **{
                "from": place_label(prev),
                "to": place_label(dest),
                "origin": place_label(dest),
                "reason": reason,
                "scroll_y": self.apps_scroll_y if self.launcher_page == "apps" else 0.0,
            },
        )
        return {
            "dest": dest,
            "minimize_all": True,
            "minimize_only": None,
            "activate_app": None,
            "preserve_scroll": self.launcher_page == "apps",
            "scroll_y": self.apps_scroll_y if self.launcher_page == "apps" else 0.0,
        }

    def close_app(self, app_key=None, live_app_keys=(), reason="close"):
        """Aktuális app bezárása: csak ezt zárja be, majd visszatér az érvényes originre."""
        key = str(app_key or (self.active_app or {}).get("app_key") or "").strip()
        prev = self.current_place()
        remaining = [k for k in (live_app_keys or ()) if str(k) != key]
        dest = self.resolve_origin(key, live_app_keys=remaining)
        if key:
            self.app_origins.pop(key, None)
            # Más appok originjei, amelyek erre a bezárt appra mutattak, érvénytelenné válnak
            for other_k, orig in list(self.app_origins.items()):
                if isinstance(orig, dict) and orig.get("kind") == "app" and orig.get("app_key") == key:
                    self.app_origins[other_k] = home_place()

        if dest.get("kind") == "app":
            self.active_app = copy.deepcopy(dest)
            self._log(
                "transition",
                **{
                    "from": place_label(prev),
                    "to": place_label(dest),
                    "origin": place_label(dest),
                    "reason": reason,
                    "closed": key,
                },
            )
            return {
                "dest": dest,
                "close_target": key,
                "minimize_all": False,
                "activate_app": copy.deepcopy(dest),
                "preserve_scroll": False,
            }

        self.active_app = None
        self.switcher_open = False
        self.overlay = None
        self.launcher_page = dest.get("page", "home")
        if self.launcher_page == "apps":
            self.set_apps_scroll(dest.get("scroll_y", self.apps_scroll_y))
        elif self.launcher_page == "settings" and dest.get("path"):
            self.settings_path = dest["path"]
        self._log(
            "transition",
            **{
                "from": place_label(prev),
                "to": place_label(dest),
                "origin": place_label(dest),
                "reason": reason,
                "closed": key,
                "scroll_y": self.apps_scroll_y if self.launcher_page == "apps" else 0.0,
            },
        )
        return {
            "dest": dest,
            "close_target": key,
            "minimize_all": True,
            "activate_app": None,
            "preserve_scroll": self.launcher_page == "apps",
            "scroll_y": self.apps_scroll_y if self.launcher_page == "apps" else 0.0,
        }

    def app_back_root(self, app_key=None, live_app_keys=()):
        """Ha az app a gyökerén Vissza-t kapott és háttérbe lépett -> origin."""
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
            if self.launcher_page == "apps":
                self.set_apps_scroll(target.get("scroll_y", self.apps_scroll_y))
            elif self.launcher_page == "settings":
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
                "preserve_scroll": self.launcher_page == "apps",
            }
        self._log("back", **{"from": "home", "to": "home", "reason": reason})
        return {"action": "noop_home"}

    def to_dict(self):
        return {
            "launcher_page": self.launcher_page,
            "settings_path": self.settings_path,
            "apps_scroll_y": round(self.apps_scroll_y, 1),
            "active_app": self.active_app,
            "switcher_open": self.switcher_open,
            "pre_switcher_place": self.pre_switcher_place,
            "app_origins": self.app_origins,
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
        self._last_persisted_payload = None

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
        fixed = pth_android.is_fixed_window()
        open_pkgs = pth_android.get_open_packages()
        open_set = set(open_pkgs)
        for w in wins or ():
            if pth_toplevels.is_ignored_window(w.get("app_id"), w.get("title")):
                continue
            aid = str(w.get("app_id") or "").strip()
            if fixed and pth_toplevels.is_android_app_id(aid):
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

    def _apply_launcher_dest(self, dest, preserve_scroll=False):
        page = dest.get("page", "home")
        if page == "settings":
            path = dest.get("path") or ""
            self.app._show_raw("settings", push=False, preserve_scroll=False)
            if path and getattr(self.app, "settings_frame", None) is not None:
                self.app.settings_frame.open(path, animate=False)
        elif page == "apps":
            sy = dest.get("scroll_y", self.state.apps_scroll_y)
            self.app._show_raw("apps", push=False, preserve_scroll=bool(preserve_scroll), scroll_y=sy)
        else:
            self.app._show_raw(page, push=False, preserve_scroll=False)
        self._focus_launcher_window()
        self.persist_state()

    def _cancel_android_splash(self):
        ev = getattr(self.app, "_android_launch_cancel", None)
        if ev is not None:
            ev.set()
        splash = getattr(self.app, "android_splash", None)
        if splash is not None:
            splash.cancel()

    def _cancel_exit_cover(self):
        self._exit_seq = getattr(self, "_exit_seq", 0) + 1
        exit_cover = getattr(self.app, "app_exit", None)
        if exit_cover is not None:
            exit_cover.cancel()

    def _activate_app_dest(self, dest):
        app_key = str(dest.get("app_key") or "")
        pkg = str(dest.get("package") or "")
        aid = str(dest.get("app_id") or "")
        if app_key.startswith("android:") and pth_android.is_fixed_window() and hasattr(self.app, "launch_android_app"):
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

    # ---- nyilvános hívási pontok ----
    def _capture_fg_thumb(self, wins=None, sync=False):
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
            k = pth_thumbs.thumb_key(aid)
            if k:
                pth_thumbs.record_mru(k)
                if sync:
                    return pth_thumbs.capture_window(k, app_id=aid, is_active=True) or ""
                pth_thumbs.capture_window_async(k, app_id=aid, is_active=True)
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
        has_hdr = bool(is_andr and pth_android.is_fixed_window())
        full_cov = bool((w or {}).get("fullscreen", False))
        title = str((w or {}).get("title") or "").strip()
        return {
            "key": k, "app_id": aid, "pkg": pkg, "title": title,
            "has_header": has_hdr, "full_cover": full_cov,
        }

    def _run_with_exit_cover(self, fg, app_key="", wins=None, action_name="exit",
                             capture_before=True, allow_cached=True, pre_texture=None,
                             on_covered=None, hide_fn=None, on_done=None):
        """Egyetlen atomi, animált kilépési folyamat: takarás -> fejléc/ablak elrejtés -> zsugorodó/halványuló eltűnés."""
        exit_cover = getattr(self.app, "app_exit", None)
        use_cover = (
            fg is not None
            and exit_cover is not None
            and getattr(exit_cover, "_layer_mode", False)
            and not os.environ.get("PTH_TEST")
            and GLib is not None
        )
        if not use_cover:
            if callable(on_covered):
                on_covered()
            if callable(hide_fn):
                def _plain():
                    try:
                        if capture_before:
                            self._capture_fg_thumb(wins=wins, sync=True)
                        hide_fn()
                    except Exception as e:
                        pth_event_log.log_event("nav", "bg_error", "navigation", ok=False, fn="_plain", err=str(e))
                    finally:
                        if callable(on_done) and GLib is not None:
                            GLib.idle_add(lambda: (on_done(), False)[1])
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

        def _present_cover(cap_path=""):
            if seq != getattr(self, "_exit_seq", 0):
                return
            pv_path = cap_path or (pth_thumbs.get_thumb_path(info["key"]) if (allow_cached and info["key"]) else "")

            def _after_commit(egen):
                if callable(on_covered):
                    on_covered()
                if callable(hide_fn):
                    def _bg_hide():
                        try:
                            hide_fn()
                        except Exception as e:
                            pth_event_log.log_event("nav", "bg_error", "navigation", ok=False, fn="_bg_hide", err=str(e))
                        finally:
                            GLib.idle_add(lambda: (
                                on_done() if callable(on_done) else None,
                                exit_cover.reveal(egen),
                                False,
                            )[2])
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
                texture=pre_texture,
                preview_path=pv_path,
                has_header=info["has_header"],
                full_cover=info["full_cover"],
                action=action_name,
                on_committed=_after_commit,
            )

        if capture_before:
            def _bg_cap():
                cap = ""
                try:
                    cap = self._capture_fg_thumb(wins=wins, sync=True)
                except Exception as e:
                    pth_event_log.log_event("nav", "bg_error", "navigation", ok=False, fn="_bg_cap", err=str(e))
                    cap = ""
                finally:
                    GLib.idle_add(lambda: (_present_cover(cap), False)[1])
            threading.Thread(target=_bg_cap, daemon=True).start()
        else:
            _present_cover("")

    def is_first_run(self):
        """Igaz, ha jelenleg az első indítási varázsló aktív."""
        if self.state.launcher_page == "first_run":
            return True
        stack = getattr(self.app, "stack", None)
        return stack is not None and stack.get_visible_child_name() == "first_run"

    def go_home(self, reason="home_btn", minimize_windows=True):
        if self.is_first_run():
            self.state._log("home_blocked", reason=reason, page="first_run")
            return
        self._cancel_android_splash()
        self._pending_launch = None
        self._seen_active_window = False
        self._suppress_win_until = time.monotonic() + 2.0
        wins = self._current_windows() if (minimize_windows and not os.environ.get("PTH_TEST")) else None
        fg = self._detect_foreground_app(wins) if wins is not None else None
        self.state.go_home(reason=reason)
        if not minimize_windows or os.environ.get("PTH_TEST"):
            if getattr(self.app, "android_header", None) is not None:
                self.app.android_header.hide_immediate()
            self.app._show_raw("home", push=False, preserve_scroll=False)
            self._capture_fg_thumb()
            self._focus_launcher_window()
            self.persist_state()
            return

        def _covered():
            if getattr(self.app, "android_header", None) is not None:
                self.app.android_header.hide_immediate()
            self.app._show_raw("home", push=False, preserve_scroll=False)

        self._run_with_exit_cover(
            fg,
            app_key=(fg or {}).get("app_key") or "",
            wins=wins,
            action_name=f"home:{reason}",
            capture_before=True,
            on_covered=_covered,
            hide_fn=pth_toplevels.minimize_all_app_windows,
            on_done=self._focus_launcher_window,
        )
        self.persist_state()

    def show_page(self, page, path="", push=True, reason="ui", preserve_scroll=False, scroll_y=None):
        if page == "home" and push:
            self.state.open_page("home", push=False, reason=reason, preserve_scroll=False)
            self.app._show_raw("home", push=False, preserve_scroll=False)
            self.persist_state()
            return
        if self.state.launcher_page == "apps" and getattr(self.app, "apps_page", None) is not None:
            self.state.set_apps_scroll(self.app.apps_page.get_scroll_y())
        res = self.state.open_page(
            page, path=path, push=push, reason=reason,
            preserve_scroll=preserve_scroll, scroll_y=scroll_y,
        )
        self.app._show_raw(
            page,
            push=False,
            preserve_scroll=res["preserve_scroll"],
            scroll_y=res["scroll_y"],
        )
        self.persist_state()

    def open_settings(self, path, reason="ui"):
        if self.state.launcher_page == "apps" and getattr(self.app, "apps_page", None) is not None:
            self.state.set_apps_scroll(self.app.apps_page.get_scroll_y())
        self.state.open_page("settings", path=path, push=True, reason=reason)
        self.app._show_raw("settings", push=False)
        if path and getattr(self.app, "settings_frame", None) is not None:
            self.app.settings_frame.open(path, animate=False)
        self.persist_state()

    def note_app_launch(self, app_key, app_id="", package="", source="ui", scroll_y=None):
        self._cancel_exit_cover()
        self._capture_fg_thumb()
        k = pth_thumbs.thumb_key(app_id, package)
        if k:
            pth_thumbs.record_mru(k)
        if scroll_y is None and self.state.launcher_page == "apps" and getattr(self.app, "apps_page", None) is not None:
            scroll_y = self.app.apps_page.get_scroll_y()
        self.state.launch_app(
            app_key, app_id=app_id, package=package, source=source, scroll_y=scroll_y,
        )
        self._pending_launch = (
            time.monotonic(),
            app_key,
            copy.deepcopy(self.state.app_origins.get(app_key)),
        )
        self._seen_active_window = False
        self._suppress_win_until = 0.0
        self.persist_state()

    def open_switcher_with_cover(self):
        """Appváltó megnyitása: előtér-appnál közös kilépési takarással és animációval."""
        if self.is_first_run():
            return
        self._cancel_android_splash()
        if getattr(self.app, "app_switcher", None) is None:
            return
        if self.state.launcher_page == "apps" and getattr(self.app, "apps_page", None) is not None:
            self.state.set_apps_scroll(self.app.apps_page.get_scroll_y())
        wins = self._current_windows() if not os.environ.get("PTH_TEST") else None
        fg = self._detect_foreground_app(wins) if wins is not None else self._detect_foreground_app()
        if fg is None or os.environ.get("PTH_TEST"):
            self.app.app_switcher.open(wins_snapshot=wins)
            return
        self._suppress_win_until = time.monotonic() + 2.0
        self.state.open_overlay("app_switcher", active_app_override=fg)
        self.persist_state()

        def _covered():
            if getattr(self.app, "android_header", None) is not None:
                self.app.android_header.hide_immediate()
            self.app.app_switcher.open(wins_snapshot=wins, notify_nav=False)

        self._run_with_exit_cover(
            fg,
            app_key=fg.get("app_key") or "",
            wins=wins,
            action_name="app_switcher",
            capture_before=True,
            on_covered=_covered,
            hide_fn=pth_toplevels.minimize_all_app_windows,
        )

    def on_switcher_open(self):
        if self.is_first_run():
            return
        self._cancel_android_splash()
        if self.state.launcher_page == "apps" and getattr(self.app, "apps_page", None) is not None:
            self.state.set_apps_scroll(self.app.apps_page.get_scroll_y())
        fg = self._detect_foreground_app()
        override = fg if fg is not None else self.state.snapshot_launcher_place()
        self.state.open_overlay("app_switcher", active_app_override=override)
        self.persist_state()

    def on_switcher_close(self):
        self._cancel_exit_cover()
        self.state.close_overlay("app_switcher")
        self.persist_state()

    def activate_from_switcher(self, entry):
        self._cancel_exit_cover()
        pkg = str(entry.get("android_pkg") or "").strip()
        aid = str(entry.get("real_app_id") or entry.get("app_id") or "").strip()
        if pkg:
            app_key = make_app_key("android", pkg)
        else:
            app_key = make_app_key("win", aid)
        self.state.launch_app(app_key, app_id=aid, package=pkg, source="switcher")
        self._pending_launch = (
            time.monotonic(),
            app_key,
            copy.deepcopy(self.state.app_origins.get(app_key)),
        )
        self._seen_active_window = False
        self._suppress_win_until = 0.0
        self.persist_state()

    def minimize_active(self, source="ui"):
        self._cancel_android_splash()
        self._pending_launch = None
        self._seen_active_window = False
        self._suppress_win_until = time.monotonic() + 2.0
        wins = self._current_windows()
        fg = self._detect_foreground_app(wins)
        app_key = fg["app_key"] if fg else ((self.state.active_app or {}).get("app_key") or "")
        live = self._live_app_keys(wins)
        res = self.state.minimize_app(app_key=app_key, live_app_keys=live, reason=f"minimize:{source}")
        if hasattr(self.app, "m") and hasattr(self.app.m, "set_osk_visible"):
            self.app.m.set_osk_visible(False)

        if res["dest"]["kind"] == "launcher":
            def _covered():
                if getattr(self.app, "android_header", None) is not None:
                    self.app.android_header.hide_immediate()
                self._apply_launcher_dest(res["dest"], preserve_scroll=res["preserve_scroll"])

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
                    if getattr(self.app, "android_header", None) is not None else None
                ),
                hide_fn=_hide_fg,
                on_done=lambda: self._activate_app_dest(res["dest"]),
            )

    def close_active(self, source="ui"):
        self._cancel_android_splash()
        self._pending_launch = None
        self._seen_active_window = False
        self._suppress_win_until = time.monotonic() + 2.0
        wins = self._current_windows()
        fg = self._detect_foreground_app(wins)
        app_key = fg["app_key"] if fg else ((self.state.active_app or {}).get("app_key") or "")
        info = self._exit_info_for_fg(fg, app_key=app_key, wins=wins)
        pre_tex = None
        if info["key"] and not os.environ.get("PTH_TEST"):
            pre_tex = pth_app_exit.load_texture_from_path(pth_thumbs.get_thumb_path(info["key"]))
        if app_key:
            pth_thumbs.delete_thumb(app_key)
        live = self._live_app_keys(wins)
        res = self.state.close_app(app_key=app_key, live_app_keys=live, reason=f"close:{source}")
        dest = res["dest"]
        going_launcher = (dest.get("kind") == "launcher")

        def _covered():
            if getattr(self.app, "android_header", None) is not None:
                self.app.android_header.hide_immediate()
            if going_launcher:
                self._apply_launcher_dest(dest, preserve_scroll=res["preserve_scroll"])

        if os.environ.get("PTH_TEST"):
            _covered()
            if not going_launcher:
                self._activate_app_dest(dest)
            return

        def _do_close():
            if app_key.startswith("android:"):
                pkg = (fg or {}).get("package") or app_key.split(":", 1)[1]
                if pth_android.valid_package(pkg):
                    pth_android.close_app(pkg, keep_hidden=True)
                else:
                    pth_android.close_active()
            elif fg and fg.get("app_id"):
                pth_toplevels.close_window({"app_id": fg["app_id"]})
            if going_launcher:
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

    def return_to_origin_for(self, app_key, reason="app_back_root"):
        """Külső esemény (pl. Android gyökér-Vissza) után visszatér az app originjére."""
        self._cancel_android_splash()
        self._pending_launch = None
        self._seen_active_window = False
        self._suppress_win_until = time.monotonic() + 2.0
        wins = self._current_windows()
        fg = self._detect_foreground_app(wins)
        live = self._live_app_keys(wins)
        key = str(app_key or (self.state.active_app or {}).get("app_key") or "").strip()
        res = self.state.app_back_root(app_key=key, live_app_keys=live)

        if res["dest"]["kind"] == "launcher":
            def _covered():
                if getattr(self.app, "android_header", None) is not None:
                    self.app.android_header.hide_immediate()
                self._apply_launcher_dest(res["dest"], preserve_scroll=res["preserve_scroll"])

            if os.environ.get("PTH_TEST"):
                _covered()
                return
            self._run_with_exit_cover(
                fg or {"app_key": key, "app_id": ""},
                app_key=key,
                wins=wins,
                action_name=reason,
                capture_before=False,
                allow_cached=True,
                on_covered=_covered,
                hide_fn=pth_toplevels.minimize_all_app_windows,
                on_done=self._focus_launcher_window,
            )
        else:
            if getattr(self.app, "android_header", None) is not None:
                self.app.android_header.hide_immediate()
            self._activate_app_dest(res["dest"])

    def handle_launcher_back(self, reason="back"):
        cur = self.app.stack.get_visible_child_name() if hasattr(self.app, "stack") else "home"
        self.state.launcher_page = cur or "home"
        if getattr(self.app, "tiles_mgr", None) and self.app.tiles_mgr.ctx_menu.visible:
            self.app.tiles_mgr.ctx_menu.hide()
            self.state.close_overlay("ctx_menu")
            return True
        if getattr(self.app, "power_menu", None) and self.app.power_menu.visible:
            self.app.power_menu.hide()
            self.state.close_overlay("power_menu")
            return True
        if getattr(self.app, "vol_popover", None) and self.app.vol_popover.visible:
            self.app.vol_popover.close()
            self.state.close_overlay("vol_popover")
            return True
        if getattr(self.app, "quick_settings", None) and self.app.quick_settings.is_visible():
            self.app.quick_settings.close()
            self.state.close_overlay("quick_settings")
            return True
        if getattr(self.app, "app_switcher", None) and self.app.app_switcher.is_visible():
            self.app.app_switcher.close()
            self.state.close_overlay("app_switcher")
            return True

        sf = getattr(self.app, "settings_frame", None)
        can_pop = False
        if cur == "settings" and sf is not None:
            cat = sf.cats.get(sf.current)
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
            self._apply_launcher_dest(res["dest"], preserve_scroll=res.get("preserve_scroll", False))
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
        if time.monotonic() < self._suppress_win_until:
            return
        fg = self._detect_foreground_app(wins)
        prev_app = self.state.active_app
        if fg is not None:
            fg_key = fg.get("app_key") or ""
            if self._pending_launch is not None:
                ts, p_key, p_orig = self._pending_launch
                if time.monotonic() - ts > 12.0:
                    self._pending_launch = None
                elif fg_key:
                    same_kind = (
                        (fg_key.startswith("android:") and str(p_key).startswith("android:"))
                        or (fg_key.startswith("win:") and str(p_key).startswith("win:"))
                    )
                    if fg_key == p_key:
                        self._pending_launch = None
                    elif same_kind:
                        if fg_key not in self.state.app_origins and isinstance(p_orig, dict):
                            self.state.app_origins[fg_key] = copy.deepcopy(p_orig)
                        self._pending_launch = None
            self._seen_active_window = True
            self.state.active_app = fg
        elif prev_app is not None and self._seen_active_window:
            prev_key = prev_app.get("app_key") or ""
            live_keys = self._live_app_keys(wins)
            # Lerakott (minimalizált) ablak nem tűnt el: pl. Appváltó nyitáskor csak háttérbe kerül.
            if prev_key and prev_key in live_keys:
                self.persist_state()
                return
            sw = getattr(self.app, "app_switcher", None)
            switcher_open = bool(
                (sw is not None and sw.is_visible())
                or self.state.overlay == "app_switcher"
            )
            if switcher_open:
                # Nyitott Appváltó mellett valóban eltűnt az app: ne váltson oldalt és ne zárja be
                # az Appváltót, csak frissítse a kártyákat és törölje az elavult aktív appot.
                self._seen_active_window = False
                self._pending_launch = None
                self.state.active_app = None
                if prev_key:
                    self.state.app_origins.pop(prev_key, None)
                if getattr(self.app, "android_header", None) is not None:
                    self.app.android_header.hide_immediate()
                if sw is not None and sw.is_visible() and hasattr(sw, "_populate"):
                    sw._populate(wins_snapshot=wins)
                self.persist_state()
                return
            # Az app külsőleg (pl. saját menüből / Ctrl+Q / összeomlás) bezárult: vissza az originre
            self._seen_active_window = False
            self._pending_launch = None
            self._cancel_android_splash()
            self._cancel_exit_cover()
            res = self.state.close_app(
                app_key=prev_key,
                live_app_keys=live_keys,
                reason="win_vanished",
            )
            if getattr(self.app, "android_header", None) is not None:
                self.app.android_header.hide_immediate()
            if res["dest"]["kind"] == "launcher":
                self._apply_launcher_dest(res["dest"], preserve_scroll=res["preserve_scroll"])
            else:
                self._activate_app_dest(res["dest"])
        self.persist_state()
