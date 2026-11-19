import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from clipforge.edit import edit_words
from clipforge.select_clips import prepare_clips, review_clips
from clipforge.signals import detect_reactions


class SmarterPicksTest(unittest.TestCase):
    def test_wordless_loudness_and_sustained_speech_peaks(self) -> None:
        rate = 16000
        tone = np.sin(2 * np.pi * 440 * np.arange(rate * 20) / rate)
        amplitude = np.full(rate * 20, 2000)
        amplitude[rate * 7:rate * 8] = 6000
        amplitude[rate * 11:rate * 11 + rate // 2] = 6000
        amplitude[rate * 19:] = 0
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audio.wav"
            with wave.open(str(path), "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", ""))
                wav.writeframes((amplitude * tone).astype("<i2").tobytes())
            words = [{"start": 0, "end": 17}, {"start": 18, "end": 19}]
            self.assertEqual(detect_reactions(path, words), [(7, 8), (17, 18)])

    @patch("clipforge.select_clips.ask_claude")
    def test_review_with_context_then_snap_and_keep_reaction(self, ask) -> None:
        words = [{"text": text, "start": t, "end": t + 2} for text, t in
                 [("outside", 0), ("setup", 22), ("hook", 40), ("payoff", 50), ("later", 80)]]
        pick = {"title": "story", "score": 90, "start": 40, "end": 55}
        edit = {"start": 40.1, "end": 53, "keep": True, "teaser": {"start": 50.1, "end": 52}}
        ask.side_effect = [edit, {**edit, "keep": False}]
        reactions = [(52, 54)]
        reviewed = review_clips([pick, pick], words, reactions, "opus", True, 10, 20)
        self.assertEqual(len(reviewed), 1)
        prompt, _, model = ask.call_args.args
        self.assertEqual(model, "opus")
        self.assertIn("[52.0] (LIKELY AUDIENCE REACTION 2.0s)", prompt)
        self.assertIn("[22.0] setup", prompt)
        self.assertNotIn("outside", prompt)
        self.assertNotIn("later", prompt)
        clip, = prepare_clips(reviewed, words, 82, 1, reactions)
        self.assertEqual(clip["teaser"], {"start": 50, "end": 52})
        self.assertEqual(clip["end"], 53)
        self.assertLess(clip["start"], 40)

    def test_teaser_precedes_jumpcut_story_and_repeats_caption(self) -> None:
        words = [{"text": "hook", "start": 10, "end": 11},
                 {"text": "payoff", "start": 14, "end": 16}]
        spans, captions = edit_words(words, 10, 16.5, [(11, 14)], english=True,
                                     teaser={"start": 14, "end": 16})
        self.assertEqual(spans, [(420, 480), (300, 335), (415, 495)])
        self.assertEqual([w["text"] for w in captions], ["payoff", "hook", "payoff"])
        self.assertEqual([(w["start"], w["end"]) for w in captions[:2]], [(0, 2), (2, 3)])
        self.assertAlmostEqual(captions[-1]["start"], 100 / 30, places=5)
