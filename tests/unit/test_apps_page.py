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
        self.assertEqual(apps_page.classify_app("custom.desktop", "chromium --app=https://telex.hu"), "web")
        self.assertEqual(apps_page.classify_app("org.gnome.Calculator.desktop", "gnome-calculator"), "linux")
        self.assertEqual(
            apps_page.extract_webapp_url("chromium --ozone-platform=wayland --app=https://telex.hu"),
            "https://telex.hu",
        )


if __name__ == "__main__":
    unittest.main()
