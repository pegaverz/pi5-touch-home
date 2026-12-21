"""A B2 biztonságos Android-törlés (android_setup.py) egységtesztjei."""
import hashlib
import os
import tempfile
import unittest

import _helpers  # noqa: F401
import android_setup


def _sha256_tree(root):
    items = []
    for dp, dns, fns in os.walk(root):
        dns.sort()
        for fn in sorted(fns):
            p = os.path.join(dp, fn)
            rel = os.path.relpath(p, root)
            with open(p, "rb") as f:
                items.append((rel, hashlib.sha256(f.read()).hexdigest()))
    return items


@unittest.skipUnless(hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW"),
                     "dir_fd / O_NOFOLLOW csak Linuxon érhető el")
class TestAndroidSafeDelete(unittest.TestCase):
    def _build_env(self, root):
        uh = os.path.join(root, "home")
        lib = os.path.join(uh, "Könyvtár")
        wd = os.path.join(root, "var_lib_waydroid")
        ex = os.path.join(root, "extra_images")
        sd = os.path.join(root, "state")
        wd_data = os.path.join(uh, ".local", "share", "waydroid")
        apps = os.path.join(uh, ".local", "share", "applications")
        chrom = os.path.join(uh, ".config", "chromium")
        cfg_dir = os.path.join(uh, ".config", "pi5-touch-home")
        thumbs = os.path.join(uh, ".cache", "pi5-touch-home", "thumbs")
        for p in (
            os.path.join(lib, "Dokumentumok"),
            os.path.join(wd, "images"),
            os.path.join(wd, "cache_http"),
            ex,
            sd,
            os.path.join(wd_data, "data", "media", "0", "Könyvtár"),
            apps,
            chrom,
            cfg_dir,
            thumbs,
        ):
            os.makedirs(p, exist_ok=True)
        with open(os.path.join(lib, "Dokumentumok", "recept.txt"), "wb") as f:
            f.write(b"titkos-recept-1234")
        with open(os.path.join(wd, "images", "system.img"), "wb") as f:
            f.write(b"S" * 1000)
        with open(os.path.join(wd, "cache_http", "partial.part"), "wb") as f:
            f.write(b"P" * 500)
        with open(os.path.join(ex, "vendor.img"), "wb") as f:
            f.write(b"V" * 300)
        with open(os.path.join(apps, "waydroid.com.google.android.youtube.desktop"), "w") as f:
            f.write("[Desktop Entry]\nName=YouTube\n")
        with open(os.path.join(apps, "org.gnome.Calculator.desktop"), "w") as f:
            f.write("[Desktop Entry]\nName=Számológép\n")
        with open(os.path.join(chrom, "Preferences"), "w") as f:
            f.write("{}")
        with open(os.path.join(cfg_dir, "settings.json"), "w") as f:
            f.write('{"tiles": []}')
        with open(os.path.join(thumbs, "waydroid.com.test.png"), "wb") as f:
            f.write(b"PNG")
        with open(os.path.join(thumbs, "chromium.png"), "wb") as f:
            f.write(b"PNG")
        for fn in ("android", "waydroid-tuned", "android-init-pending", "android-init.status"):
            with open(os.path.join(sd, fn), "w") as f:
                f.write("x")
        mi = os.path.join(root, "mountinfo")
        with open(mi, "w") as f:
            f.write("1 0 8:1 / / rw - ext4 /dev/sda1 rw\n")
        return uh, lib, wd, ex, sd, wd_data, apps, chrom, cfg_dir, thumbs, mi

    def test_normal_delete_preserves_library_and_linux_apps(self):
        with tempfile.TemporaryDirectory() as root:
            uh, lib, wd, ex, sd, wd_data, apps, chrom, cfg_dir, thumbs, mi = self._build_env(root)
            before_lib = _sha256_tree(lib)
            est = android_setup.estimate_android_bytes(uh, wd, ex, mountinfo_path=mi)
            self.assertGreaterEqual(est, 1800)

            freed = android_setup.delete_android_files(uh, wd, ex, sd, mountinfo_path=mi, lib_dir=lib)
            self.assertGreaterEqual(freed, 1800)
            self.assertFalse(os.path.exists(wd))
            self.assertFalse(os.path.exists(ex))
            self.assertFalse(os.path.exists(wd_data))
            self.assertFalse(os.path.exists(os.path.join(apps, "waydroid.com.google.android.youtube.desktop")))
            self.assertTrue(os.path.exists(os.path.join(apps, "org.gnome.Calculator.desktop")))
            self.assertTrue(os.path.exists(os.path.join(chrom, "Preferences")))
            self.assertTrue(os.path.exists(os.path.join(cfg_dir, "settings.json")))
            self.assertFalse(os.path.exists(os.path.join(thumbs, "waydroid.com.test.png")))
            self.assertTrue(os.path.exists(os.path.join(thumbs, "chromium.png")))
            self.assertTrue(os.path.isfile(os.path.join(sd, "android-disabled")))
            self.assertFalse(os.path.exists(os.path.join(sd, "android")))
            self.assertEqual(_sha256_tree(lib), before_lib)

    def test_busy_mount_aborts_without_deleting_anything(self):
        with tempfile.TemporaryDirectory() as root:
            uh, lib, wd, ex, sd, wd_data, _apps, _chrom, _cfg_dir, _thumbs, mi = self._build_env(root)
            before_lib = _sha256_tree(lib)
            mp = os.path.join(wd_data, "data", "media", "0", "Könyvtár").replace(" ", "\\040")
            with open(mi, "a", encoding="utf-8") as f:
                f.write(f"99 1 8:1 / {mp} rw - ext4 /dev/sda1 rw\n")
            with self.assertRaises(android_setup.DownloadError) as ctx:
                android_setup.delete_android_files(uh, wd, ex, sd, mountinfo_path=mi, lib_dir=lib)
            self.assertEqual(ctx.exception.code, "mount_busy")
            self.assertTrue(os.path.exists(os.path.join(wd, "images", "system.img")))
            self.assertTrue(os.path.exists(os.path.join(sd, "android")))
            self.assertEqual(_sha256_tree(lib), before_lib)

    def test_unreadable_mountinfo_fails_closed(self):
        with tempfile.TemporaryDirectory() as root:
            uh, lib, wd, ex, sd, _wd_data, _apps, _chrom, _cfg_dir, _thumbs, _mi = self._build_env(root)
            before_lib = _sha256_tree(lib)
            with self.assertRaises(android_setup.DownloadError) as ctx:
                android_setup.delete_android_files(
                    uh, wd, ex, sd, mountinfo_path=os.path.join(root, "does-not-exist"), lib_dir=lib,
                )
            self.assertEqual(ctx.exception.code, "mount_check_failed")
            self.assertTrue(os.path.exists(os.path.join(wd, "images", "system.img")))
            self.assertEqual(_sha256_tree(lib), before_lib)

    def test_symlink_never_followed(self):
        with tempfile.TemporaryDirectory() as root:
            uh, lib, wd, ex, sd, wd_data, _apps, _chrom, _cfg_dir, _thumbs, mi = self._build_env(root)
            before_lib = _sha256_tree(lib)
            link_path = os.path.join(wd_data, "data", "media", "0", "evil_link")
            try:
                os.symlink(lib, link_path)
            except OSError:
                self.skipTest("symlink nem támogatott ebben a környezetben")
            android_setup.delete_android_files(uh, wd, ex, sd, mountinfo_path=mi, lib_dir=lib)
            self.assertEqual(_sha256_tree(lib), before_lib)


if __name__ == "__main__":
    unittest.main()
