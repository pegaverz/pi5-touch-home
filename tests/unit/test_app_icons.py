"""app_icons.py: beépített app-ikonok, >=96px minőségi kapu, látható tartalmi
középre igazítás, fő szín kinyerése és kézi ikonbeállítás tesztjei."""
import io
import os
import tempfile
import unittest
from unittest import mock

try:
    from PIL import Image, ImageDraw
    HAS_PIL = True
except ImportError:
    Image = ImageDraw = None
    HAS_PIL = False

import _helpers  # noqa: F401
import app_icons
import settings

needs_pil = unittest.skipUnless(HAS_PIL, "U-01 / CI: nincs Pillow (PIL) – javítás az 5. körben")


class TestHtmlAndManifestParsing(unittest.TestCase):
    def test_parse_html_prefers_apple_touch_and_large_icons(self):
        html = """
        <html><head>
          <link rel="icon" href="/favicon.ico" sizes="16x16">
          <link rel="icon" href="/static/icon-192.png" sizes="192x192" type="image/png">
          <link rel="apple-touch-icon" href="/apple-180.png" sizes="180x180">
          <link rel="manifest" href="/manifest.webmanifest">
          <link rel="icon" href="javascript:alert(1)">
        </head></html>
        """
        urls, man = app_icons.parse_html_icons(html, "https://example.com/app")
        self.assertEqual(man, "https://example.com/manifest.webmanifest")
        self.assertEqual(urls[0], "https://example.com/apple-180.png")
        self.assertIn("https://example.com/static/icon-192.png", urls)
        self.assertTrue(all(u.startswith("https://") for u in urls))

    def test_parse_html_skips_small_explicit_icons(self):
        html = """
        <html><head>
          <link rel="icon" href="/tiny.png" sizes="32x32">
          <link rel="icon" href="/small.png" sizes="64x64">
          <link rel="icon" href="/ok.png" sizes="128x128">
        </head></html>
        """
        urls, _ = app_icons.parse_html_icons(html, "https://example.com")
        self.assertEqual(urls, ["https://example.com/ok.png"])

    def test_parse_manifest_icons_orders_by_size_and_skips_small_and_mono(self):
        man = {
            "icons": [
                {"src": "/mono.svg", "sizes": "512x512", "purpose": "monochrome"},
                {"src": "/small.png", "sizes": "48x48"},
                {"src": "/big.png", "sizes": "512x512", "purpose": "any"},
                {"src": "/mid.png", "sizes": "192x192"},
            ]
        }
        urls = app_icons.parse_manifest_icons(man, "https://example.com/sub/manifest.json")
        self.assertEqual(urls, ["https://example.com/big.png", "https://example.com/mid.png"])


