"""Az app_update.py git tree SHA alapú összehasonlításának egységtesztjei (A3)."""
import os
import tempfile
import unittest
from unittest import mock

import _helpers  # noqa: F401
import app_update


class TestAppUpdateTreeCompare(unittest.TestCase):
    def _run_check(self, dev_channel, installed_ver, installed_commit, routes):
        def fake_get(url, timeout=10, etags=None):
            for pat, resp in routes.items():
                if pat in url:
                    return resp
            return 404, None

        with tempfile.TemporaryDirectory() as d:
            vp = os.path.join(d, "VERSION")
            cp = os.path.join(d, "cache.json")
            ep = os.path.join(d, "etag.json")
            with open(vp, "w", encoding="utf-8") as f:
                f.write(f"{installed_ver} {installed_commit} 2026-12-21\n")
            with mock.patch.object(app_update, "_http_get_json", side_effect=fake_get):
                return app_update.check_github(
                    dev_channel=dev_channel,
                    api_base="https://api.example",
                    repo="owner/repo",
                    version_path=vp,
                    cache_path=cp,
                    etag_path=ep,
                    write_cache=False,
                )

    def _plat_ok(self):
        return 200, {"content": "debian-trixie-arm64\n", "encoding": "plain"}

    def test_dev_channel_same_tree_is_up_to_date(self):
        same_tree = "1111111111111111111111111111111111111111"
        res = self._run_check(True, "v0.5.0", "ea1e59a", {
            "/commits/dev": (200, {
                "sha": "5763f32000000000000000000000000000000000",
                "commit": {"message": "main visszavezetése", "tree": {"sha": same_tree},
                           "committer": {"date": "2026-12-21T10:00:00Z"}},
            }),
            "/commits/ea1e59a": (200, {
                "sha": "ea1e59a000000000000000000000000000000000",
                "commit": {"tree": {"sha": same_tree}},
            }),
            "/contents/PLATFORM": self._plat_ok(),
            "/compare/": (200, {"status": "ahead", "ahead_by": 1, "behind_by": 0}),
        })
        self.assertFalse(res["available"])
        self.assertEqual(res["status"], "up_to_date")

    def test_dev_channel_different_tree_offers_update(self):
        res = self._run_check(True, "v0.5.0", "ea1e59a", {
            "/commits/dev": (200, {
                "sha": "abcdef1000000000000000000000000000000000",
                "commit": {"message": "új javítás", "tree": {"sha": "2222222222222222222222222222222222222222"},
                           "committer": {"date": "2026-12-21T12:00:00Z"}},
            }),
            "/commits/ea1e59a": (200, {
                "sha": "ea1e59a000000000000000000000000000000000",
                "commit": {"tree": {"sha": "1111111111111111111111111111111111111111"}},
            }),
            "/contents/PLATFORM": self._plat_ok(),
            "/compare/": (200, {"status": "ahead", "ahead_by": 1, "behind_by": 0}),
        })
        self.assertTrue(res["available"])
        self.assertEqual(res["status"], "update_available")

    def test_stable_channel_same_tree_is_up_to_date(self):
        same_tree = "3333333333333333333333333333333333333333"
        res = self._run_check(False, "v0.5.0", "5763f32", {
            "/releases/latest": (200, {
                "tag_name": "v0.5.0", "body": "kiadás", "published_at": "2026-12-21T10:00:00Z",
            }),
            "/commits/v0.5.0": (200, {
                "sha": "ea1e59a000000000000000000000000000000000",
                "commit": {"tree": {"sha": same_tree}},
            }),
            "/commits/5763f32": (200, {
                "sha": "5763f32000000000000000000000000000000000",
                "commit": {"tree": {"sha": same_tree}},
            }),
            "/contents/PLATFORM": self._plat_ok(),
        })
        self.assertFalse(res["available"])
        self.assertEqual(res["status"], "up_to_date")
        self.assertFalse(res.get("reinstall", False))

    def test_fallback_when_tree_unavailable(self):
        res = self._run_check(True, "v0.5.0", "ea1e59a", {
            "/commits/dev": (200, {
                "sha": "5763f32000000000000000000000000000000000",
                "commit": {"message": "új", "committer": {"date": "2026-12-21T10:00:00Z"}},
            }),
            "/contents/PLATFORM": self._plat_ok(),
            "/compare/": (200, {"status": "ahead", "ahead_by": 1, "behind_by": 0}),
        })
        self.assertTrue(res["available"])
        self.assertEqual(res["status"], "update_available")


if __name__ == "__main__":
    unittest.main()
