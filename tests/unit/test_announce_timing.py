"""33: a bemondás feliratának időzítése – mondatok, szavak hossza, csendek, haladás, oldalak."""
import array
import random
import unittest

import _helpers  # noqa: F401
import announce_timing as at


def sents(text):
    w = at.split_words(text)
    return [" ".join(x for x, _b in w[a:b]) for a, b in at.sentences(w)]


class SentenceTest(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(sents("Kész a mosás. Ki teregeti ki? Siess! Jó…"),
                         ["Kész a mosás.", "Ki teregeti ki?", "Siess!", "Jó…"])
        self.assertEqual(sents("Azt mondta: „Gyere.” Aztán elment."), ["Azt mondta: „Gyere.”", "Aztán elment."])
        self.assertEqual(sents("Kész. 5 perc múlva indulunk."), ["Kész.", "5 perc múlva indulunk."])
        self.assertEqual(sents("Első sor\nMásodik sor"), ["Első sor", "Második sor"])
        self.assertEqual(sents(""), [])

    def test_not_split(self):
        for t in ("Kb. 25 perc, azaz kb. fél óra.", "Dr. Minta Elemér jön.", "A 3. emeleten, a II. Rákóczi úton.",
                  "Ma 2026. 12. 24. van.", "December 24. Csütörtök.", "Kint 3,5 fok, bent 21.5 fok van.",
                  "A film 20.15-kor kezdődik.", "Tej, kenyér stb. kell.", "J. Kovács hívott.", "A Fő u. 5. alatt."):
            self.assertEqual(sents(t), [t])

    def test_split_after_numbers_that_are_not_ordinals(self):
        self.assertEqual(sents("Most 17:45. Kezdődik a film."), ["Most 17:45.", "Kezdődik a film."])
        self.assertEqual(sents("Kint 3,5. Bent 21."), ["Kint 3,5.", "Bent 21."])
        self.assertEqual(sents("Kell tej stb. Holnap zárva."), ["Kell tej stb.", "Holnap zárva."])


class WeightTest(unittest.TestCase):
    def test_spoken_numbers(self):
        for n, word in ((0, "nulla"), (7, "hét"), (10, "tíz"), (12, "tizenkettő"), (20, "húsz"), (25, "huszonöt"),
                        (78, "hetvennyolc"), (125, "százhuszonöt"), (300, "háromszáz"), (2026, "kettőezerhuszonhat")):
            self.assertEqual(at.number_letters(n), len(word), n)

    def test_written_short_spoken_long(self):
        for short, plain in (("78", "ablak"), ("17:45", "mosógép"), ("3,5", "három"), ("78%", "hetven"), ("kb.", "körül"),
                             ("12.500", "tizen"), ("0612345678", "telefon")):
            self.assertGreater(at.word_letters(short), at.word_letters(plain), short)
        self.assertEqual(at.word_letters("mosás."), 5)
        self.assertEqual(at.word_letters("–"), 1)


def voice(parts, rate=8000):
    """(csend mp, hang mp) párokból beszédszerű zaj, a csendben halk alapzajjal."""
    rnd = random.Random(1)
    out = array.array("h")
    for quiet, loud in parts:
        out.extend(rnd.randint(-25, 25) for _ in range(int(quiet * rate)))
        out.extend(rnd.randint(-6000, 6000) for _ in range(int(loud * rate)))
    return out


class SilenceTest(unittest.TestCase):
    def test_finds_pauses(self):
        dur, sil = at.find_silences(voice([(0.3, 1.0), (0.05, 1.0), (0.4, 1.0), (0.5, 0)]), 8000)
        self.assertAlmostEqual(dur, 4.25, 2)
        self.assertEqual(len(sil), 3, sil)
        for got, want in zip(sil, ((0, 0.3), (2.35, 2.75), (3.75, 4.25)), strict=True):
            self.assertAlmostEqual(got[0], want[0], delta=0.02)
            self.assertAlmostEqual(got[1], want[1], delta=0.02)

    def test_silent_or_empty(self):
        self.assertEqual(at.find_silences(array.array("h"), 8000), (0.0, []))
        self.assertEqual(at.find_silences(array.array("h", [0] * 8000), 8000), (1.0, [(0.0, 1.0)]))


class AlignTest(unittest.TestCase):
    TEXT = "Elkészült a mosás a fürdőben. A szárító 78 százalékon áll, nemsokára végez. Szép napot!"

    def setUp(self):
        self.w = at.split_words(self.TEXT)
        self.s = at.sentences(self.w)

    def align(self, dur, sil):
        got = at.align(self.w, self.s, dur, sil)
        self.assertEqual(got, sorted(got))
        self.assertEqual(len(got), len(self.w))
        return [got[a] for a, _b in self.s], got

    def test_sentence_starts_at_the_end_of_its_silence(self):
        # 0,2 csend, 2 s beszéd, 0,5 csend, 1,8 + vessző + 1,3 beszéd, 0,6 csend, 0,8 beszéd, 0,3 csend
        firsts, words = self.align(7.8, [(0, 0.2), (2.2, 2.7), (4.5, 4.75), (6.05, 6.65), (7.45, 7.8)])
        for got, want in zip(firsts, (0.2, 2.7, 6.65), strict=True):
            self.assertAlmostEqual(got, want, 3)
        self.assertLess(words[-1], 7.45)

    def test_long_comma_pause_is_not_a_sentence(self):
        firsts, _w = self.align(7.8, [(0, 0.2), (2.2, 2.45), (4.25, 4.75), (6.05, 6.4), (7.45, 7.8)])
        self.assertAlmostEqual(firsts[1], 2.45, 3)
        self.assertAlmostEqual(firsts[2], 6.4, 3)

    def test_no_believable_silence_keeps_the_estimate(self):
        firsts, _w = self.align(6.0, [])
        self.assertEqual(firsts[0], 0.0)
        self.assertAlmostEqual(firsts[1] / 6.0, 0.29, delta=0.06)
        firsts2, _w = self.align(6.3, [(0.3, 0.6)])             # rossz helyen lévő csend: nem mondatvég
        self.assertAlmostEqual(firsts2[1], firsts[1] + 0.3, 3)

    def test_silence_only(self):
        self.assertEqual(at.align(self.w, self.s, 2.0, [(0.0, 2.0)]), at.estimate(self.w, self.s))

    def test_many_sentences_stay_quick_and_exact(self):
        text = " ".join(f"Ez a próba {i} mondata, amely elég hosszú." for i in range(40))
        w = at.split_words(text)
        s = at.sentences(w)
        rnd, sil, t, want = random.Random(3), [], 0.0, []
        for a, b in s:
            want.append(t)
            n = sum(at.word_letters(x) for x, _b in w[a:b])
            t += n * 0.07 * rnd.uniform(0.85, 1.15) / 2
            sil.append((t, t + 0.2))
            t += 0.2 + n * 0.07 / 2
            sil.append((t, t + rnd.uniform(0.3, 0.7)))
            t = sil[-1][1]
        got = at.align(w, s, t, sil)
        for (a, _b), x in zip(s, want, strict=True):
            self.assertAlmostEqual(got[a], x, delta=0.05)


class FollowerTest(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.f = at.Follower("Elkészült a mosás. A szárító még megy, kb. 25 perc.", lambda: self.now)

    def run_for(self, seconds):
        end, n = self.now + seconds, 0
        while True:
            wait = self.f.advance()
            n += 1
            if wait is None or self.now + wait > end:
                self.now = end
                return n
            self.now += wait

    def test_estimate_is_about_14_letters_a_second(self):
        w = at.split_words("a" * 70 + " vége")
        self.assertAlmostEqual(at.estimate(w, at.sentences(w))[1], 5.0, delta=0.1)

    def test_wakes_only_for_words(self):
        n = self.run_for(30)
        self.assertEqual(self.f.lit, len(self.f.words))
        self.assertLessEqual(n, len(self.f.words) + 2)
        self.assertIsNone(self.f.advance())

    def test_pause_stops_it(self):
        self.run_for(0.5)
        lit = self.f.lit
        self.f.sync(0.5, self.now, True)
        self.now += 60
        self.assertIsNone(self.f.advance())
        self.assertEqual(self.f.lit, lit)
        self.f.sync(0.5, self.now, False)
        self.run_for(30)
        self.assertEqual(self.f.lit, len(self.f.words))

    def test_never_goes_back(self):
        self.run_for(2.0)
        lit = self.f.lit
        self.assertGreater(lit, 3)
        self.f.sync(0.1, self.now, False)
        self.f.set_audio(30.0, [(0, 0.2), (10, 11)])
        self.f.advance()
        self.assertEqual(self.f.lit, lit)
        self.run_for(9)
        self.assertGreaterEqual(self.f.lit, lit)
        self.run_for(30)
        self.assertEqual(self.f.lit, len(self.f.words))

    def test_catches_up_word_by_word_within_the_sentence(self):
        self.f.advance()
        self.f.sync(3.4, self.now, False)
        seen = []
        for _ in range(12):
            self.f.advance()
            seen.append(self.f.lit)
            self.now += at.CATCH_UP_S
        self.assertEqual(seen[0], 4, "a mostani mondat elejétől")
        self.assertTrue(all(b - a <= 1 for a, b in zip(seen, seen[1:], strict=False)), seen)
        self.assertGreater(seen[-1], 6)


class PageTest(unittest.TestCase):
    def pages(self, text, limit):
        w = at.split_words(text)
        pg = at.pages(w, at.sentences(w), lambda a, b: len(at.join(w, a, b)[0]) <= limit)
        self.assertEqual([i for a, b in pg for i in range(a, b)], list(range(len(w))))
        return pg, [at.join(w, a, b)[0] for a, b in pg]

    def test_splits_at_comma_then_space(self):
        self.assertEqual(self.pages("Egy kettő három, négy öt hat. Hét.", 20)[1], ["Egy kettő három,", "négy öt hat.", "Hét."])
        self.assertEqual(self.pages("Egy kettő három négy öt hat", 16)[1], ["Egy kettő három", "négy öt hat"])
        self.assertEqual(self.pages("a" * 50, 10)[1], ["a" * 50], "egyetlen szót nem bont")

    def test_page_of_the_last_spoken_word(self):
        pg, _t = self.pages("Egy kettő. Három négy.", 99)
        self.assertEqual([at.page_at(pg, n) for n in range(5)], [pg[0]] * 3 + [pg[1]] * 2)

    def test_spans_are_utf8_bytes(self):
        text, spans = at.join(at.split_words("Őz\nfű a"), 0, 3)
        self.assertEqual(text, "Őz\nfű a")
        self.assertEqual([text.encode()[a:b].decode() for a, b in spans], ["Őz", "fű", "a"])


if __name__ == "__main__":
    unittest.main()