class TestBuiltinAndResolution(unittest.TestCase):
    def test_builtin_matches_common_apps_over_domain_favicon(self):
        cases = [
            ({"type": "webapp", "url": "https://calendar.google.com/calendar/r"}, "calendar"),
            ({"type": "webapp", "url": "https://maps.google.com/?hl=hu"}, "maps"),
            ({"type": "webapp", "url": "https://music.youtube.com/"}, "yt_music"),
            ({"type": "webapp", "url": "https://keep.google.com/"}, "notes"),
            ({"type": "webapp", "url": "https://radio.garden/visit"}, "radio"),
            ({"type": "webapp", "url": "https://www.idokep.hu"}, "weather"),
            ({"type": "webapp", "url": "https://telex.hu"}, "news"),
            ({"type": "browser", "url": "https://www.google.com"}, "browser"),
        ]
        for tile, want in cases:
            with self.subTest(want=want):
                self.assertEqual(app_icons.match_builtin_icon(tile), want)
        # Main YouTube marad valódi YouTube (nem YT Music!)
        self.assertIsNone(app_icons.match_builtin_icon(
            {"type": "webapp", "url": "https://www.youtube.com"}))

    def test_manual_override_wins_over_url_and_sanitization(self):
        t = {"type": "webapp", "url": "https://calendar.google.com", "icon": "builtin:notes"}
        self.assertEqual(app_icons.match_builtin_icon(t), "notes")
        t_pic = {"type": "webapp", "url": "https://calendar.google.com", "icon": "picture:logo.png"}
        self.assertIsNone(app_icons.match_builtin_icon(t_pic))
        self.assertEqual(settings.clean_tile_icon("picture:../../etc/passwd"), "")
        self.assertEqual(settings.clean_tile_icon("picture:sub/my_icon.png"), "picture:sub/my_icon.png")

    @needs_pil
    def test_small_raster_rejected_and_falls_back(self):
        with tempfile.TemporaryDirectory() as d:
            # 32x32 -> elutasítva
            buf = io.BytesIO()
            Image.new("RGBA", (32, 32), (20, 90, 200, 255)).save(buf, format="PNG")
            with mock.patch("app_icons._http_get", return_value=(buf.getvalue(), "image/png", "")):
                self.assertIsNone(app_icons.fetch_and_cache_webapp_icon(
                    "https://tiny.example.com", cache_root=d))
            # 128x128 -> mentve és visszatér
            buf2 = io.BytesIO()
            Image.new("RGBA", (128, 128), (20, 90, 200, 255)).save(buf2, format="PNG")
            with mock.patch("app_icons._http_get", side_effect=[
                (None, "", ""),  # HTML
                (buf2.getvalue(), "image/png", ""),
            ]):
                saved = app_icons.fetch_and_cache_webapp_icon(
                    "https://sharp.example.com", cache_root=d)
                self.assertIsNotNone(saved)
                self.assertTrue(app_icons.is_sharp_raster(saved))

            # Helyi 48x48 PNG elutasítva, 128x128 elfogadva
            app_id = settings.webapp_app_id("https://example.org")
            small_p = os.path.join(d, f"{app_id}.png")
            Image.new("RGBA", (48, 48), (200, 30, 30, 255)).save(small_p, "PNG")
            self.assertIsNone(app_icons.find_local_webapp_icon(
                "https://example.org", extra_icon_dirs=(d,)))
            Image.new("RGBA", (128, 128), (200, 30, 30, 255)).save(small_p, "PNG")
            self.assertEqual(app_icons.find_local_webapp_icon(
                "https://example.org", extra_icon_dirs=(d,)), small_p)
            # Chromium PWA (--app-id=..., url üres): desktop_id alapján is megtalálja az ikont
            pwa_id = "chrome-testpwaid123456-Default.desktop"
            pwa_png = os.path.join(d, "chrome-testpwaid123456-Default.png")
            Image.new("RGBA", (128, 128), (210, 20, 40, 255)).save(pwa_png, "PNG")
            self.assertEqual(app_icons.find_local_webapp_icon(
                "", extra_icon_dirs=(d,), desktop_id=pwa_id), pwa_png)

    @needs_pil
    def test_resolve_custom_picture_safe_boundary(self):
        with tempfile.TemporaryDirectory() as d:
            pic = os.path.join(d, "test.png")
            Image.new("RGBA", (128, 128), (10, 120, 80, 255)).save(pic, "PNG")
            self.assertEqual(app_icons.resolve_custom_picture("picture:test.png", pic_root=d), pic)
            self.assertIsNone(app_icons.resolve_custom_picture("picture:../secret.png", pic_root=d))


