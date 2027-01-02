"""75/2: a YouTube-bővítmény korlátja a kijelző valódi felbontását követi; a nagyítás nem téveszti meg."""
import json
import os
import shutil
import subprocess
import unittest

import _helpers

NODE = shutil.which("node") or shutil.which("nodejs")
INJECT = os.path.join(_helpers.SRC, "yt-ext", "inject.js")
# A lap hamis környezete; a lépések sorban: képernyőméret, majd egy új videó indulása
HARNESS = """
const vm = require("vm"), fs = require("fs");
const [file, raw] = process.argv.slice(1), steps = JSON.parse(raw), out = [], store = {};
let onState = null, quality = "hd2160", range = null;
const player = { setPlaybackQualityRange: (_a, b) => { range = b; }, getPlaybackQuality: () => quality,
  setPlaybackQuality: (q) => { quality = q; }, addEventListener: (_n, f) => { onState = f; } };
const g = { screen: {}, devicePixelRatio: 1, navigator: { mediaCapabilities: { decodingInfo: async () => ({ supported: true }) } },
  MediaSource: { isTypeSupported: () => true }, document: { getElementById: () => player },
  localStorage: { setItem: (k, v) => { store[k] = v; } }, setTimeout: () => 1, clearTimeout: () => {},
  addEventListener: () => {}, setInterval: () => { throw new Error("időzítő"); } };
g.window = g;
const size = (s) => { g.screen.width = s.w; g.screen.height = s.h; g.devicePixelRatio = s.dpr; };
(async () => {
  size(steps[0]);
  vm.runInNewContext(fs.readFileSync(file, "utf8"), g);
  for (const s of steps) {
    size(s);
    quality = "hd2160";
    onState(-1);
    const can = async (w, h, c) => (await g.navigator.mediaCapabilities.decodingInfo({ video: { width: w, height: h, contentType: c } })).supported;
    const vp9 = 'video/webm; codecs="vp9"';
    out.push({ range, quality, stored: JSON.parse(JSON.parse(store["yt-player-quality"]).data).quality,
      p720: await can(1280, 720, vp9), p1080: await can(1920, 1080, vp9), p1440: await can(2560, 1440, vp9),
      av1: await can(1280, 720, 'video/mp4; codecs="av01.0.05M.08"'),
      av1src: g.MediaSource.isTypeSupported('video/mp4; codecs="av01.0.05M.08"'), vp9src: g.MediaSource.isTypeSupported(vp9) });
  }
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(NODE, "nincs node")
class YouTubeLimitTest(unittest.TestCase):
    def play(self, *screens):
        steps = [{"w": w, "h": h, "dpr": dpr} for w, h, dpr in screens]
        r = subprocess.run([NODE, "-e", HARNESS, INJECT, json.dumps(steps)], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def check(self, got, height):
        name = f"hd{height}"
        self.assertEqual((got["range"], got["quality"], got["stored"]), (name, name, height))
        self.assertEqual((got["p720"], got["p1080"], got["p1440"]), (True, height == 1080, False))
        self.assertEqual((got["av1"], got["av1src"], got["vp9src"]), (False, False, True), "AV1 tiltva, VP9 marad")

    def test_follows_the_screen(self):
        # A Chromiumban mért értékek: a screen a felbontás, a devicePixelRatio a felületméret és a nagyítás szorzata
        for what, screen, height in (("720p", (1280, 720, 1.0312), 720), ("FullHD", (1920, 1080, 1.55), 1080),
                                     ("4K", (3840, 2160, 3.1), 1080), ("FullHD, 125%", (1920, 1080, 1.9375), 1080),
                                     ("720p, 200%", (1280, 720, 2.0624), 720), ("álló FullHD", (1080, 1920, 1.5), 1080),
                                     ("köztes", (1600, 900, 1.3), 720), ("ismeretlen", (0, 0, 1), 720)):
            with self.subTest(what):
                self.check(self.play(screen)[0], height)

    def test_next_video_after_a_resolution_change(self):
        up, down = self.play((1280, 720, 1.0312), (1920, 1080, 1.55), (1280, 720, 1.0312))[1:]
        self.check(up, 1080)
        self.check(down, 720)


if __name__ == "__main__":
    unittest.main()
