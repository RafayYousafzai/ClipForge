import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clipforge.captions import apply_emphasis, assess_words, normalize_words, proofread_captions, reliable_captions
from clipforge.edit import edit_words, insert_replay


def word(text: str, start: float, end: float, probability: float | None = None) -> dict:
    w = {"text": text, "start": start, "end": end}
    if probability is not None:
        w["probability"] = probability
    return w


class CaptionQualityTest(unittest.TestCase):
    def test_stock_phrases_and_loops(self) -> None:
        for phrase in ["Thank you.", "Thanks for watching!", "Subscribe", "♪", "[Music]",
                       "go GO go!", "yes we can YES we can yes we can"]:
            words = [word(t, i / 10, (i + 1) / 10, .99) for i, t in enumerate(phrase.split())]
            self.assertEqual(reliable_captions(assess_words(words), [])[0], [], phrase)
        texts = "thank you for coming".split()
        kept, _ = reliable_captions(assess_words([word(t, i, i + 1) for i, t in enumerate(texts)]), [])
        self.assertEqual([w["text"] for w in kept], texts)
        self.assertEqual([w["chunkStart"] for w in kept], [True, False, True, False])

    def test_clip_gate_boundaries_ignore_silence_and_unknown_confidence(self) -> None:
        words = [word("first", 1, 1.3, .45), word("second", 1.3, 1.7, .75),
                 word("elsewhere", 20, 21.3)]
        def kept() -> list[dict]:
            return reliable_captions(assess_words(words), [])[0]
        self.assertEqual(len(kept()), 2)  # 35% of speech, mean .60
        words[-1]["end"] += .01
        self.assertFalse(kept())
        words.pop()
        words[1]["probability"] = .74
        self.assertFalse(kept())
        words[0]["probability"] = .449
        words[1]["probability"] = .99
        self.assertFalse(kept())  # surviving word was spoken beside the rejected one
        del words[0]["probability"], words[1]["probability"]
        self.assertEqual(len(kept()), 2)

    def test_singletons_need_isolation_and_confidence(self) -> None:
        for prob, expected in [(None, False), (.799, False), (.8, True)]:
            kept, _ = reliable_captions(assess_words([word("Wow!", 0, 1.2, prob)]), [])
            self.assertEqual(bool(kept), expected)
        self.assertFalse(reliable_captions(assess_words([word("I!", 0, .3, .99)]), [])[0])
        words = assess_words([word("wow", 0, .5, .99), word("really", .5, 1, .99)])
        self.assertEqual(reliable_captions(words, [15])[0], [])

    def test_source_duration_survives_trimming_and_replay(self) -> None:
        words = assess_words([word("noise", 0, 2, .99), word("all", 4, 4.2, .9),
                              word("clear", 4.2, 5, .9)])
        spans, mapped = edit_words(words, 1.8, 6, [], english=False)
        _, mapped, _ = insert_replay(spans, mapped, 4.5, False)
        kept, _ = reliable_captions(mapped, [96, 156])
        self.assertEqual([w["text"] for w in kept], ["all", "clear"])
        self.assertAlmostEqual(kept[-1]["end"] - kept[-1]["start"], .8)

    def test_normalize_words_merges_subwords_and_trims_stretched_short_word(self) -> None:
        raw = [
            word("J", 1.0, 1.2, 0.8),
            word("-Mac,", 1.2, 1.4, 0.7),
            word("passed", 1.5, 1.9, 0.99),
            word("a", 1.9, 3.0, 0.99),
            word("test", 3.0, 3.3, 0.99),
        ]
        normalized = normalize_words(raw)
        self.assertEqual([w["text"] for w in normalized], ["J-Mac,", "passed", "a", "test"])
        self.assertAlmostEqual(normalized[0]["end"], 1.4)
        self.assertLessEqual(normalized[2]["end"] - normalized[2]["start"], 0.46)

    def test_apply_emphasis_single_and_multiword_phrases(self) -> None:
        src = [word("Hell", 0, .2), word("yeah!", .2, .5), word("That", .5, .7), word("was", .7, .9),
               word("too", .9, 1.1), word("damn", 1.1, 1.3), word("easy.", 1.3, 1.6)]
        disp = [w.copy() for w in src]
        apply_emphasis(src, disp, ["hell yeah!", "too damn easy"])
        self.assertEqual([w["marked"] for w in disp], [True, True, False, False, True, True, True])

    @patch("clipforge.captions.ask_claude")
    def test_proofread_captions_caches_and_falls_back_on_mismatch(self, ask) -> None:
        words = [word("my", 0, .2), word("subber", .2, .5), word("left", .5, .8), word("me", .8, 1.0)]
        ask.return_value = {"labels": ["My", "subtitler", "left", "me."]}
        with tempfile.TemporaryDirectory() as folder:
            cleaned = proofread_captions(words, {"title": "Subtitler", "hook": "Left me"}, Path(folder))
            self.assertEqual([w["text"] for w in cleaned], ["My", "subtitler", "left", "me."])
            # Second call hits disk cache.
            cleaned2 = proofread_captions(words, {"title": "Subtitler", "hook": "Left me"}, Path(folder))
            self.assertEqual(cleaned2, cleaned)
            ask.assert_called_once()
        ask.reset_mock()
        ask.return_value = {"labels": ["too", "short"]}
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(proofread_captions(words, {}, Path(folder)), words)
