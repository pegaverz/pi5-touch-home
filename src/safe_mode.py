#!/usr/bin/env python3
"""Pi5 Touch Home – Biztonságos mód (3 sikertelen indítás után).

Minimális, önálló GTK4 felület, amely akkor indul, ha a normál launcher
egymás után 3 alkalommal összeomlik indításkor. Legalább a Beállítások ›
Rendszer › Frissítés funkció, a hibanapló, a normál indítás újrapróbálása
és az újraindítás mindig elérhető marad benne.
"""
import getpass
import os
import subprocess
import sys
import threading
import traceback

ERR_LOG = os.environ.get("PTH_ERROR_LOG") or os.path.expanduser("~/.cache/pi5-touch-home/errors.log")
CRASH_FILE = os.environ.get(
    "PTH_CRASH_FILE",
    os.path.expanduser("~/.cache/pi5-touch-home/launcher-crashes"),
)
ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")
RESTART_NORMAL_RC = 42


def reset_crash_count(path=None):
    """Visszaállítja a sikertelen indítások számlálóját 0-ra."""
    target = path or CRASH_FILE
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("0\n")
        os.replace(tmp, target)
        return True
    except OSError:
        pass
    try:  # tele lemezen írni nem lehet, törölni igen: a hiányzó számláló 0-nak számít
        os.unlink(target)
        return True
    except OSError:
        return False