@needs_pil
class TestAdaptiveCompositor(unittest.TestCase):
    def test_full_bleed_square_fills_frame(self):
        im = Image.new("RGBA", (128, 128), (210, 40, 40, 255))
        out, kind = app_icons.composite_dock_icon(im, 64)
        self.assertEqual(kind, "kitöltő")
        self.assertEqual(out.size, (64, 64))
        self.assertEqual(out.getpixel((0, 0)), (210, 40, 40, 255))

    def test_asymmetric_cutout_logo_centers_by_visible_content_and_nonwhite_bg(self):
        # Szándékosan balra-felülre tolt kör alakú vörös logó 160x160 átlátszó vásznon
        im = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        dr.ellipse((8, 12, 88, 92), fill=(220, 30, 40, 255))

        out, kind = app_icons.composite_dock_icon(im, 64)
        self.assertEqual(kind, "logó-háttér")
        self.assertEqual(out.size, (64, 64))
        bg = out.getpixel((0, 0))
        # A háttér nem fehér matrica, hanem a vörösből származtatott lágy árnyalat
        self.assertLess(min(bg[:3]), 245)
        self.assertGreater(bg[0], bg[1])
        # A kimeneti logó közepe pontosan a 64x64 közepén ül (eltérés <= 1 px)
        # Határoljuk el a hátterétől eltérő pixeleket
        pts = [(x, y) for y in range(64) for x in range(64) if out.getpixel((x, y)) != bg]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        cx = (min(xs) + max(xs)) / 2.0
        cy = (min(ys) + max(ys)) / 2.0
        self.assertLessEqual(abs(cx - 31.5), 1.0)
        self.assertLessEqual(abs(cy - 31.5), 1.0)
        # ~65%-os méret (~42 px)
        self.assertTrue(38 <= (max(xs) - min(xs) + 1) <= 45)

    def test_white_mat_round_logo_strips_white_sticker_border(self):
        # Fehér négyzetre ragasztott szivárvány/többszínű kör logó -> lágy háttér (nem fehér)
        im = Image.new("RGBA", (180, 180), (255, 255, 255, 255))
        dr = ImageDraw.Draw(im)
        dr.pieslice((24, 24, 156, 156), 0, 180, fill=(25, 105, 210, 255))
        dr.pieslice((24, 24, 156, 156), 180, 360, fill=(240, 160, 20, 255))
        out, kind = app_icons.composite_dock_icon(im, 64)
        self.assertEqual(kind, "logó-háttér")
        bg = out.getpixel((0, 0))
        self.assertNotEqual(bg[:3], (255, 255, 255))

    def test_monochrome_circle_logo_fills_frame_and_centers_inner_glyph(self):
        # Egyszínű vörös körben fehér kereszt/logó (Nosalty/Receptek minta)
        im = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        dr.ellipse((4, 4, 176, 176), fill=(242, 0, 0, 255))
        # Fehér belső jel balra-felül kicsit eltolva sem (középre kell igazodnia)
        dr.rectangle((56, 48, 120, 128), fill=(255, 255, 255, 255))

        out, kind = app_icons.composite_dock_icon(im, 64)
        self.assertEqual(kind, "kitöltő")
        self.assertEqual(out.size, (64, 64))
        # A kör színe tölti ki a teljes kerekített keretet
        self.assertEqual(out.getpixel((0, 0)), (242, 0, 0, 255))
        self.assertEqual(out.getpixel((63, 63)), (242, 0, 0, 255))
        # A fehér jel pontosan középen ül (<= 1 px)
        pts = [(x, y) for y in range(64) for x in range(64) if out.getpixel((x, y)) != (242, 0, 0, 255)]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self.assertLessEqual(abs(((min(xs) + max(xs)) / 2.0) - 31.5), 1.0)
        self.assertLessEqual(abs(((min(ys) + max(ys)) / 2.0) - 31.5), 1.0)

    def test_dark_window_and_neutral_icons_never_melt_or_stripe(self):
        # Számológép-minta: sötét szürke test sok világos/fehér gombbal
        calc = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
        cd = ImageDraw.Draw(calc)
        cd.rounded_rectangle((28, 14, 132, 146), radius=14, fill=(44, 48, 54, 255))
        cd.rectangle((40, 28, 120, 60), fill=(242, 245, 248, 255))
        cd.rectangle((40, 72, 118, 134), fill=(235, 238, 242, 255))
        out_calc, kind_c = app_icons.composite_dock_icon(calc, 60)
        self.assertEqual(kind_c, "logó-háttér")
        self.assertEqual(out_calc.getpixel((0, 0))[:3], app_icons.LIGHT_NEUTRAL_CARD)

        # Konzol-minta: téglalap ablakikon alul 3 px halvány árnyékcsíkkal
        term = Image.new("RGBA", (180, 160), (0, 0, 0, 0))
        td = ImageDraw.Draw(term)
        td.rounded_rectangle((10, 20, 170, 134), radius=12, fill=(36, 40, 48, 255))
        td.rectangle((14, 135, 166, 138), fill=(150, 150, 150, 38))  # halvány árnyéksáv
        out_term, kind_t = app_icons.composite_dock_icon(term, 60)
        self.assertEqual(kind_t, "logó-háttér")
        self.assertEqual(out_term.getpixel((0, 0))[:3], app_icons.LIGHT_NEUTRAL_CARD)
        self.assertEqual(out_term.getpixel((30, 59))[:3], app_icons.LIGHT_NEUTRAL_CARD)

        # mpv-minta: átmenetes / többtónusú sötétlila korong -> tiszta világos semleges keret, nem rózsaszín pasztell
        mpv = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
        md = ImageDraw.Draw(mpv)
        md.ellipse((14, 14, 146, 146), fill=(68, 26, 74, 255))
        md.pieslice((14, 14, 146, 146), 180, 360, fill=(132, 62, 138, 255))
        md.ellipse((46, 46, 114, 114), fill=(230, 224, 236, 255))
        out_mpv, _ = app_icons.composite_dock_icon(mpv, 60)
        self.assertEqual(out_mpv.getpixel((0, 0))[:3], app_icons.LIGHT_NEUTRAL_CARD)

    def test_webapp_fallback_colors_deterministic_and_accessible(self):
        import design
        i1 = app_icons.webapp_fallback_idx("Receptek")
        i2 = app_icons.webapp_fallback_idx("Receptek")
        self.assertEqual(i1, i2)
        for col in design.WEBAPP_FALLBACK_COLORS:
            self.assertGreaterEqual(design.contrast("#ffffff", col), 4.5)
        # chrome-*.desktop webapp ne kapjon tévesen 'browser' beépített ikont
        self.assertIsNone(app_icons.match_builtin_icon({
            "id": "chrome-arfolyam.desktop",
            "desktop_id": "chrome-arfolyam.desktop",
            "type": "webapp",
            "url": "https://arfolyam.example.hu",
        }))
        self.assertEqual(app_icons.match_builtin_icon({
            "desktop_id": "chromium.desktop",
            "type": "app",
        }), "browser")
        # Android app ne kapjon 'browser' felülbírálást (valódi Waydroid ikont használjon)
        self.assertIsNone(app_icons.match_builtin_icon({
            "id": "waydroid.com.android.chrome.desktop",
            "type": "android",
            "package": "com.android.chrome",
        }))


