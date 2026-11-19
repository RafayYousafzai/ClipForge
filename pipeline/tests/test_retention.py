import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clipforge.captions import localize
from clipforge.edit import FPS, edit_words
from clipforge.select_clips import prepare_clips, select_clips


def word(text: str, start: float, end: float) -> dict:
    return {"text": text, "start": start, "end": end}


class RetentionTest(unittest.TestCase):
    def test_cuts_remap_by_actual_kept_frames(self) -> None:
        words = [word("मतलब", 10, 10.25), word("मतलब,", 10.25, 10.6),
                 word("um!", 10.6, 11), word("now", 11.8, 12.15), word("yes", 12.4, 12.55)]
        spans, result = edit_words(words, 9.99, 13)
        self.assertEqual(len(spans), 2)
        self.assertEqual([w["text"] for w in result], ["मतलब", "now", "yes"])
        self.assertLessEqual(spans[0][1], 10.25 * FPS + 1)
        offset = (spans[1][0] - spans[0][1] + spans[0][0]) / FPS
        for source, edited in zip(words[-2:], result[-2:]):
            for edge in ("start", "end"):
                self.assertAlmostEqual(source[edge] - offset, edited[edge], places=5)
        self.assertEqual(edit_words([word("Hmm.", 0, 1)], 0, 1), ([], []))

    def test_auto_threshold_overlap_cap_and_fallback(self) -> None:
        words = [word("hi", i, i + 0.4) for i in range(12)]
        picks = [{**w, "score": 85 - i} for i, w in enumerate(words)]
        self.assertEqual(len(prepare_clips(picks + picks, words, 12, None)), 8)
        self.assertEqual(len(prepare_clips(picks[-2:], words, 12, None)), 1)
        self.assertEqual(prepare_clips([picks[-1]], words, 12, None)[0]["score"], 74)

    @patch("clipforge.select_clips.ask_claude")
    def test_chunk_overlap_and_preference(self, ask) -> None:
        ask.return_value = {"clips": [{"score": 80}]}
        words = [word(f"beat{i}.", i, i + 1) for i in range(0, 3701, 30)]
        select_clips(words, None, 20, 60, "opus", "comedy")
        prompts = [call.args[0] for call in ask.call_args_list]
        self.assertEqual(len(prompts), 4)
        self.assertTrue(all("User preference, follow if reasonable: comedy" in p for p in prompts))
        self.assertTrue(all("[1110.0] beat1110." in p for p in prompts[:2]))
        ask.reset_mock()
        select_clips(words[:101], None, 20, 60, "opus", "")
        ask.assert_called_once()

    @patch("clipforge.captions.ask_claude")
    def test_transliteration_cache_and_timing(self, ask) -> None:
        words = [word("क्या", 0, 0.4), word("बात", 0.45, 0.8)]
        ask.return_value = {"labels": ["kya", "baat"]}
        with tempfile.TemporaryDirectory() as directory:
            for _ in range(2):
                result = localize(words, "roman", Path(directory))
                self.assertEqual(result[1], word("baat", 0.45, 0.8))
            ask.assert_called_once()
            self.assertEqual(localize(words, "native", Path(directory)), words)
