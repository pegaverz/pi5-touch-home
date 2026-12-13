"""mime_defaults.py egységtesztjei (mappa, kép, PDF, szöveg, videó társítások)."""
import configparser
import os
import tempfile
import unittest

import _helpers  # noqa: F401
import mime_defaults


def _write_desktop(directory, name, mimetypes=""):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, name), "w", encoding="utf-8") as f:
        f.write("[Desktop Entry]\nType=Application\nName=Test\n")
        if mimetypes:
            f.write(f"MimeType={mimetypes}\n")


class TestMimeDefaults(unittest.TestCase):
    def test_desired_and_apply_nautilus_loupe_papers(self):
        with tempfile.TemporaryDirectory() as d:
            apps = os.path.join(d, "apps")
            _write_desktop(apps, "org.gnome.Nautilus.desktop", "inode/directory;")
            _write_desktop(apps, "org.gnome.Loupe.desktop", "image/png;image/jpeg;image/webp;")
            _write_desktop(apps, "org.gnome.Papers.desktop", "application/pdf;image/tiff;")
            _write_desktop(apps, "org.gnome.TextEditor.desktop", "text/plain;")
            _write_desktop(apps, "mpv.desktop", "video/mp4;video/x-matroska;audio/mpeg;")

            ma = os.path.join(d, "home/.config/mimeapps.list")
            os.makedirs(os.path.dirname(ma), exist_ok=True)
            with open(ma, "w", encoding="utf-8") as f:
                f.write("[Default Applications]\nx-scheme-handler/http=chromium_chromium.desktop\n")

            self.assertTrue(mime_defaults.apply_mimeapps(mimeapps_path=ma, app_dirs=[apps]))
            self.assertFalse(mime_defaults.apply_mimeapps(mimeapps_path=ma, app_dirs=[apps]))

            cp = configparser.ConfigParser(interpolation=None)
            cp.optionxform = str
            cp.read(ma, encoding="utf-8")
            da = cp["Default Applications"]
            self.assertEqual(da["inode/directory"], "org.gnome.Nautilus.desktop")
            self.assertEqual(da["image/png"], "org.gnome.Loupe.desktop")
            self.assertEqual(da["image/tiff"], "org.gnome.Loupe.desktop")
            self.assertEqual(da["application/pdf"], "org.gnome.Papers.desktop")
            self.assertEqual(da["text/plain"], "org.gnome.TextEditor.desktop")
            self.assertEqual(da["video/mp4"], "mpv.desktop")
            self.assertEqual(da["video/x-matroska"], "mpv.desktop")
            self.assertEqual(da["x-scheme-handler/http"], "chromium_chromium.desktop")
            self.assertNotIn("audio/mpeg", da)

    def test_fallback_to_eog_and_evince(self):
        with tempfile.TemporaryDirectory() as d:
            apps = os.path.join(d, "apps")
            _write_desktop(apps, "org.gnome.eog.desktop", "image/png;image/jpeg;")
            _write_desktop(apps, "org.gnome.Evince.desktop", "application/pdf;")
            m = mime_defaults.desired_associations([apps])
            self.assertEqual(m["image/png"], "org.gnome.eog.desktop")
            self.assertEqual(m["application/pdf"], "org.gnome.Evince.desktop")

    def test_duplicate_options_and_sections_do_not_crash(self):
        """M11: duplikált kulcsok / szekciók a mimeapps.list-ben nem dobhatnak kivételt."""
        with tempfile.TemporaryDirectory() as d:
            apps = os.path.join(d, "apps")
            _write_desktop(apps, "org.gnome.Nautilus.desktop", "inode/directory;")
            _write_desktop(apps, "org.gnome.TextEditor.desktop", "text/plain;")
            ma = os.path.join(d, "home/.config/mimeapps.list")
            os.makedirs(os.path.dirname(ma), exist_ok=True)
            with open(ma, "w", encoding="utf-8") as f:
                f.write(
                    "[Default Applications]\n"
                    "text/plain=gedit.desktop\n"
                    "text/plain=leafpad.desktop\n"
                    "x-scheme-handler/http=chromium.desktop\n"
                    "[Default Applications]\n"
                    "x-scheme-handler/https=chromium.desktop\n"
                )
            self.assertTrue(mime_defaults.apply_mimeapps(mimeapps_path=ma, app_dirs=[apps]))
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            cp.optionxform = str
            cp.read(ma, encoding="utf-8")
            da = cp["Default Applications"]
            self.assertEqual(da["inode/directory"], "org.gnome.Nautilus.desktop")
            self.assertEqual(da["text/plain"], "org.gnome.TextEditor.desktop")
            self.assertEqual(da["x-scheme-handler/http"], "chromium.desktop")
            self.assertEqual(da["x-scheme-handler/https"], "chromium.desktop")

    def test_corrupted_mimeapps_rebuilds_cleanly(self):
        """M11: szekciófejléc nélküli / sérült mimeapps.list helyreáll hiba nélkül."""
        with tempfile.TemporaryDirectory() as d:
            apps = os.path.join(d, "apps")
            _write_desktop(apps, "org.gnome.Nautilus.desktop", "inode/directory;")
            ma = os.path.join(d, "home/.config/mimeapps.list")
            os.makedirs(os.path.dirname(ma), exist_ok=True)
            with open(ma, "wb") as f:
                f.write(b"szekcio_nelkuli_hibas_sor=abc\n\xff\xfe\n")
            self.assertTrue(mime_defaults.apply_mimeapps(mimeapps_path=ma, app_dirs=[apps]))
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            cp.optionxform = str
            cp.read(ma, encoding="utf-8")
            self.assertEqual(cp["Default Applications"]["inode/directory"], "org.gnome.Nautilus.desktop")


if __name__ == "__main__":
    unittest.main()