@needs_pil
class TestLocalUrlsAndAndroidIcons(unittest.TestCase):
    def test_is_local_host_and_url(self):
        for u in (
            "http://homeassistant.local:8123",
            "https://nas.local/app",
            "http://localhost:8080",
            "http://127.0.0.1:8123",
            "http://192.168.1.50:8123",
            "http://10.0.0.10/",
            "http://172.16.5.4:3000",
            "http://[::1]:8123",
            "http://router.lan",
            "http://homeassistant",
        ):
            with self.subTest(local=u):
                self.assertTrue(app_icons.is_local_url(u))
                self.assertTrue(settings.is_local_url(u))
        for u in (
            "https://www.youtube.com",
            "https://calendar.google.com",
            "http://8.8.8.8/",
            "http://172.32.0.1/",
        ):
            with self.subTest(remote=u):
                self.assertFalse(app_icons.is_local_url(u))
                self.assertFalse(settings.is_local_url(u))

    def test_local_webapp_never_uses_google_and_uses_server_directly(self):
        with tempfile.TemporaryDirectory() as d:
            buf = io.BytesIO()
            Image.new("RGBA", (192, 192), (3, 169, 244, 255)).save(buf, format="PNG")
            called_urls = []

            def fake_get(url, timeout=5, max_bytes=0, allow_truncate=False, allow_local=True):
                called_urls.append(url)
                if url.endswith("/static/icons/favicon-192x192.png"):
                    return buf.getvalue(), "image/png", url
                return None, "", url

            with mock.patch("app_icons._http_get", side_effect=fake_get):
                saved = app_icons.fetch_and_cache_webapp_icon(
                    "http://homeassistant.local:8123", cache_root=d)
            self.assertIsNotNone(saved)
            self.assertTrue(all("google.com" not in u for u in called_urls))
            self.assertIn("http://homeassistant.local:8123/manifest.json", called_urls)
            self.assertIn("http://homeassistant.local:8123/static/icons/favicon-192x192.png", called_urls)

    def test_local_webapp_stops_fast_on_network_error_and_caches_failure(self):
        with tempfile.TemporaryDirectory() as d:
            calls = []

            def fail_get(url, timeout=5, max_bytes=0, allow_truncate=False, allow_local=True):
                calls.append(url)
                app_icons._NET_STATE.last_err = True
                return None, "", url

            with mock.patch("app_icons._http_get", side_effect=fail_get):
                self.assertIsNone(app_icons.fetch_and_cache_webapp_icon(
                    "http://homeassistant.local:8123", cache_root=d))
                # Csak az első hálózati kérésig megy el, nem várja ki mind a 12 végpontot
                self.assertEqual(len(calls), 1)
                # Második hívás a negatív gyorsítótárból azonnal None-t ad, újabb hálózati kérés nélkül
                self.assertIsNone(app_icons.fetch_and_cache_webapp_icon(
                    "http://homeassistant.local:8123", cache_root=d))
                self.assertEqual(len(calls), 1)

    def test_settings_webapp_entries_local_never_google(self):
        cfg = settings.defaults()
        cfg["tiles"] = [
            {"id": "ha", "name": "HA", "type": "webapp", "url": "http://192.168.1.50:8123", "enabled": True},
            {"id": "yt", "name": "YT", "type": "webapp", "url": "https://www.youtube.com", "enabled": True},
        ]
        entries = settings.webapp_entries(cfg)
        self.assertNotIn("google.com", entries[0][3])
        self.assertTrue(entries[0][3].startswith("http://192.168.1.50:8123/"))
        self.assertIn("google.com/s2/favicons", entries[1][3])

    def test_android_icon_resolution_and_settings_display_name(self):
        import android
        with tempfile.TemporaryDirectory() as home:
            apps_dir = os.path.join(home, ".local/share/applications")
            icons_dir = os.path.join(home, ".local/share/waydroid/data/icons")
            os.makedirs(apps_dir)
            os.makedirs(icons_dir)
            vending_png = os.path.join(icons_dir, "com.android.vending.png")
            settings_png = os.path.join(icons_dir, "com.android.settings.png")
            Image.new("RGBA", (72, 72), (20, 140, 220, 255)).save(vending_png, "PNG")
            Image.new("RGBA", (72, 72), (100, 110, 120, 255)).save(settings_png, "PNG")
            # A [Desktop Action] másodlagos Icon= sora nem írhatja felül a [Desktop Entry] ikont
            with open(os.path.join(apps_dir, "waydroid.com.android.vending.desktop"), "w", encoding="utf-8") as f:
                f.write(
                    "[Desktop Entry]\n"
                    "Name=Google Play Áruház\n"
                    f"Icon={vending_png}\n"
                    "[Desktop Action app-settings]\n"
                    f"Icon={settings_png}\n"
                )
            with open(os.path.join(apps_dir, "waydroid.com.android.settings.desktop"), "w", encoding="utf-8") as f:
                f.write(f"[Desktop Entry]\nName=Beállítások\nIcon={settings_png}\n")

            self.assertEqual(android.resolve_app_icon_path("com.android.vending", home_dir=home), vending_png)
            # .desktop nélkül közvetlenül a data/icons/<pkg>.png-ből is megtalálja
            extra_png = os.path.join(icons_dir, "com.example.app.png")
            Image.new("RGBA", (72, 72), (40, 180, 90, 255)).save(extra_png, "PNG")
            self.assertEqual(android.resolve_app_icon_path("com.example.app", home_dir=home), extra_png)

            # 72x72 Android ikon elfogadva a kompozitor által
            rendered, _k = app_icons.prepare_dock_icon(
                vending_png, 64, cache_root=home, min_px=app_icons.MIN_ANDROID_RASTER_PX)
            self.assertIsNotNone(rendered)

            # Csak a megjelenített név lesz „Android beállítások”
            self.assertEqual(android.display_name_for("com.android.settings", "Beállítások"), "Android beállítások")
            self.assertEqual(android.display_name_for("com.android.vending", "Google Play Áruház"), "Google Play Áruház")
            listed = {it["package"]: it["name"] for it in android.list_installed_apps(home_dir=home)}
            self.assertEqual(listed["com.android.settings"], "Android beállítások")
            self.assertEqual(listed["com.android.vending"], "Google Play Áruház")


if __name__ == "__main__":
    unittest.main()
