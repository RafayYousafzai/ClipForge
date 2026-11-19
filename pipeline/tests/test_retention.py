import tempfile
import wave
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from clipforge.captions import localize
from clipforge.transcribe import resolve_language, transcribe
from clipforge.edit import FPS, edit_words
from clipforge.select_clips import prepare_clips, select_clips


def word(text: str, start: float, end: float) -> dict:
    return {"text": text, "start": start, "end": end}


class RetentionTest(unittest.TestCase):
    def test_cuts_remap_by_actual_kept_frames(self) -> None:
        words = [word("first", 10, 10.3), word("quiet", 11.6, 12), word("last", 13.7, 14)]
        spans, result = edit_words(words, 10, 14, [(10.3, 13.7)], english=True)
        self.assertEqual(len(spans), 3)
        self.assertEqual([w["text"] for w in result], ["first", "quiet", "last"])
        for i, (source, edited) in enumerate(zip(words, result)):
            self.assertLessEqual(spans[i][0] / FPS, source["start"])
            self.assertGreaterEqual(spans[i][1] / FPS, source["end"])
            offset = (spans[i][0] - sum(b - a for a, b in spans[:i])) / FPS
            for edge in ("start", "end"):
                self.assertAlmostEqual(source[edge] - offset, edited[edge], places=5)
        for i in range(2):
            self.assertGreaterEqual(spans[i][1] / FPS - words[i]["end"], 0.15 - 1e-8)
            self.assertGreaterEqual(words[i + 1]["start"] - spans[i + 1][0] / FPS, 0.15 - 1e-8)

    def test_loud_untranscribed_audio_and_mid_sentence_fillers_survive(self) -> None:
        words = [word("well", 0, 0.3), word("um", 0.3, 0.6), word("yes", 3, 4)]
        for silence in ([], [(1, 1.7)]):
            self.assertEqual(edit_words(words, 0, 4, silence, english=True), ([(0, 4 * FPS)], words))

    def test_only_isolated_english_fillers_are_removed(self) -> None:
        words = [word("um", 1, 1.3)]
        silence = [(0, 1), (1.3, 2.3)]
        for english, expected in [(True, []), (False, ["um"])]:
            _, mapped = edit_words(words, 0, 2.3, silence, english=english)
            self.assertEqual([w["text"] for w in mapped], expected)
        _, mapped = edit_words(words, 0, 2.3, silence[:1], english=True)
        self.assertEqual([w["text"] for w in mapped], ["um"])

    def test_auto_threshold_overlap_cap_and_fallback(self) -> None:
        words = [word("hi", i * 12, i * 12 + 10) for i in range(12)]
        picks = [{**w, "score": 85 - i} for i, w in enumerate(words)]
        self.assertEqual(len(prepare_clips(picks + picks, words, 144, None)), 10)
        self.assertEqual(len(prepare_clips(picks[-2:], words, 144, None)), 1)
        self.assertEqual(prepare_clips([picks[-1]], words, 144, None)[0]["score"], 74)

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

    @patch("clipforge.captions.ask_claude")
    def test_label_count_mismatch_keeps_native_words(self, ask) -> None:
        words = [word("क्या", 0, 0.4), word("really", 0.5, 1)]
        ask.return_value = {"labels": ["kya"]}
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(localize(words, "roman", Path(directory)), words)
        ask.assert_called_once()

    def test_language_vote_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio = root / "audio.wav"
            with wave.open(str(audio), "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", ""))
                for second in range(120):
                    wav.writeframes(second.to_bytes(2, "little") * 16000)
            for last_hi, expected in [(-0.1, ("hi", True)), (-0.5, ("en", False))]:
                # The first window favors Hindi by mean score, the second favors English.
                scores = [[-0.5], [-0.3, -0.3], [-0.1], [-4], [-0.5], [last_hi]]
                whisper = Mock()
                whisper.transcribe.side_effect = [
                    {"segments": [{"avg_logprob": score} for score in window]} for window in scores
                ]
                cache = root / f"{last_hi}.json"
                with patch.dict("sys.modules", mlx_whisper=whisper):
                    self.assertEqual(resolve_language(audio, cache), expected)
                    self.assertEqual(resolve_language(root / "removed.wav", cache), expected)
                calls = whisper.transcribe.call_args_list
                self.assertEqual([call.kwargs["language"] for call in calls], ["en", "hi"] * 3)
                for call, start in zip(calls, [15, 15, 45, 45, 75, 75]):
                    samples = call.args[0]
                    self.assertEqual(len(samples), 30 * 16000)
                    self.assertEqual(samples[0] * 32768, start)

    def test_cached_words(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio = root / "removed.wav"
            cache = root / "hi" / "words.json"
            cache.parent.mkdir()
            cache.write_text('[]')
            self.assertEqual(transcribe(audio, cache, "hi"), [])
