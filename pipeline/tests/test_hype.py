import json
import re
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from clipforge import cli, hype, media
from clipforge.edit import insert_replay
from clipforge.select_clips import gaming_windows, select_clips


class HighlightsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def video(self, filters: str, duration: int) -> Path:
        src = self.root / "gaming.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=black:s=160x90:r=8:d={duration}",
                        "-vf", filters, "-c:v", "libx264", "-crf", "0", str(src)], check=True)
        return src

    def test_audio_video_peaks_mask_and_cache(self) -> None:
        # Camera flash at 4s, shout at 12s, broadband game sound + screen flash at 23s.
        src = self.video("drawbox=0:0:32:18:white:t=fill:enable='between(t,4,4.5)',"
                         "drawbox=color=white:t=fill:enable='between(t,23,23.5)'", 30)
        audio = self.root / "audio.wav"
        samples = np.zeros(30 * 16000, dtype="<i2")
        samples[12 * 16000:13 * 16000] = 20000 * np.sin(2 * np.pi * 200 * np.arange(16000) / 16000)
        samples[23 * 16000:24 * 16000] = np.random.default_rng(1).integers(-20000, 20000, 16000)
        with wave.open(str(audio), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(samples.tobytes())
        words = [{"text": "Bhai!", "start": 12, "end": 13}]
        cache = self.root / "hype.json"
        scenes = [{"start": 0, "end": 30, "facecam": [0, 0, .21, .21]}]
        with patch.object(hype.facecam, "clip_plan", return_value=scenes):
            data = hype.analyze(src, audio, words, 30, None, cache)
        self.assertEqual(len(data["curve"]), 60)
        self.assertEqual(max(data["curve"][7:11]), 0)
        peaks = {int(p["time"]): p for p in data["peaks"]}
        self.assertIn("loud reaction", peaks[12]["reason"])
        self.assertNotIn("game burst", peaks[12]["reason"])
        self.assertIn("game burst", peaks[23]["reason"])
        self.assertIn("motion/flash", peaks[23]["reason"])
        self.assertGreaterEqual(peaks[23]["score"], .9)
        self.assertTrue(8 <= 23 - peaks[23]["start"] <= 20)
        self.assertTrue(2 <= peaks[23]["end"] - 23 <= 5)
        clip = {"start": 22, "end": 27}
        hype.annotate([clip], data)
        self.assertFalse(any(a <= 23 < b for a, b in clip["quietMotion"]))
        with patch.object(hype, "visual_motion") as decoder:
            self.assertEqual(hype.analyze(src, audio, words, 30, None, cache), data)
            decoder.assert_not_called()

    def test_chat_formats_and_optional_signals(self) -> None:
        twitch = {"comments": [{"content_offset_seconds": 20, "message": {"body": "KEKW"}}] * 8}
        # Exercise the streaming parser with metadata spanning multiple read buffers.
        path = self.root / "chat.json"
        path.write_text(json.dumps({"metadata": "x" * 80000, **twitch}, indent=2))
        counts, emotes = hype.chat_counts(path, 60)
        self.assertEqual((counts.sum(), emotes[40]), (8, 8))
        action = {"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {
                  "message": {"runs": [{"emoji": {"emojiId": "LOL"}}]}}}}}
        replay = {"replayChatItemAction": {"actions": [action, action], "videoOffsetTimeMsec": "20000"}}
        path.write_text((json.dumps(replay) + "\n") * 4 + "broken row\n")
        np.testing.assert_array_equal(hype.chat_counts(path, 60), (counts, emotes))
        with patch.object(hype.facecam, "clip_plan", side_effect=ValueError), \
                patch.object(hype, "visual_motion", side_effect=OSError):
            result = hype.analyze(self.root / "none", self.root / "none", [], 30, path, self.root / "cached.json")
        self.assertEqual(result["peaks"][0]["chatRate"], 8)
        self.assertEqual(result["peaks"][0]["score"], 1)
        self.assertIsNone(result["motion"])

    def test_url_chat_failure_and_cached_success(self) -> None:
        url = "https://example.org/vod"
        with patch.object(hype.subprocess, "run", side_effect=subprocess.TimeoutExpired("yt-dlp", 180)):
            self.assertIsNone(hype.fetch_chat(url, self.root))

        def download(command: list[str], **kwargs: object) -> None:
            self.assertIn("--skip-download", command)
            self.assertEqual(command[command.index("--sub-langs") + 1], "live_chat")
            self.assertEqual(command[-2:], ["--", url])
            template = Path(command[command.index("-o") + 1])
            template.with_name("source.live_chat.json").write_text("{}")

        with patch.object(hype.subprocess, "run", side_effect=download) as fetch:
            path = hype.fetch_chat(url, self.root)
            self.assertEqual(path.read_text(), "{}")
            self.assertEqual(hype.fetch_chat(url, self.root), path)
            fetch.assert_called_once()

    def test_eight_hour_chunk_budget_local_markers_and_final_rank(self) -> None:
        duration = 8 * 3600
        windows = gaming_windows(duration)
        self.assertLessEqual(len(windows), 20)
        self.assertEqual((windows[0][0], windows[-1][1]), (0, duration))
        self.assertTrue(all(b - a <= 1530 for a, b in windows))
        self.assertTrue(all(left[1] - right[0] == 90 for left, right in zip(windows, windows[1:])))
        words = [{"text": "Commentary " * 12 + ".", "start": i, "end": i + 1} for i in range(duration)]
        peaks = [{"time": i, "score": .99 if i % 1440 == 1200 else .5, "reason": "chat",
                  "start": i - 12, "end": i + 3, "chatRate": 45} for i in range(0, duration, 10)]
        import threading
        lock = threading.Lock()
        calls = []
        suggestion = {"count": 2, "vibe": "action", "why": "Two clutch wins"}

        def editor(prompt: str, schema: dict, model: str) -> dict:
            self.assertLess(len(prompt), 21500)
            if "ranked" in schema["properties"]:
                self.assertNotIn("Commentary", prompt)
                return {"ranked": [19, 0], "suggested": suggestion}
            markers = re.findall(r"\[([\d.]+)\] \(HYPE", prompt)
            self.assertEqual(len(markers), 60)
            t0 = float(markers[0])
            lo, hi = next((a, b) for a, b in windows if a <= t0 < b and (f"[{a + 1200:.1f}] (HYPE 0.99" in prompt))
            self.assertIn(f"[{lo + 1200:.1f}] (HYPE 0.99", prompt)
            self.assertIn("(CHAT SPIKE 45 msg/s)", prompt)
            self.assertTrue(all(lo <= float(t) < hi for t in markers))
            with lock:
                calls.append(prompt)
            return {"clips": [{"title": "Win", "reason": "Payoff", "score": 88, "start": lo + 10, "end": lo + 30}],
                    "suggested": suggestion}

        with patch("clipforge.select_clips.ask_claude", side_effect=editor):
            picks = select_clips(words, 25, 20, 45, "opus", "", gaming=True, peaks=peaks,
                                 duration=duration, suggested={})
        self.assertEqual(len(calls), 20)
        self.assertEqual([p["start"] for p in picks], [windows[-1][0] + 10, 10])

    def test_replay_audio_crossfades_keep_the_edit_clock(self) -> None:
        src = self.root / "tone.mp4"
        out = self.root / "cut.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:r=30:d=5",
                        "-f", "lavfi", "-i", "sine=f=200:r=48000:d=5", "-c:a", "aac", str(src)], check=True)
        media.cut_edits(src, [(0, 90), (54, 90), (90, 150)], out, 1)
        pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(out), "-map", "0:a:0",
                                       "-f", "f32le", "-ar", "48000", "-ac", "1", "-"])
        samples = np.frombuffer(pcm, dtype="<f4")

        def level(t: float) -> float:
            window = samples[round(t * 48000):round(t * 48000) + 480]
            return float(np.sqrt(np.mean(window ** 2)))

        normal = level(2.5)
        self.assertAlmostEqual(level(4) / normal, .15, delta=.02)
        for start, end, direction in [(2.88, 3, -1), (5, 5.12, 1)]:
            levels = [level(t) / normal for t in np.linspace(start, end - .01, 5)]
            self.assertTrue(all(direction * (b - a) > .10 for a, b in zip(levels, levels[1:])), levels)
        self.assertAlmostEqual(level(5.14) / normal, 1, delta=.03)
        self.assertAlmostEqual(media.probe(out)["duration"], 7, places=3)
        self.assertAlmostEqual(len(samples) / 48000, 7, delta=.025)  # AAC packet padding

    def test_nonverbal_analysis_and_replay_render_timeline(self) -> None:
        src = self.video("drawbox=color=white:t=fill:enable='between(t,10,10.5)'", 16)
        events = self.root / "events.jsonl"
        work = self.root / "work"
        cache = work / f"gaming-{cli.file_id(src)}"
        pick = {"start": 1, "end": 15, "title": "Flash", "hook": "Blink", "emphasis": [],
                "score": 95, "reason": "Action", "reaction_moments": []}

        def editor(prompt: str, schema: dict, model: str, **kwargs: int) -> dict:
            self.assertIn("(HYPE", prompt)
            if "keep" in schema["properties"]:
                return {"start": 1, "end": 15, "keep": True, "boundary_reason": "Full payoff"}
            return {"clips": [pick], "suggested": {"count": 1, "vibe": "action", "why": "Flash"},
                    "moment_map": [{"start": 0, "scores": {v: 80 for v in cli.moments.GAMING_VIBES[1:]},
                                    "summary": "A flash"}]}

        args = ["clipforge", str(src), "--content", "gaming", "--progress-file", str(events)]
        self.enterContext(patch.object(cli, "WORK_DIR", work))
        self.enterContext(patch.object(cli, "RENDER_DIR", self.root / "render"))
        with patch("clipforge.select_clips.ask_claude", side_effect=editor), patch.object(sys, "argv", [*args, "--select-only"]):
            cli.main()
        snapshot = json.loads((cache / "clips.json").read_text())
        candidate = snapshot["clips"][0]
        self.assertEqual(candidate["sparkline"], json.loads(events.read_text().splitlines()[-1])["candidates"][0]["sparkline"])
        self.assertTrue(candidate["hypePeaks"])
        self.assertEqual(candidate["start"], 1)
        out = self.root / "out"
        for replay, expected in [("--replays", 16), ("--no-replays", 14)]:
            def movie(command: list[str], _progress: object) -> None:
                props = json.loads(Path(next(x[8:] for x in command if x.startswith("--props="))).read_text())
                info = media.probe(cli.RENDER_DIR / "public" / props["videoSrc"])
                self.assertAlmostEqual(info["duration"], expected, places=2)
                self.assertEqual(props["durationSec"], expected)
                self.assertEqual(props["hypeFrames"], [270])
                self.assertEqual(props.get("replayFrames"), [285, 345] if replay == "--replays" else None)
                Path(command[4]).touch()
            with patch.object(sys, "argv", [*args, "--only", "1", "--no-jumpcuts", replay, "--out-dir", str(out)]), \
                    patch.object(cli, "render_movie", side_effect=movie):
                cli.main()

        spans, words, slow = insert_replay([(90, 120), (300, 600)], [
            {"text": "before", "start": 1, "end": 2}, {"text": "peak", "start": 5, "end": 5.5},
            {"text": "after", "start": 8, "end": 9}], 14, True)
        self.assertEqual((spans[slow], [(w["start"], w["end"]) for w in words]),
                         ((399, 435), [(1, 2), (5, 5.5), (10, 11)]))

    def test_talk_hype_skips_facecam_and_uses_keyframe_motion(self) -> None:
        src = self.video("drawbox=color=white:t=fill:enable='between(t,4,5)'", 8)
        audio = self.root / "talk.wav"
        with wave.open(str(audio), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(np.zeros(8 * 16000, dtype="<i2").tobytes())
        with patch.object(hype.facecam, "clip_plan", side_effect=AssertionError("should skip on talk")), \
                patch.object(hype, "visual_motion", side_effect=AssertionError("should use keyframes on talk")):
            data = hype.analyze(src, audio, [], 8, None, self.root / "talk-hype.json", gaming=False)
        self.assertEqual(len(data["curve"]), 16)
        self.assertIsNotNone(data["motion"])
        self.assertEqual(len(data["motion"]), 16)
