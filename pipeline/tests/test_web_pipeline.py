import json
import sys
import tempfile
import unittest
from collections.abc import Callable
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from clipforge import cli, ops


class WebPipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(cli, "ROOT", self.root))
        self.enterContext(patch.object(cli, "WORK_DIR", self.root / "work"))
        self.enterContext(patch.object(cli, "RENDER_DIR", self.root / "render"))

    def test_streamed_transcript_samples(self) -> None:
        report = Mock()
        output = cli.transcribe.SegmentSamples(report)
        output.write("[00:00.000 --> ")
        output.write("00:02.000] A line as it arrives\n")
        output.write("other output\n[00:02.000 --> 00:03.500] Second line\n")
        self.assertEqual([c.args[0] for c in report.call_args_list], ["A line as it arrives", "Second line"])

    def test_english_gaming_upgrades_transcript_once(self) -> None:
        src = self.root / "game.mp4"
        src.write_bytes(b"stream")
        work = cli.WORK_DIR / f"game-{cli.file_id(src)}"
        (work / "en").mkdir(parents=True)
        legacy = work / "en/words.json"
        legacy.write_text("[]")
        (work / "language-decision.json").write_text('{"v":2,"language":"en","mixed":false}')
        whisper = Mock()
        whisper.transcribe.return_value = {"segments": [{"words": [{"word": "GTA", "start": 0, "end": 1, "probability": .83}]}]}
        self.enterContext(patch.dict(sys.modules, mlx_whisper=whisper))
        self.enterContext(patch.object(cli.media, "probe", return_value={"duration": 10}))
        self.enterContext(patch.object(cli.media, "extract_audio", side_effect=lambda _, dst: dst.touch()))
        self.enterContext(patch.object(cli.signals, "detect_reactions", return_value=[]))
        self.enterContext(patch.object(cli.hype, "analyze", return_value={"peaks": []}))
        self.enterContext(patch("clipforge.select_clips.ask_claude", return_value={
            "clips": [], "suggested": {"count": 0, "vibe": "auto", "why": "Quiet"}, "moment_map": [
                {"start": 0, "summary": "Quiet", "scores": {v: 20 for v in cli.moments.GAMING_VIBES[1:]}}]}))
        self.enterContext(patch.object(sys, "argv", ["clipforge", str(src), "--content", "gaming", "--select-only"]))
        for _ in range(2):
            with redirect_stdout(StringIO()):
                cli.main()
        whisper.transcribe.assert_called_once()
        options = whisper.transcribe.call_args.kwargs
        self.assertEqual(options["path_or_hf_repo"], "mlx-community/whisper-large-v3-mlx")
        self.assertIn("GTA", options["initial_prompt"])
        snapshot = json.loads((work / "clips.json").read_text())
        self.assertEqual(json.loads((work / snapshot["words_file"]).read_text())[0]["text"], "GTA")
        self.assertEqual(json.loads((work / snapshot["words_file"]).read_text())[0]["probability"], .83)
        self.assertEqual(legacy.read_text(), "[]")

    def test_download_reuses_mp4(self) -> None:
        def download(command: list[str], **kwargs: object) -> None:
            self.assertIn("[height<=2160]", command[command.index("-f") + 1])
            self.assertEqual(command[-2:], ["--", "https://example.org/video"])
            Path(command[command.index("-o") + 1].replace("%(ext)s", "mp4")).write_bytes(b"video")

        with patch.object(cli.subprocess, "run", side_effect=download) as call:
            path = cli.download("https://example.org/video")
            self.assertEqual(path.parent, self.root / "input")
            self.assertEqual(path.read_bytes(), b"video")
            self.assertEqual(cli.download("https://example.org/video"), path)
            call.assert_called_once()

    def test_render_events_and_cached_recommendation(self) -> None:
        src = self.root / "talk.mp4"
        src.write_bytes(b"source")
        work = cli.WORK_DIR / f"talk-{cli.file_id(src)}"
        work.mkdir(parents=True)
        (work / "language-decision.json").write_text('{"language":"en","mixed":false}')
        (work / "words.json").write_text('[{"text":"Hello","start":1,"end":12},{"text":"Later","start":15,"end":30}]')
        suggestion = {"count": 1, "vibe": "funny", "why": "Clear punchlines"}
        pick = {"title": "Hello", "hook": "Wait for it", "emphasis": ["Hello"], "start": 1, "end": 12,
                "score": 91, "reason": "Quick payoff"}
        second = {**pick, "title": "Later", "score": 80, "start": 15, "end": 30}
        def respond(prompt: str, schema: dict, model: str, **kwargs: int) -> dict:
            if model == "opus":
                return {"clips": [second, pick], "suggested": suggestion, "moment_map": [
                    {"start": 0, "summary": "Two punchlines", "scores": {v: 80 for v in cli.VIBES[1:]}}]}
            self.assertEqual(model, "sonnet")
            candidate = second if "Later." in prompt else pick
            return {"keep": True, "boundary_reason": "Opening to payoff.", "start": candidate["start"], "end": candidate["end"]}

        ask = self.enterContext(patch("clipforge.select_clips.ask_claude", side_effect=respond))
        self.enterContext(patch.object(cli.media, "probe", return_value={"width": 1920, "height": 1080, "fps": 30, "duration": 31}))
        self.enterContext(patch.object(cli.voice, "diarize", side_effect=lambda _, words: [
            {**word, "speaker": 1} for word in words]))
        audio = self.enterContext(patch.object(cli.media, "extract_audio", side_effect=lambda _, dst: dst.touch()))
        self.enterContext(patch.object(cli.signals, "detect_reactions", return_value=[]))
        self.enterContext(patch.object(cli.media, "cut_edits"))
        poster = self.enterContext(patch.object(cli.media, "write_poster"))
        self.enterContext(patch.object(cli.reframe, "track", return_value={}))
        def movie(command: list[str], on_progress: Callable[[int], None]) -> None:
            self.assertIn("--image-format=jpeg", command)
            self.assertIn("--hardware-acceleration=if-possible", command)
            self.assertIn("--pixel-format=yuv420p", command)
            self.assertIn("--color-space=bt709", command)
            self.assertTrue(any(arg.startswith("--video-bitrate=") for arg in command))
            on_progress(50)
            Path(command[4]).write_bytes(b"movie")

        renderer = self.enterContext(patch.object(cli, "render_movie", side_effect=movie))
        events = self.root / "job/events.jsonl"
        snapshot = events.parent / "clips.json"
        out = self.root / "final"
        args = ["clipforge", str(src), "--progress-file", str(events), "--out-dir", str(out), "--vibe", "funny",
                "--selection-file", str(snapshot), "--no-jumpcuts"]
        for _ in range(2):
            with patch.object(sys, "argv", args + ["--select-only"]), redirect_stdout(StringIO()):
                cli.main()
            lines = [json.loads(line) for line in events.read_text().splitlines()]
            self.assertEqual(lines[-1]["suggested"], suggestion)
            self.assertEqual(lines[-1]["candidates"][0]["index"], 1)
            self.assertGreater(lines[-1]["candidates"][0]["duration"], 0)
            self.assertTrue(any(e.get("snippet") == "Hello Later" for e in lines))
            self.assertEqual(lines[-1]["laugh_count"], 0)
            self.assertFalse(out.exists())
        renderer.assert_not_called()
        # A second analysis may overwrite the shared picks while this job waits.
        shared = (work / "clips.json").read_text()
        (work / "clips.json").write_text("{}")
        for ranks in ("0", "3", "1,1", "a", ""):
            with patch.object(sys, "argv", args + ["--only", ranks]), self.assertRaises(SystemExit):
                cli.main()
        with patch.object(cli.transcribe, "transcribe", side_effect=AssertionError), \
             patch.object(sys, "argv", args + ["--only", "2"]), redirect_stdout(StringIO()):
            cli.main()
        (work / "clips.json").write_text(shared)
        lines = [json.loads(line) for line in events.read_text().splitlines()]
        self.assertEqual([e["stage"] for e in lines], ["cut", "track", "render", "render", "render", "done"])
        self.assertEqual([e["pct"] for e in lines], sorted(e["pct"] for e in lines))
        self.assertEqual(lines[-3]["clip_pct"], 50)
        self.assertEqual(lines[-2]["clip"], 2)
        self.assertEqual([p.name for p in out.iterdir()], ["02-later.mp4"])
        props = json.loads((work / "02-later.props.json").read_text())
        self.assertEqual(props["words"], [])
        self.assertEqual(props["hook"], pick["hook"])
        poster.assert_called_once()
        self.assertEqual(poster.call_args.args[1], out.resolve() / "02.poster.jpg")
        self.assertEqual((out / lines[-2]["result"]["filename"]).read_bytes(), b"movie")
        self.assertEqual(lines[-1]["pct"], 100)
        self.assertEqual(json.loads((work / "clips.json").read_text())["meta"]["suggested"], suggestion)
        audio.assert_called_once()
        self.assertEqual(ask.call_count, 3)
        self.assertIn("User wants funny moments", ask.call_args_list[0].args[0])

    def test_manual_edit_applies_to_render_props_and_preserves_source_timings(self) -> None:
        src = self.root / "talk.mp4"
        src.write_bytes(b"source")
        work = cli.WORK_DIR / f"talk-{cli.file_id(src)}"
        work.mkdir(parents=True)
        words = [{"text": text, "start": n / 2, "end": (n + 1) / 2, "probability": .95}
                 for n, text in enumerate(["before", "first", "wrong", "hide", "last", "after"])]
        (work / "words.json").write_text(json.dumps(words))
        clip = {"title": "Talk", "hook": "Original", "score": 90, "reason": "Payoff", "emphasis": [],
                "start": 0, "end": 3, "teaser": {"start": 0, "end": .5}}
        selection = {"settings": [11, False, "en", False], "clips": [clip]}
        (work / "clips.json").write_text(json.dumps(selection))
        edit_file = self.root / "vertical-bold-roman-edit1.json"
        override = {"index": 1, "start": .5, "end": 2.5, "hook": "Edited hook",
                    "options": {"effects": "hype", "music": False, "captions": True},
                    "words": [{"i": 2, "text": "right", "hidden": False}, {"i": 3, "text": "hide", "hidden": True}]}
        props = []
        def movie(command: list[str], _progress: Callable[[int], None]) -> None:
            props.append(json.loads(Path(command[5].removeprefix("--props=")).read_text()))
            Path(command[4]).touch()
        cut = self.enterContext(patch.object(cli.media, "cut_edits"))
        self.enterContext(patch.object(cli.media, "write_poster"))
        self.enterContext(patch.object(cli.media, "probe", return_value={"width": 640, "height": 360, "duration": 2}))
        self.enterContext(patch.object(cli, "layout_props", return_value={"format": "square"}))
        self.enterContext(patch.object(cli.facecam, "opening_faces", return_value={}))
        self.enterContext(patch.object(cli.music, "onset_frames", return_value=[]))
        self.enterContext(patch.object(cli, "render_movie", side_effect=movie))
        self.enterContext(patch.object(cli.transcribe, "transcribe", side_effect=AssertionError))
        args = ["clipforge", str(src), "--only", "1", "--edit-file", str(edit_file), "--editor-dir", str(self.root / "editor"),
                "--queued-render", "--music", "off", "--content", "talk", "--no-jumpcuts", "--out-dir", str(self.root / "out"),
                "--progress-file", str(self.root / "events")]
        for captions in (True, False):
            override["options"].update(captions=captions, music=not captions)
            edit_file.write_text(json.dumps(override))
            with patch.object(sys, "argv", args), redirect_stdout(StringIO()):
                cli.main()
        self.assertEqual(cut.call_args.args[1], [(15, 75)])
        self.assertEqual((props[0]["durationSec"], props[0]["hook"], props[0]["effects"]), (2, "Edited hook", "hype"))
        self.assertEqual([(w["text"], w["start"], w["end"]) for w in props[0]["words"]],
                         [("first", 0, .5), ("right", .5, 1), ("last", 1.5, 2)])
        self.assertEqual(props[0]["speech"], [[0, 2]])
        self.assertTrue(all("sourceIndex" not in w for w in props[0]["words"]))
        self.assertIsNone(props[0]["musicSrc"])
        self.assertTrue(props[1]["musicSrc"])
        self.assertEqual(props[1]["words"], [])
        self.assertEqual(json.loads((self.root / "editor/1.json").read_text())["labels"]["2"], "right")
        self.assertEqual(json.loads((work / "words.json").read_text()), words)
        self.assertEqual(json.loads((work / "clips.json").read_text()), selection)

    def test_clean_skips_active_jobs_and_preserves_history_and_cli_outputs(self) -> None:
        work = self.root / "work"
        retained = "1" * 32
        removed = "2" * 32
        keep = ["work/job/en/words.json", f"output/{retained}/01.mp4", "output/cli-video/run/01.mp4"]
        discard = ["work/job/audio.wav", "work/job/tmp1234abcd/file", f"output/{removed}/02.mp4",
                   "render/public/jobs/source/clip.mp4", "input/tmp1234abcd/source.part"]
        for name in keep + discard:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"data")
        (work / "jobs.json").write_text(json.dumps([{"id": retained}]))
        with ops.workspace_lock(work), self.assertRaises(RuntimeError):
            ops.clean(self.root)
        with redirect_stdout(StringIO()) as report:
            ops.clean(self.root)
        self.assertIn("Freed", report.getvalue())
        self.assertTrue(all((self.root / name).is_file() for name in keep))
        self.assertFalse(any((self.root / name).exists() for name in discard))

    def test_polished_boundaries_survive_retries_and_keep_new_candidate_metadata(self) -> None:
        pick = {"start": 1, "end": 5, "title": "First"}
        with patch("clipforge.select_clips.ask_claude") as ask:
            ask.return_value = {"start": 2, "end": 4, "keep": True, "boundary_reason": "Complete thought."}
            def review(picks: list[dict]) -> list[dict]:
                return cli.review_clips(picks, [], [], "sonnet", False, 1, 5, cache=self.root)
            self.assertEqual(review([pick])[0]["start"], 2)
            ask.return_value = {"keep": False, "boundary_reason": "No payoff."}
            updated = {**pick, "title": "Re-ranked"}
            rejected = {**pick, "start": 3}
            self.assertEqual([p["title"] for p in review([updated, rejected])], ["Re-ranked"])
            self.assertEqual(review([rejected]), [])
            self.assertEqual(ask.call_count, 2)

    def test_download_events_include_bytes_percent_and_eta(self) -> None:
        events = self.root / "download.jsonl"
        cli.download_events(["CF_TOTAL 2600000000", "CF_BYTES video 1170000000 2500000000 180",
                             "CF_BYTES video 2500000000 2500000000 NA",
                             "CF_BYTES audio 50000000 100000000 3"], cli.Progress(events))
        records = [json.loads(line) for line in events.read_text().splitlines()]
        self.assertEqual(records[0]["message"], "Downloading 45% · 1.2 GB / 2.6 GB · 3 min left")
        self.assertEqual([r["pct"] for r in records], [4, 9, 9])
        self.assertEqual(records[-1]["download_pct"], 98)

    def test_remotion_frame_progress(self) -> None:
        report = Mock()
        with patch.object(cli.subprocess, "Popen") as popen:
            proc = popen.return_value.__enter__.return_value
            proc.stdout = ["Rendered 1/10\n", "Rendered 1/10\n", "Rendered 10/10\n", "Encoded 5/10\n"]
            proc.wait.return_value = 0
            cli.render_movie(["remotion"], report)
        self.assertEqual([c.args[0] for c in report.call_args_list], [9, 90, 94])

    def test_error_is_visible_in_progress(self) -> None:
        events = self.root / "events.jsonl"
        with patch.object(sys, "argv", ["clipforge", str(self.root / "missing"), "--progress-file", str(events)]):
            with self.assertRaises(SystemExit) as exit_code:
                cli.main()
        self.assertEqual(exit_code.exception.code, 1)
        error = json.loads(events.read_text().splitlines()[-1])
        self.assertEqual(error["stage"], "error")
        self.assertIn("does not exist", error["message"])

    def test_persistent_bundle_reused_across_runs(self) -> None:
        render_dir = cli.RENDER_DIR
        (render_dir / "src").mkdir(parents=True)
        (render_dir / "src/index.ts").write_text("export const v = 1;")
        (render_dir / "public/fonts").mkdir(parents=True)
        (render_dir / "public/sfx").mkdir(parents=True)
        remotion = render_dir / "node_modules/.bin/remotion"
        remotion.parent.mkdir(parents=True)
        remotion.write_text("#!/bin/sh\n")

        def fake_bundle(cmd: list[str], **kwargs: object) -> Mock:
            out = Path(next(x.removeprefix("--out-dir=") for x in cmd if x.startswith("--out-dir=")))
            out.mkdir(parents=True, exist_ok=True)
            (out / "index.html").write_text("<html></html>")
            (out / "bundle.js").write_text("console.log(1)")
            return Mock(returncode=0, stdout="")

        run1 = self.root / "pub/job1/r1"
        run2 = self.root / "pub/job1/r2"
        scratch1, scratch2 = self.root / "s1", self.root / "s2"
        for d in (run1, run2, scratch1, scratch2):
            d.mkdir(parents=True)
        with patch.object(cli.subprocess, "run", side_effect=fake_bundle) as call:
            e1_str, pub1 = cli.ensure_bundle(str(remotion), scratch1, run1)
            e2_str, pub2 = cli.ensure_bundle(str(remotion), scratch2, run2)
            e1, e2 = Path(e1_str), Path(e2_str)
            self.assertEqual(call.call_count, 1)
            self.assertTrue((e1 / "index.html").is_file() and not (e1 / "index.html").is_symlink())
            self.assertTrue((e2 / "bundle.js").is_file() and not (e2 / "bundle.js").is_symlink())
            self.assertEqual(pub2, e2 / "public/jobs/job1/r2")
            # Modifying render/src invalidates the hash and rebuilds once.
            (render_dir / "src/index.ts").write_text("export const v = 2;")
            scratch3 = self.root / "s3"
            scratch3.mkdir()
            cli.ensure_bundle(str(remotion), scratch3, run2)
            self.assertEqual(call.call_count, 2)
