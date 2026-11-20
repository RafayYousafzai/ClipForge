import json
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import soundfile as sf
import torch

from clipforge import cli, preferences, reframe, transcribe, voice
from clipforge.select_clips import select_clips


class AudioIntelligenceTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.audio = self.root / "audio.wav"

    def test_non_speech_energy(self) -> None:
        t = np.arange(4 * voice.RATE) / voice.RATE
        syllables = .2 * np.sin(2 * np.pi * 800 * t) * (np.sin(2 * np.pi * 3 * t) > .2)
        sf.write(self.audio, syllables, voice.RATE)
        self.assertFalse(voice.noisy_mix(self.audio))
        sf.write(self.audio, syllables + .3 * np.sin(2 * np.pi * 6000 * t), voice.RATE)
        self.assertTrue(voice.noisy_mix(self.audio))
        sf.write(self.audio, np.zeros_like(t), voice.RATE)
        self.assertFalse(voice.noisy_mix(self.audio))

    def test_separation_fallback_chunk_stitch_and_atomic_cache(self) -> None:
        data = np.random.default_rng(0).uniform(-.5, .5, 35 * voice.RATE + 1)
        sf.write(self.audio, data, voice.RATE)
        vocals = self.root / "vocals.wav"

        def chunk(model: Mock, samples: np.ndarray, device: str) -> np.ndarray:
            if device == "mps":
                raise NotImplementedError("unsupported operator")
            return samples / 2

        report = Mock()
        load = self.enterContext(patch.object(voice, "_load_demucs"))
        self.enterContext(patch.object(torch.backends.mps, "is_available", return_value=True))
        with patch.object(voice, "_vocal_chunk", side_effect=RuntimeError("device error")):
            with self.assertRaisesRegex(RuntimeError, "device error"):
                voice.separate(self.audio, vocals, report)
            self.assertFalse(vocals.exists())
        with patch.object(voice, "_vocal_chunk", side_effect=chunk) as apply:
            self.assertEqual(voice.separate(self.audio, vocals, report), vocals)
            self.assertEqual(voice.separate(self.audio, vocals, report), vocals)
            self.assertEqual([c.args[2] for c in apply.call_args_list], ["mps", "cpu", "cpu"])
        self.assertEqual(load.call_count, 2)
        self.assertEqual(report.call_count, 2)
        result, rate = sf.read(vocals)
        self.assertEqual(rate, voice.RATE)
        np.testing.assert_allclose(result, data / 2, atol=.00005)

    def test_diarization_uses_speech_windows_and_keeps_word_timing(self) -> None:
        data = np.zeros(voice.RATE * 8)
        data[:2 * voice.RATE] = data[6 * voice.RATE:] = .4
        data[3 * voice.RATE:5 * voice.RATE] = -.4
        sf.write(self.audio, data, voice.RATE)
        words = [{"start": start, "end": start + 2, "text": "turn", "probability": .9} for start in [0, 3, 6]]

        def encode(batch: torch.Tensor) -> torch.Tensor:
            self.assertEqual(batch.shape[1], voice.WINDOW)
            self.assertTrue((batch.abs() > .39).all())  # no windows over the long pauses
            positive = batch.mean(1) > 0
            return torch.stack([positive, ~positive], dim=1).float()

        with patch.object(voice, "_encoder") as encoder:
            encoder.return_value.encode_batch.side_effect = encode
            result = voice.diarize(self.audio, words)
        self.assertEqual(result, [{**w, "speaker": n} for w, n in zip(words, [1, 2, 1])])
        self.assertEqual(transcribe.to_timed_lines(result), "[0.0] S1: turn\n[3.0] S2: turn\n[6.0] S1: turn")
        np.testing.assert_array_equal(voice.speaker_labels(np.ones((3, 2))), [1, 1, 1])
        self.assertEqual(len(set(voice.speaker_labels(np.eye(9)))), 6)

    def test_speaker_cooccurrence_resolves_ambiguous_lips(self) -> None:
        frames = []
        for i in range(40):
            faces = {}
            for k in (1, 2):
                moving = (i < 12 and k == 2) or (20 <= i < 32 and k == 1)
                faces[k] = reframe.Face(k / 3, .5, .2, .2, .08 * (i % 2) if moving else 0.)
            frames.append(faces)
        words = [{"start": 0, "end": 2, "speaker": 1}, {"start": 2, "end": 4, "speaker": 2}]
        votes = reframe.winners(frames, np.ones(40), words)
        self.assertEqual([votes[17], votes[37]], [2, 1])
        del frames[17][2]
        self.assertIsNone(reframe.winners(frames, np.ones(40), words)[17])

    def test_preferences_learn_only_shown_candidates_and_blend_ai_score(self) -> None:
        path = self.root / "preferences.json"
        pool = [{"start": 0, "end": 24, "score": 84, "title": "Clutch", "sparkline": [.95]},
                {"start": 60, "end": 110, "score": 88, "title": "Tutorial", "sparkline": [.05]}]
        sections = [{"start": 0, "end": 55, "scores": {"action": 90}},
                    {"start": 55, "end": 115, "scores": {"educational": 85}}]
        preferences.Profile.load(path).rank(pool, sections, [(3., 4.), (8., 10.)])
        self.assertEqual(pool[0]["features"], {"vibes": {"action": 90}, "length": 24, "hype": .95,
                                               "reactions": 2, "keywords": ["clutch"]})
        for i in range(10):
            preferences.record(path, str(i), pool, [1])
        preferences.record(path, "0", pool, [1])
        profile = preferences.Profile.load(path)
        self.assertEqual(profile.picks, 10)
        self.assertEqual(sum(map(len, json.loads(path.read_text()).values())), 20)
        summary = profile.summary()
        self.assertIn("This user tends to pick:", summary)
        self.assertIn("skips:", summary)
        profile.rank(pool, sections, [])
        self.assertEqual([clip["title"] for clip in pool], ["Clutch", "Tutorial"])
        for clip in pool:
            self.assertLessEqual(abs(clip["score"] - .7 * clip["ai_score"]), 30)
        simple = preferences.Profile(10, {"higher hype": 1.}, 0.)
        simple.rank(pool, [], [])
        self.assertAlmostEqual(pool[0]["score"], .7 * 84 + 30 / (1 + np.exp(-.95)), places=2)
        with patch("clipforge.select_clips.ask_claude", return_value={"clips": []}) as ask:
            select_clips([{"start": 0, "end": 1, "text": "Hello", "speaker": 1}], 1, 15, 30,
                         "opus", "", preference=summary)
        self.assertIn(summary, ask.call_args.args[0])
        self.assertIn("[0.0] S1: Hello", ask.call_args.args[0])
        preferences.record(path, "0", pool, [2])
        self.assertEqual(preferences.Profile.load(path).picks, 11)

    def test_legacy_transcript_gains_labels_without_whisper(self) -> None:
        src = self.root / "game.mp4"
        src.touch()
        work = self.root / "work"
        cache = work / f"game-{cli.file_id(src)}" / "en" / "words.json"
        cache.parent.mkdir(parents=True)
        words = [{"text": "Hello", "start": 0., "end": 1.}]
        cache.write_text(json.dumps(words))
        vocals = cache.parents[1] / "vocals.wav"
        vocals.touch()
        self.enterContext(patch.object(cli, "WORK_DIR", work))
        self.enterContext(patch.object(cli.media, "probe", return_value={"duration": 5}))
        self.enterContext(patch.object(cli.media, "extract_audio", side_effect=lambda _, dst: dst.touch()))
        self.enterContext(patch.object(cli.signals, "detect_reactions", return_value=[]))
        self.enterContext(patch.object(cli.hype, "analyze", return_value={"peaks": []}))
        self.enterContext(patch.object(voice, "separate", side_effect=AssertionError))
        encoder = self.enterContext(patch.object(voice, "diarize", return_value=[{**words[0], "speaker": 1}]))
        whisper = Mock()
        self.enterContext(patch.dict(sys.modules, mlx_whisper=whisper))
        self.enterContext(patch("clipforge.select_clips.ask_claude", return_value={
            "clips": [], "suggested": {"count": 0, "why": "Quiet", "vibe": "auto"},
            "moment_map": [{"start": 0, "scores": dict.fromkeys(cli.moments.GAMING_VIBES[1:], 0), "summary": "Quiet"}]}))
        with patch.object(sys, "argv", ["clipforge", str(src), "--content", "gaming", "--lang", "en", "--select-only"]):
            cli.main()
            cli.main()
        whisper.transcribe.assert_not_called()
        encoder.assert_called_once_with(vocals, words)
        self.assertEqual(json.loads(cache.read_text())[0]["speaker"], 1)

    def test_cli_routes_vocals_to_whisper_and_mix_to_highlight_detection(self) -> None:
        src = self.root / "video.mp4"
        src.write_bytes(b"synthetic source")
        work = self.root / "work"
        self.enterContext(patch.object(cli, "WORK_DIR", work))
        self.enterContext(patch.object(cli.media, "probe", return_value={"duration": 20}))
        self.enterContext(patch.object(cli.media, "extract_audio", side_effect=lambda _, dst:
                                      sf.write(dst, np.zeros(voice.RATE), voice.RATE)))
        mix_paths: list[Path] = []
        def reactions(path: Path, words: list[dict]) -> list:
            mix_paths.append(path)
            return []
        self.enterContext(patch.object(cli.signals, "detect_reactions", side_effect=reactions))
        hype = self.enterContext(patch.object(cli.hype, "analyze", return_value={"peaks": []}))

        def separate(audio: Path, out: Path, report: Callable[[], None]) -> Path:
            report()
            out.write_bytes(audio.read_bytes())
            return out

        split = self.enterContext(patch.object(voice, "separate", side_effect=separate))
        labels = self.enterContext(patch.object(voice, "diarize", side_effect=lambda _, words:
                                               [{**w, "speaker": 1} for w in words]))
        whisper = Mock()
        whisper.transcribe.return_value = {"segments": [{"words": [{"start": 0, "end": 1, "word": "Hello"}]}]}
        self.enterContext(patch.dict(sys.modules, mlx_whisper=whisper))
        self.enterContext(patch("clipforge.select_clips.ask_claude", return_value={
            "clips": [], "suggested": {"count": 0, "vibe": "auto", "why": "Quiet"}, "moment_map": [
                {"start": 0, "summary": "Hello", "scores": dict.fromkeys(cli.VIBES[1:], 2)}]}))
        for case, content, mode, noisy, expected in [
                ("game", "gaming", "auto", False, "vocals.wav"), ("noise", "talk", "auto", True, "vocals.wav"),
                ("force", "talk", "always", False, "vocals.wav"), ("clean", "talk", "auto", False, "audio.wav"),
                ("mix", "gaming", "never", True, "audio.wav")]:
            with self.subTest(case=case), patch.object(voice, "noisy_mix", return_value=noisy):
                # Record the tenth pick between independent analyses to exercise the chip threshold.
                history = work / "preferences.json"
                work.mkdir(exist_ok=True)
                demo = [{"start": 0, "end": 12, "title": "Laugh"}, {"start": 20, "end": 60, "title": "Story"}]
                if case == "game":
                    for i in range(9):
                        preferences.record(history, str(i), demo, [1])
                elif case == "noise":
                    preferences.record(history, "9", demo, [1])
                video = src.with_stem(case)
                video.write_bytes(src.read_bytes())
                events = self.root / "events.jsonl"
                with patch.object(sys, "argv", ["clipforge", str(video), "--select-only", "--lang", "en",
                                                "--content", content, "--separate", mode, "--progress-file", str(events)]):
                    cli.main()
                    self.assertEqual(Path(whisper.transcribe.call_args.args[0]).name, expected)
                    self.assertEqual(labels.call_args.args[0].name, expected)
                    self.assertEqual(mix_paths[-1], hype.call_args.args[1])
                    self.assertEqual(mix_paths[-1].name, "audio.wav")
                    records = [json.loads(line) for line in events.read_text().splitlines()]
                    self.assertEqual(next(r["tuned"] for r in records if r["stage"] == "pick"), case != "game")
                    messages = [r["message"] for r in records]
                    self.assertEqual("Separating voice from game sound…" in messages, expected == "vocals.wav")
                    calls = (whisper.transcribe.call_count, split.call_count, labels.call_count)
                    cli.main()
                    self.assertEqual(calls, (whisper.transcribe.call_count, split.call_count, labels.call_count))
