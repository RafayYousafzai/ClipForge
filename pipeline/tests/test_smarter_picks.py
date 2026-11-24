import re
import subprocess
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from clipforge.edit import edit_words
from clipforge.select_clips import marked_transcript, prepare_clips, review_clips
from clipforge.signals import detect_reactions


class SmarterPicksTest(unittest.TestCase):
    def reactions(self, seconds: int, bursts: list[tuple[float, float, int]],
                  words: list[dict] | None = None) -> list[tuple[float, float]]:
        rate = 1000
        samples = np.full(rate * seconds, 1000, dtype="<i2")
        for start, end, level in bursts:
            samples[round(start * rate):round(end * rate)] = level
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audio.wav"
            with wave.open(str(path), "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", ""))
                wav.writeframes(samples.tobytes())
            return detect_reactions(path, words or [])

    def test_reaction_threshold_duration_speech_and_strength(self) -> None:
        bursts = [(10, 11, 2199), (20, 21, 2200), (30, 30.5, 4000),
                  (45, 53, 3000), (70, 78.25, 5000), (90, 91, 6000)]
        self.assertEqual(self.reactions(100, bursts, [{"start": 90, "end": 91}]),
                         [(45, 53), (20, 21)])

    def test_merge_before_density_check_and_never_across_speech(self) -> None:
        bursts = [(10, 11, 3000), (12.75, 14, 3000), (16, 17, 3000)]
        self.assertEqual(self.reactions(60, bursts), [(10, 14), (16, 17)])
        self.assertEqual(self.reactions(59, bursts), [])
        self.assertEqual(self.reactions(90, bursts, [{"start": 12, "end": 12.1}]),
                         [(10, 11), (12.75, 14), (16, 17)])

    def test_transcript_caps_markers_by_strength_then_orders_by_time(self) -> None:
        bursts = [(i * 30 + 10, i * 30 + 11, 3000 + i) for i in range(61)]
        ranked = self.reactions(61 * 30, bursts)
        transcript = marked_transcript([], ranked, 0, 61 * 30)
        starts = [float(t) for t in re.findall(r"\[([\d.]+)\] \(LIKELY AUDIENCE", transcript)]
        self.assertEqual(starts, [lo for lo, _, _ in bursts[1:]])

    @patch("clipforge.select_clips.ask_claude")
    def test_parallel_review_retries_and_preserves_order(self, ask: Mock) -> None:
        gate = threading.Barrier(5, timeout=5)
        attempts = [0] * 6
        picks = [{"title": f"title{i}", "start": 1, "end": 3} for i in range(6)]

        def editor(prompt: str, schema: dict, model: str, *, timeout: int) -> dict:
            index = next(i for i, pick in enumerate(picks) if pick["title"] in prompt)
            attempts[index] += 1
            self.assertEqual((model, timeout), ("sonnet", 180))
            if index < 5 and attempts[index] == 1:
                gate.wait()
            if index == 0 or (index == 1 and attempts[index] == 1):
                raise subprocess.TimeoutExpired("claude", timeout)
            return {"boundary_reason": "Setup through payoff.", "keep": index != 2, "start": 2, "end": 3}

        ask.side_effect = editor
        progress = Mock()
        result = review_clips(picks, [], [], "sonnet", False, 1, 5, progress)
        self.assertEqual(attempts, [2, 2, 1, 1, 1, 1])
        self.assertEqual(result[0], {**picks[0], "boundary_reason":
                                     "Editor unavailable. Kept the original selection boundaries."})
        self.assertEqual([(p["title"], p["start"]) for p in result[1:]],
                         [(f"title{i}", 2) for i in (1, 3, 4, 5)])
        self.assertEqual([c.args for c in progress.call_args_list], [(i, 6) for i in range(1, 7)])

    @patch("clipforge.select_clips.ask_claude")
    def test_review_with_context_then_snap_and_keep_reaction(self, ask) -> None:
        words = [{"text": text, "start": t, "end": t + 2} for text, t in
                 [("outside", 0), ("setup", 22), ("hook", 40), ("payoff", 50), ("later", 80)]]
        pick = {"title": "story", "score": 90, "start": 40, "end": 55}
        edit = {"boundary_reason": "Hook through reaction.", "start": 40.1, "end": 53, "keep": True, "teaser": {"start": 50.1, "end": 52}}
        ask.side_effect = [edit, {**edit, "keep": False}]
        reactions = [(52, 54)]
        reviewed = review_clips([pick, pick], words, reactions, "opus", True, 10, 20)
        self.assertEqual(len(reviewed), 1)
        prompt, _, model = ask.call_args.args
        self.assertEqual(model, "opus")
        self.assertIn("[52.0] (LIKELY AUDIENCE REACTION 2.0s)", prompt)
        self.assertIn("[22.0] setup", prompt)
        self.assertNotIn("[0.0] outside", prompt)
        self.assertNotIn("later", prompt)
        clip, = prepare_clips(reviewed, words, 82, 1, reactions)
        self.assertEqual(clip["teaser"], {"start": 50, "end": 52})
        self.assertEqual(clip["boundary_reason"], "Hook through reaction.")
        self.assertEqual(clip["end"], 53)
        self.assertEqual(clip["start"], 40)

    def test_natural_story_length_and_hard_limits(self) -> None:
        for max_len, seconds, keep in [(45, 18, True), (45, 55, True), (45, 10, True),
                                       (45, 9.9, False), (45, 67.5, True), (45, 67.6, False),
                                       (90, 120, True), (90, 120.1, False)]:
            with self.subTest(max_len=max_len, seconds=seconds):
                end = 20 + seconds
                words = [{"text": text, "start": start, "end": stop} for text, start, stop in
                         [("Before.", 16, 19), ("Setup.", 20, 21), ("Payoff.", end - 1, end),
                          ("After.", end + 1, end + 2)]]
                pick = {"title": "Story", "score": 90, "start": 20.1, "end": end - 0.1}
                clips = prepare_clips([pick], words, end + 3, 1, max_len=max_len)
                self.assertEqual([(c["start"], c["end"]) for c in clips], [(20, end)] if keep else [])

    def test_teaser_precedes_jumpcut_story_and_repeats_caption(self) -> None:
        words = [{"text": "hook", "start": 10, "end": 11},
                 {"text": "payoff", "start": 14, "end": 16}]
        spans, captions = edit_words(words, 10, 16.5, [(11, 14)], english=True,
                                     teaser={"start": 14, "end": 16})
        self.assertEqual(spans, [(420, 480), (300, 335), (415, 495)])
        self.assertEqual([w["text"] for w in captions], ["payoff", "hook", "payoff"])
        self.assertEqual([(w["start"], w["end"]) for w in captions[:2]], [(0, 2), (2, 3)])
        self.assertAlmostEqual(captions[-1]["start"], 100 / 30, places=5)

    @patch("clipforge.select_clips.ask_claude")
    def test_batched_review_caches_individually_and_falls_back(self, ask: Mock) -> None:
        picks = [{"title": f"clip{i}", "start": i * 30.0 + 10.0, "end": i * 30.0 + 25.0} for i in range(10)]

        def respond(prompt: str, schema: dict, model: str, *, timeout: int) -> dict:
            if "reviews" in schema["properties"]:
                if "clip5" in prompt:
                    raise RuntimeError("transient batch failure")
                return {"reviews": [
                    {"id": j, "start": picks[j]["start"] + 1.0, "end": picks[j]["end"] - 1.0,
                     "keep": j != 2, "boundary_reason": f"batch {j}"}
                    for j in range(5)
                ]}
            idx = next(i for i, p in enumerate(picks) if p["title"] in prompt)
            return {"start": picks[idx]["start"] + 2.0, "end": picks[idx]["end"] - 1.0,
                    "keep": True, "boundary_reason": f"fallback {idx}"}

        ask.side_effect = respond
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            result = review_clips(picks, [], [], "sonnet", False, 10, 30, cache=cache)
            self.assertEqual(len(result), 9)
            self.assertEqual(result[0]["start"], 11.0)
            self.assertEqual(result[4]["start"], picks[5]["start"] + 2.0)
            # Second call is 100% satisfied from per-candidate disk cache.
            ask.reset_mock()
            cached = review_clips(picks, [], [], "sonnet", False, 10, 30, cache=cache)
            ask.assert_not_called()
            self.assertEqual(cached, result)
