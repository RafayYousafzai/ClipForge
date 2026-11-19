import unittest

from clipforge.captions import assess_words, reliable_captions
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
