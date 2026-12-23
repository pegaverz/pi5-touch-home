"""A config.sh által kiírt sablonok érvényessége (Pi nélkül): labwc rc.xml (a valódi
gyorsbillentyű-blokkal), waybar config.jsonc, YouTube bővítmény manifest.json."""
import io
import json
import os
import re
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr

import _helpers
import settings

CONFIG_SH = os.path.join(_helpers.REPO, "config.sh")
if not os.path.isfile(CONFIG_SH):                       # homokozó a Pi-n
    CONFIG_SH = os.path.join(os.path.dirname(_helpers.SRC), "config.sh")


def template(path):
    with open(CONFIG_SH, encoding="utf-8") as f:
        s = f.read()
    m = re.search(r'(?:cat > |put_file )"\$APP/' + re.escape(path) + r'(?:\.tpl)?"[^\n]*<<\'EOF\'\n(.*?)\nEOF\n',
                  s, re.S)
    if not m:
        raise LookupError(f"a config.sh-ban nincs sablon: {path}")
    return m.group(1)


class TestTemplates(unittest.TestCase):
    def test_rc_xml_with_keybinds(self):
        ns = _helpers.load_defs("launcher.py", ["_KEYBIND_MATCH_RE", "keybinds_xml_for"],
                                extra={"pth_settings": settings})
        apps = [(f"A{i}", "", "", None, m) for i, m in
                enumerate(["*youtube*", None, "chromium*", 'x"<bad>', "waydroid*"])]
        tpl = template("labwc/rc.xml")
        self.assertIn("<!--APP-KEYBINDS-->", tpl)
        with redirect_stderr(io.StringIO()):
            kb = ns["keybinds_xml_for"](apps)
        root = ET.fromstring(tpl.replace("<!--APP-KEYBINDS-->", kb.rstrip()))
        self.assertEqual(root.tag.rsplit("}", 1)[-1], "labwc_config")
        keys = [k.get("key") for k in root.iter() if k.tag.endswith("keybind")]
        self.assertIn("W-1", keys)
        self.assertEqual(len(keys), len(set(keys)), f"ismétlődő gyorsbillentyű: {keys}")

    def test_waybar_config_json(self):
        import design
        cfg = json.loads(template("waybar/config.jsonc"))
        dcfg = design.build_waybar_config(1.0, "left")
        self.assertIsInstance(cfg, dict)
        self.assertEqual(cfg.get("position"), "bottom")
        self.assertEqual(cfg.get("height"), 84)
        self.assertEqual(cfg.get("modules-center"), [])
        self.assertEqual(cfg.get("modules-left"),
                         ["custom/back", "custom/home", "custom/switcher"])
        self.assertEqual(cfg.get("modules-right"),
                         ["custom/close", "custom/kb", "custom/quick"])
        # A config.sh sablonja és a design.py pontosan egyezzen
        for key in ("modules-left", "modules-center", "modules-right", "height"):
            self.assertEqual(cfg.get(key), dcfg.get(key))
        for mod in ("custom/back", "custom/home", "custom/switcher", "custom/kb",
                    "custom/close", "custom/quick"):
            self.assertFalse(cfg[mod]["tooltip"])
        self.assertNotIn("custom/rotate", cfg)
        self.assertEqual(cfg["custom/back"]["format"], "\u200b")
        self.assertEqual(cfg["custom/home"]["format"], "\u200b")
        self.assertNotIn("exec", cfg["custom/home"])
        for wmod in ("custom/switcher", "custom/kb", "custom/close", "custom/quick"):
            self.assertEqual(cfg[wmod]["exec"], dcfg[wmod]["exec"])
            self.assertEqual(cfg[wmod]["restart-interval"], 1)

    def test_rc_xml_switcher_rule(self):
        tpl = template("labwc/rc.xml")
        root = ET.fromstring(tpl.replace("<!--APP-KEYBINDS-->", ""))
        rules = [el for el in root.iter() if el.tag.endswith("windowRule")
                 and el.get("identifier") == "io.pi5touchhome.Launcher"]
        titles = {r.get("title"): r for r in rules}
        self.assertIn("Kezdőképernyő", titles)
        self.assertIn("Appváltó", titles)
        sw_actions = [a.get("name") for a in titles["Appváltó"] if a.tag.endswith("action")]
        self.assertNotIn("ToggleAlwaysOnBottom", sw_actions)

    def test_yt_manifest_json(self):
        with open(os.path.join(_helpers.SRC, "yt-ext", "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
        self.assertEqual(m.get("manifest_version"), 3)


if __name__ == "__main__":
    unittest.main()
