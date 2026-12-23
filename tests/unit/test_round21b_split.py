"""21/B: osztott nézetben minden ablakfajta pontosan kitölti a helyét, mind a négy méretnél."""
import unittest
import xml.etree.ElementTree as ET

import _helpers  # noqa: F401  # a src/ útvonala

import design
import settings
import splitter


class TestSplitFillsScreen(unittest.TestCase):
    def test_every_window_kind_fills_its_place_at_all_sizes(self):
        for w, h in ((1280, 720), (1920, 1080)):
            for f, _name in settings.SIZE_STEPS:
                s = w / 1920 * f
                m = design.wm_metrics(s)
                dock, div = 56, design.dp(splitter.DIV_DP, s)
                xml = splitter.keybinds_xml(w, h, dock, m["bar"], m["border"], div)
                for kb in ET.fromstring(f"<k>{xml}</k>").iter("keybind"):  # noqa: S314  # saját kimenet
                    num = int(kb.get("key")[-1]) - 1
                    if num >= 6:
                        continue
                    ratio, right = splitter.RATIOS[num % 3], num >= 3
                    x_div = int(round(ratio * w)) - div // 2
                    place = (w - x_div - div) if right else x_div
                    self.check(kb, place, h - dock, m)

    def check(self, kb, width, height, m):
        outer = next(a for a in kb.findall("action") if a.get("name") == "If")
        self.assertEqual(outer.find("query").get("decoration"), "none")
        inner = outer.find("else/action")
        self.assertEqual(inner.find("query").get("decoration"), "border")
        b2 = 2 * m["border"]
        for node, extra_w, extra_h in ((outer.find("then/action"), 0, 0),
                                       (inner.find("then/action"), b2, b2),
                                       (inner.find("else/action"), b2, b2 + m["bar"])):
            self.assertEqual(node.get("name"), "ResizeTo")
            self.assertEqual((int(node.get("width")) + extra_w, int(node.get("height")) + extra_h),
                             (width, height))


if __name__ == "__main__":
    unittest.main()
