"""app_icons.py: HTML/Manifest webes ikonok feloldása, átlátszó szél detektálás és cache."""
import json
import os
import tempfile
import unittest
from unittest import mock

import _helpers  # noqa: F401
import app_icons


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

    def test_parse_manifest_icons_orders_by_size_and_skips_monochrome(self):
        man = {
            "icons": [
                {"src": "/mono.svg", "sizes": "512x512", "purpose": "monochrome"},
                {"src": "/small.png", "sizes": "48x48"},
                {"src": "/big.png", "sizes": "512x512", "purpose": "any"},
            ]
        }
        urls = app_icons.parse_manifest_icons(man, "https://example.com/sub/manifest.json")
        self.assertEqual(urls[0], "https://example.com/big.png")
        self.assertEqual(urls[1], "https://example.com/small.png")
        self.assertEqual(len(urls), 2)


class TestCacheAndPadding(unittest.TestCase):
    def test_find_local_webapp_icon_ignores_svg_monograms(self):
        with tempfile.TemporaryDirectory() as d:
            import settings
            app_id = settings.webapp_app_id("https://example.com")
            with open(os.path.join(d, f"{app_id}.svg"), "w", encoding="utf-8") as f:
                f.write("<svg/>")
            self.assertIsNone(app_icons.find_local_webapp_icon("https://example.com", extra_icon_dirs=(d,)))
            png = os.path.join(d, f"{app_id}.png")
            from PIL import Image
            Image.new("RGBA", (64, 64), (200, 30, 30, 255)).save(png, "PNG")
            self.assertEqual(app_icons.find_local_webapp_icon("https://example.com", extra_icon_dirs=(d,)), png)

    def test_image_needs_padding_opaque_vs_transparent(self):
        with tempfile.TemporaryDirectory() as d:
            from PIL import Image
            op = os.path.join(d, "opaque.png")
            tr = os.path.join(d, "transp.png")
            Image.new("RGBA", (64, 64), (20, 120, 200, 255)).save(op, "PNG")
            im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            im.paste((255, 0, 0, 255), (12, 12, 52, 52))
            im.save(tr, "PNG")
            self.assertFalse(app_icons.image_needs_padding(op))
            self.assertTrue(app_icons.image_needs_padding(tr))

    def test_fetch_offline_returns_none_gracefully(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch("app_icons._http_get", return_value=(None, "", "")):
                self.assertIsNone(app_icons.fetch_and_cache_webapp_icon("https://example.com", cache_root=d))


if __name__ == "__main__":
    unittest.main()
