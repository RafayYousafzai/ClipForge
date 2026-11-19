import json
import sys
import tempfile
import unittest
from collections.abc import Callable
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from clipforge import cli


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
        whisper.transcribe.return_value = {"segments": [{"words": [{"word": "GTA", "start": 0, "end": 1}]}]}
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
        self.assertEqual(legacy.read_text(), "[]")

    def test_download_reuses_mp4(self) -> None:
        def download(command: list[str], **kwargs: object) -> None:
            self.assertIn("[height<=1080]", command[command.index("-f") + 1])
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
        audio = self.enterContext(patch.object(cli.media, "extract_audio", side_effect=lambda _, dst: dst.touch()))
        self.enterContext(patch.object(cli.signals, "detect_reactions", return_value=[]))
        self.enterContext(patch.object(cli.media, "cut_edits"))
        self.enterContext(patch.object(cli.reframe, "track", return_value={}))
        def movie(command: list[str], on_progress: Callable[[int], None]) -> None:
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
        self.assertEqual((out / lines[-2]["result"]["filename"]).read_bytes(), b"movie")
        self.assertEqual(lines[-1]["pct"], 100)
        self.assertEqual(json.loads((work / "clips.json").read_text())["meta"]["suggested"], suggestion)
        audio.assert_called_once()
        self.assertEqual(ask.call_count, 3)
        self.assertIn("User wants funny moments", ask.call_args_list[0].args[0])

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
