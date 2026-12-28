"""apps_page.py tiszta függvényei GTK nélkül: ékezetmentes keresés, magyar ábécérend,
alkalmazás-besorolás (Linux / Android / Web) és szűrés."""
import unittest

import _helpers  # noqa: F401
import apps_page


class TestHungarianSearchAndSort(unittest.TestCase):
    def test_fold_hungarian(self):
        self.assertEqual(apps_page.fold_hungarian("Időjárás"), "idojaras")
        self.assertEqual(apps_page.fold_hungarian("Őszi Üzenetek Űrlap"), "oszi uzenetek urlap")
        self.assertEqual(apps_page.fold_hungarian("Google Play Áruház"), "google play aruhaz")

    def test_hungarian_sort_order(self):
        words = ["Zene", "Őz", "Ötlet", "Óra", "Áruház", "Alma", "Csillag", "Cukor", "Üveg", "Újság", "Ébresztő"]
        ordered = sorted(words, key=apps_page.hungarian_sort_key)
        self.assertEqual(
            ordered,
            ["Alma", "Áruház", "Cukor", "Csillag", "Ébresztő", "Óra", "Ötlet", "Őz", "Újság", "Üveg", "Zene"],
        )

    def test_app_matches_filter_accent_insensitive_and_categories(self):
        hay = apps_page.fold_hungarian("Időjárás előrejelzés")
        self.assertTrue(apps_page.app_matches_filter("web", hay, "all", "idojaras"))
        self.assertTrue(apps_page.app_matches_filter("web", hay, "web", "időjárás"))
        self.assertFalse(apps_page.app_matches_filter("web", hay, "android", "idojaras"))
        self.assertFalse(apps_page.app_matches_filter("web", hay, "all", "szamologep"))

    def test_classify_app_reliable_ids(self):
        self.assertEqual(apps_page.classify_app("waydroid.com.android.vending.desktop"), "android")
        self.assertEqual(apps_page.classify_app("chrome-www.youtube.com__-Default.desktop"), "web")
        self.assertEqual(apps_page.classify_app("chrome-cinhimbnkkaeohfgghhklpknlkffjgod-Default.desktop",
                                                "/snap/bin/chromium --app-id=cinhimbnkkaeohfgghhklpknlkffjgod"), "web")
        self.assertEqual(apps_page.classify_app("pwa.desktop", "chromium --app-id=abcdef"), "web")
        self.assertEqual(apps_page.classify_app("custom.desktop", "chromium --app=https://telex.hu"), "web")
        self.assertEqual(apps_page.classify_app("org.gnome.Calculator.desktop", "gnome-calculator"), "linux")
        self.assertEqual(
            apps_page.extract_webapp_url("chromium --ozone-platform=wayland --app=https://telex.hu"),
            "https://telex.hu",
        )

    def test_hungarian_label_wrapping_avoids_broken_splits(self):
        cases = (
            ("Dokumentummegjelenítő", "Dokumentum-\nmegjelenítő"),
            ("Szövegszerkesztő", "Szöveg-\nszerkesztő"),
            ("Árfolyamfigyelő", "Árfolyam-\nfigyelő"),
            ("Bevásárlólista", "Bevásárló-\nlista"),
            ("Rendszerbeállítások", "Rendszer-\nbeállítások"),
            ("Képernyőmegosztás", "Képernyő-\nmegosztás"),
        )
        for src, expected in cases:
            with self.subTest(src=src):
                txt, _tight = apps_page.format_app_label(src, max_line_chars=13)
                self.assertEqual(txt, expected)
                self.assertNotIn("Dokumentu-m", txt)
        # Szóközös több szavas név mindig szóhatáron törik
        txt_sp, _ = apps_page.format_app_label("mpv Media Player", max_line_chars=13)
        self.assertIn("\n", txt_sp)
        self.assertFalse(any(line.endswith("-") for line in txt_sp.splitlines()))


class TestAppsPageNavigationAndKeyboardContracts(unittest.TestCase):
    def test_apps_page_no_show_home_and_uses_tap_only_entry(self):
        import os
        src_p = os.path.join(_helpers.SRC, "apps_page.py")
        with open(src_p, encoding="utf-8") as f:
            code = f.read()
        self.assertNotIn('self.app.show("home")', code)
        self.assertIn("tap_only_entry(self.search_entry", code)
        self.assertIn("disarm_entry(self.search_entry)", code)
        self.assertNotIn("EventControllerFocus", code)


class TestAppsPageSyncRunning(unittest.TestCase):
    def test_sync_running_two_one_zero_and_none(self):
        from types import SimpleNamespace
        from unittest import mock

        applied = []
        app = SimpleNamespace(
            _toplevel_monitor_wins=None,
            _toplevels=[("old.app", "Régi")],
            _android_active_pkg="com.old",
            apply_running_states=lambda animate=True: applied.append((list(app._toplevels), app._android_active_pkg, animate)),
        )
        page = apps_page.AppsPage.__new__(apps_page.AppsPage)
        page.app = app

        with mock.patch.object(apps_page.pth_android, "get_runtime_state", return_value={"package": "com.demo.app"}):
            # Két futó app
            app._toplevel_monitor_wins = [
                {"app_id": "chromium", "title": "Böngésző"},
                {"app_id": "org.gnome.Calculator", "title": "Számológép"},
            ]
            page._sync_running()
            self.assertEqual(app._toplevels, [("chromium", "Böngésző"), ("org.gnome.Calculator", "Számológép")])
            self.assertEqual(app._android_active_pkg, "com.demo.app")

            # Egy futó app
            app._toplevel_monitor_wins = [{"app_id": "chromium", "title": "Böngésző"}]
            page._sync_running()
            self.assertEqual(app._toplevels, [("chromium", "Böngésző")])

        with mock.patch.object(apps_page.pth_android, "get_runtime_state", return_value={}):
            # Nulla futó app: az üres lista is érvényes, törli a régi futásjeleket
            app._toplevel_monitor_wins = []
            page._sync_running()
            self.assertEqual(app._toplevels, [])
            self.assertIsNone(app._android_active_pkg)

            # None: nincs ablakfigyelő-lista, nem írja felül a meglévőt
            app._toplevels = [("keep.app", "Marad")]
            app._toplevel_monitor_wins = None
            page._sync_running()
            self.assertEqual(app._toplevels, [("keep.app", "Marad")])

        self.assertEqual(len(applied), 4)
        self.assertTrue(all(anim is False for _, _, anim in applied))


if __name__ == "__main__":
    unittest.main()
