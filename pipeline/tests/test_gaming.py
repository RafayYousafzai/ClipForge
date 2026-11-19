import json
import sys
import subprocess
import tempfile
import unittest
from importlib.metadata import distribution
from pathlib import Path
from unittest.mock import patch

import numpy as np

from clipforge import cli, facecam, media


class GamingLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.stream = cls.root / "capture.mp4"
        cls.mixed = cls.root / "mixed.mp4"
        cls.game = cls.root / "no-camera.mp4"
        cls.chat = cls.root / "interview.mp4"
        portrait = distribution("matplotlib").locate_file("matplotlib/mpl-data/sample_data/grace_hopper.jpg")

        def fixture(path: Path, graph: str, duration: int) -> None:
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=12",
                            "-loop", "1", "-framerate", "12", "-i", str(portrait), "-filter_complex", graph,
                            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                            "-map", "[out]", "-map", "2:a", "-t", str(duration), "-c:v", "libx264", "-preset", "ultrafast",
                            "-pix_fmt", "yuv420p", str(path)], check=True)

        cam = "[1:v]scale=128:150,crop=128:96:0:4,drawbox=color=white:t=3"
        fixture(cls.stream, cam + "[cam];[0:v][cam]overlay=8:8[out]", 3)
        fixture(cls.mixed, cam + ",split=2[a][b];[0:v][a]overlay=8:8:enable='lt(t,2)'[left];"
                "[left][b]overlay=504:256:enable='between(t,2,4)'[game];"
                "[1:v]crop=400:225:68:110,scale=640:360[portrait];"
                "[game][portrait]overlay=enable='gte(t,5)'[out]", 7)
        fixture(cls.chat, "[1:v]crop=400:225:68:110,scale=640:360[out]", 2)
        fixture(cls.game, "[0:v]null[out]", 2)

    def test_source_decision_and_cached_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            content, reason = facecam.content_type(self.stream, work, "auto")
            self.assertEqual(content, "gaming", reason)
            with patch.object(facecam, "sample_video", side_effect=AssertionError):
                self.assertEqual(facecam.content_type(self.stream, work, "auto"), (content, reason))
                self.assertEqual(facecam.content_type(self.stream, work, "talk")[0], "talk")
        for src in (self.chat, self.game):
            with tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(facecam.content_type(src, Path(tmp), "auto")[0], "talk")
        for filename, title, expected in [("COD_highlights.mp4", "", "gaming"),
                                          ("recording.mp4", "Minecraft live", "gaming"),
                                          ("codec.mp4", "", "talk")]:
            with tempfile.TemporaryDirectory() as tmp, patch.object(media, "probe", return_value={"title": title}), \
                    patch.object(facecam, "sample_video", return_value=[]):
                self.assertEqual(facecam.content_type(Path(filename), Path(tmp), "auto")[0], expected)

    def test_camera_moves_disappears_and_switches_to_speaker(self) -> None:
        cache = self.root / "scenes.json"
        duration = 7.
        info = media.probe(self.mixed)
        talk = {"segments": [{"start": 0, "end": duration, "layout": "single", "cropX": .42}]}
        with patch.object(cli.reframe, "track", return_value=talk) as tracker:
            vertical = cli.layout_props(self.mixed, info, duration, [], [], "gaming", "vertical", cache, None)
            shots = vertical["segments"]
            self.assertEqual([s["layout"] for s in shots], ["stack", "stack", "gameplay", "single"])
            self.assertEqual(vertical["format"], "vertical")
            self.assertEqual(shots[-1]["cropX"], .42)
            for s, expected in zip(shots, [(8, 8, 128, 96), (504, 256, 128, 96)]):
                for value, truth, size in zip(s["facecam"], expected, (640, 360, 640, 360)):
                    self.assertAlmostEqual(value * size, truth, delta=10)
            self.assertEqual(shots[0]["start"], 0)
            self.assertEqual(shots[-1]["end"], duration)
            self.assertEqual([s["end"] for s in shots[:-1]], [s["start"] for s in shots[1:]])
            with patch.object(facecam, "sample_video", side_effect=AssertionError):
                for fmt, final in [("landscape", "full"), ("square", "single")]:
                    props = cli.layout_props(self.mixed, info, duration, [], [], "gaming", fmt, cache, None)
                    self.assertEqual(props["format"], fmt)
                    self.assertEqual([s["layout"] for s in props["segments"]], ["pip", "pip", "gameplay", final])
            self.assertEqual(tracker.call_count, 2)

    def test_unavailable_detection_and_invalid_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "scenes.json"
            cache.write_text(json.dumps({"duration": 2, "scenes": [{"layout": "stack"}]}))
            with patch.object(facecam, "sample_video", side_effect=ValueError("decoder unavailable")):
                props = cli.layout_props(self.game, media.probe(self.game), 2, [], [], "gaming", "vertical", cache, None)
            self.assertEqual(props["segments"], [{"start": 0., "end": 2, "layout": "gameplay", "fit": "contain"}])

    def test_cached_cli_reaches_renderer_with_selected_format(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work" / f"capture-{cli.file_id(self.stream)}"
            work.mkdir(parents=True)
            (work / "words.json").write_text('[{"text":"hello","start":0,"end":2}]')
            pick = {"title": "Play", "hook": "Hello", "score": 80, "reason": "A moment", "emphasis": [],
                    "start": 0, "end": 2, "teaser": {"start": 2, "end": 3}}
            (work / "clips.json").write_text(json.dumps({"clips": [pick], "settings": [9, True, "en", False]}))
            args = ["clipforge", str(self.stream), "--only", "1", "--format", "square", "--content", "gaming",
                    "--out-dir", str(root / "out"), "--progress-file", str(root / "progress"), "--no-jumpcuts"]

            def movie(command: list[str], _progress: object) -> None:
                props_file = next(arg.removeprefix("--props=") for arg in command if arg.startswith("--props="))
                props = json.loads(Path(props_file).read_text())
                self.assertEqual(props["format"], "square")
                self.assertEqual(props["segments"][0]["layout"], "pip")
                self.assertEqual(props["cutFrames"], [30])
                self.assertEqual(props["segments"][-1]["end"], 3)
                self.assertTrue((root / "render/public" / props["videoSrc"]).is_file())
                Path(command[4]).touch()

            with patch.object(sys, "argv", args), patch.object(cli, "WORK_DIR", work.parent), \
                    patch.object(cli, "RENDER_DIR", root / "render"), patch.object(cli, "render_movie", side_effect=movie):
                cli.main()
            self.assertTrue((root / "out/01-play.mp4").is_file())
            self.assertGreater((root / "out/01.poster.jpg").stat().st_size, 0)

    def test_visual_classification_needs_majority_and_external_motion(self) -> None:
        gray = np.zeros((90, 160), dtype=np.uint8)
        motion = np.full_like(gray, 80)
        cam = (.05, .05, .04, .08)
        samples = [facecam.Sample(i, [cam] if i < 6 else [], gray, motion) for i in range(10)]
        self.assertEqual(facecam.classify(samples)[0], "gaming")
        samples[0].faces = []
        self.assertEqual(facecam.classify(samples)[0], "talk")
        samples[0].faces = [cam, (.3, .1, .4, .7)]
        self.assertEqual(facecam.classify(samples)[0], "talk")
        samples[0].faces = [cam]
        motion[:] = 0
        motion[5:12, 8:14] = 100
        self.assertEqual(facecam.classify(samples)[0], "talk")

    def test_remotion_crop_geometry_and_replay_chunking(self) -> None:
        renderer = cli.ROOT / "render"
        test = self.root / "timeline.test.cjs"
        subprocess.run([str(renderer / "node_modules/.bin/esbuild"), "tests/timeline.test.ts",
                        "--bundle", "--platform=node", f"--outfile={test}"], cwd=renderer, check=True)
        subprocess.run(["node", "--test", str(test)], check=True)

    def test_word_repeated_by_replay_has_distinct_caption_intervals(self) -> None:
        spans, mapped, slow_index = cli.insert_replay([(118 * 30, 156 * 30)], [
            {"text": "first", "start": 4.16, "end": 4.28},
            {"text": "went", "start": 4.28, "end": 6.0}], 123.5, False)
        self.assertEqual(slow_index, 1)
        self.assertEqual(spans[0][1] - spans[0][0], 180)
        self.assertEqual([(w["start"], w["end"]) for w in mapped if w["text"] == "went"],
                         [(4.28, 6.0), (6.0, 8.0)])

    def test_motion_only_follows_sustained_activity(self) -> None:
        motion = np.zeros((90, 180), dtype=np.uint8)
        motion[:, -20:] = 255
        samples = [facecam.Sample(i, [], motion, motion) for i in range(4)]
        samples.append(facecam.Sample(4, [], motion, np.zeros_like(motion)))
        points = facecam.action_crop(samples, None)["positions"]
        self.assertEqual([p["cropX"] for p in points], [.5, .5, .58, .58, .5])

    def test_motion_spread_and_borderless_crop(self) -> None:
        samples = facecam.sample_video(self.game, 10)
        for sample in samples:
            sample.motion[:] = 64
        self.assertEqual(facecam.plan(samples, 2)[0]["fit"], "contain")
        for sample in samples:
            sample.motion[:] = 0
            sample.motion[:, 180:198] = 64
        self.assertEqual(facecam.plan(samples, 2)[0]["fit"], "crop")
        gray = np.zeros((180, 320), dtype=np.uint8)
        face = (.02, .04, .035, .09)
        self.assertEqual(facecam.refine(face, gray), facecam.webcam_box(face, gray.shape))