def read_error_tail(path=None, max_lines=40):
    """Beolvassa a hibanapló utolsó sorait."""
    target = path or ERR_LOG
    try:
        with open(target, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        return "\n".join(lines[-max_lines:]) if lines else "Nincs rögzített hiba."
    except OSError:
        return "A hibanapló nem olvasható."


def run_first_working(builders):
    """Az első hiba nélkül lefutó felületépítő sorszáma. A teljes felületet ugyanaz a hiba is
    megállíthatja, amelyik a normál módot leállította: olyankor az egyszerűbb jön."""
    for i, build in enumerate(builders):
        try:
            build()
            return i
        except Exception:
            traceback.print_exc()
            if i == len(builders) - 1:
                raise
    return None


class _SafeModuleBridge:
    """Az UpdatesPanel számára szükséges minimális modul-felület."""

    def __init__(self, settings_mod):
        self._settings = settings_mod
        try:
            self.SETTINGS = settings_mod.load() if settings_mod else {}
        except Exception:
            traceback.print_exc()
            self.SETTINGS = {}

    def save_settings(self):
        if self._settings is not None:
            self._settings.save(self.SETTINGS)

    def root_cmd(self, *args):
        return ["sudo", "-n", ROOT_HELPER, *args]

    def run_async(self, cmd, done, timeout=30):
        from gi.repository import GLib

        def work():
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
                rc, out, err = p.returncode, p.stdout, p.stderr
            except (OSError, subprocess.TimeoutExpired) as e:
                rc, out, err = 1, "", str(e)
            GLib.idle_add(lambda: (done(rc, out, err), False)[1])

        threading.Thread(target=work, daemon=True).start()

    def version_text(self):
        vfile = os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")
        try:
            with open(vfile, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return "ismeretlen"

    def version_label(self):
        return self.version_text().split()[0]


class _StubNav:
    def current(self):
        return "frissites"


class _StubSettingsFrame:
    current = "rendszer"
    cats = {"rendszer": {"nav": _StubNav()}}

    def refresh_rail(self):
        pass


class _StubStack:
    def get_visible_child_name(self):
        return "settings"


def restore_fan_auto(helper=None):
    """Biztonságos módban a felület 75 °C-os őre nem fut: a ventilátor automatikusra vált."""
    if os.environ.get("PTH_TEST") and helper is None:
        return False
    h = helper or ROOT_HELPER
    if not os.path.exists(h):
        return False
    cmd = [h, "fan", "auto"] if helper is not None else ["sudo", "-n", h, "fan", "auto"]
    try:
        subprocess.run(  # noqa: S603  # fix root segéd parancslista
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
        )
        return True
    except (OSError, subprocess.TimeoutExpired):
        return False


def main(argv=None):
    """Elindítja a biztonságos módú GTK4 ablakot."""
    restore_fan_auto()
    # Itt mindig a biztosan működő, processzoros rajzoló kell. A render_gl.py hiánya vagy hibája
    # sem akadályozhatja a Biztonságos módot, ezért ez nem onnan jön.
    os.environ["GSK_RENDERER"] = "cairo"
    os.environ["GDK_DISABLE"] = "vulkan,gl"
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk

    try:
        import design as pth_design
        import ds as pth_ds
        import settings as pth_settings
        import updates as pth_updates
    except Exception:
        pth_design = None
        pth_ds = None
        pth_settings = None
        pth_updates = None

    class SafeModeApp(Gtk.Application):
        def __init__(self):
            flags = (Gio.ApplicationFlags.NON_UNIQUE if os.environ.get("PTH_TEST")
                     else Gio.ApplicationFlags.FLAGS_NONE)
            super().__init__(application_id="io.pi5touchhome.Launcher", flags=flags)
            self.win = None
            self.exit_code = 0
            self.stack = _StubStack()
            self.settings_frame = _StubSettingsFrame()
            self.updates_panel = None
            self.timer_end = None
            self.m = _SafeModuleBridge(pth_settings)

        def current_ds_theme(self):
            return "dark"

        def show_toast(self, msg, icon_name=None):
            if self.updates_panel is not None and self.updates_panel.say is not None:
                self.updates_panel.say(msg)

        def do_reboot(self):
            try:
                subprocess.Popen(["systemctl", "reboot"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass

        def quit(self):
            # Sikeres frissítés után az UpdatesPanel meghívja a quit()-et → vissza normál módra
            reset_crash_count()
            self.exit_code = RESTART_NORMAL_RC
            super().quit()

        def _retry_normal(self, *_):
            reset_crash_count()
            self.exit_code = RESTART_NORMAL_RC
            if self.win is not None:
                self.win.close()
            super().quit()

        def _detect_scale(self):
            env = os.environ.get("PTH_UI_SCALE")
            if env:
                try:
                    return float(env)
                except ValueError:
                    pass
            return 2.0 / 3.0

        def do_activate(self):
            if self.win is not None:
                self.win.present()
                return
            disp = Gdk.Display.get_default()
            if disp is None:
                self.exit_code = 1
                super().quit()
                return

            home_act = Gio.SimpleAction.new("home", None)
            home_act.connect("activate", lambda *_: self.win and self.win.present())
            self.add_action(home_act)

            self.win = Gtk.ApplicationWindow(application=self, title="Pi5 Touch Home – Biztonságos mód")
            size = os.environ.get("PTH_SIZE")
            if size and "x" in size:
                w, h = (int(v) for v in size.split("x"))
                self.win.set_default_size(w, h)
            else:
                self.win.set_decorated(False)
                self.win.maximize()

            builders = [self._build_fallback_ui]
            if pth_ds is not None and pth_design is not None and pth_updates is not None:
                builders.insert(0, lambda: self._build_ds_ui(disp, pth_design, pth_ds, pth_updates))
            run_first_working(builders)

            self.win.present()

        def _build_ds_ui(self, disp, pth_design, pth_ds, pth_updates):
            ui_scale = self._detect_scale()
            pth_ds.init(ui_scale)
            prov = Gtk.CssProvider()
            prov.load_from_string(pth_design.build_css(ui_scale))
            Gtk.StyleContext.add_provider_for_display(
                disp, prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

            root = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                css_classes=["ds", "ds-dark"],
                hexpand=True,
                vexpand=True,
            )
            page = pth_ds.Page("Biztonságos mód · Beállítások › Rendszer › Frissítés")

            warn_plate = page.section("Miért indult ebben a módban?")
            warn_plate.append(pth_ds.Row(
                "A normál kezdőképernyő 3 egymás utáni indításkor leállt",
                "Frissítsd a rendszert alább, vagy próbáld újra a normál indítást.",
            ).widget)
            acts = Gtk.Box(spacing=pth_ds.dp(10), css_classes=["ds-cell"])
            acts.append(pth_ds.button("Normál mód újrapróbálása", self._retry_normal, kind="primary"))
            acts.append(pth_ds.ConfirmButton(
                "Újraindítás", self.do_reboot, "Biztos? Koppints újra").widget)
            warn_plate.append(acts)

            self.updates_panel = pth_updates.UpdatesPanel(self, self.m)
            self.updates_panel.attach(page)

            log_plate = page.section("Utolsó hibanapló")
            log_lbl = pth_ds.text(read_error_tail(), ("ds-mono", "ds-row-sub"))
            log_plate.append(log_lbl)

            root.append(page.widget)
            self.win.set_child(root)

        def _build_fallback_ui(self):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                          margin_top=32, margin_bottom=32, margin_start=32, margin_end=32)
            box.append(Gtk.Label(label="Pi5 Touch Home – Biztonságos mód (tartalék)", xalign=0.0))
            box.append(Gtk.Label(label=read_error_tail(max_lines=20), xalign=0.0, wrap=True))
            status = Gtk.Label(label="", xalign=0.0, wrap=True)
            box.append(status)

            def run_upd(_btn):
                status.set_label("Frissítés indítása (dev)…")
                user = getpass.getuser()

                def work():
                    try:
                        p = subprocess.run(  # noqa: S603  # fix root segéd parancslista
                            ["sudo", "-n", ROOT_HELPER, "app-update", "dev", "dev", user],
                            capture_output=True, text=True, timeout=600,
                        )
                        msg = (
                            f"Kész (rc={p.returncode})"
                            if p.returncode == 0
                            else (p.stderr or p.stdout or f"Hiba ({p.returncode})")
                        )
                    except (OSError, subprocess.TimeoutExpired) as e:
                        msg = f"Frissítési hiba: {e}"
                    GLib.idle_add(lambda: (status.set_label(msg[-300:]), False)[1])

                threading.Thread(target=work, daemon=True).start()

            row = Gtk.Box(spacing=12)
            b_upd = Gtk.Button(label="Frissítés (dev ág)")
            b_upd.connect("clicked", run_upd)
            b_retry = Gtk.Button(label="Normál mód újrapróbálása")
            b_retry.connect("clicked", self._retry_normal)
            b_rb = Gtk.Button(label="Újraindítás")
            b_rb.connect("clicked", lambda *_: self.do_reboot())
            row.append(b_upd)
            row.append(b_retry)
            row.append(b_rb)
            box.append(row)
            self.win.set_child(box)

    app = SafeModeApp()
    rc = app.run(None)
    return app.exit_code if app.exit_code else rc


if __name__ == "__main__":
    sys.exit(main())
