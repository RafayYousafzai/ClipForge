import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from clipforge import cli


class WebPipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(cli, "ROOT", self.root))
        self.enterContext(patch.object(cli, "WORK_DIR", self.root / "work"))
        self.enterContext(patch.object(cli, "RENDER_DIR", self.root / "render"))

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
        (work / "words.json").write_text('[{"text":"Hello","start":1,"end":2}]')
        suggestion = {"count": 3, "vibe": "funny", "why": "Clear punchlines"}
        pick = {"title": "Hello", "hook": "Wait for it", "emphasis": ["Hello"], "start": 1, "end": 2,
                "score": 91, "reason": "Quick payoff"}
        ask = self.enterContext(patch("clipforge.select_clips.ask_claude", side_effect=[
            {"clips": [pick], "suggested": suggestion}, {"keep": True, "start": 1, "end": 2}]))
        self.enterContext(patch.object(cli.media, "probe", return_value={"width": 1920, "height": 1080, "fps": 30, "duration": 5}))
        audio = self.enterContext(patch.object(cli.media, "extract_audio", side_effect=lambda _, dst: dst.touch()))
        self.enterContext(patch.object(cli.signals, "detect_reactions", return_value=[]))
        self.enterContext(patch.object(cli.media, "cut_edits"))
        self.enterContext(patch.object(cli.reframe, "track", return_value={}))
        self.enterContext(patch.object(cli.subprocess, "run", side_effect=lambda args, **kw: Path(args[5]).write_bytes(b"movie")))
        events = self.root / "job/events.jsonl"
        out = self.root / "final"
        args = ["clipforge", str(src), "--progress-file", str(events), "--out-dir", str(out), "--vibe", "funny", "--no-jumpcuts"]
        for _ in range(2):
            with patch.object(sys, "argv", args), redirect_stdout(StringIO()):
                cli.main()
            lines = [json.loads(line) for line in events.read_text().splitlines()]
            self.assertEqual([e["stage"] for e in lines], ["download", "transcribe", "select", "select", "cut",
                                                           "track", "render", "render", "done"])
            self.assertEqual([e["pct"] for e in lines], sorted(e["pct"] for e in lines))
            self.assertEqual(lines[3]["suggested"], suggestion)
            self.assertEqual(lines[-2]["clip"], 1)
            self.assertEqual((out / lines[-2]["result"]["filename"]).read_bytes(), b"movie")
            self.assertEqual(lines[-1]["pct"], 100)
        self.assertEqual(json.loads((work / "clips.json").read_text())["meta"]["suggested"], suggestion)
        audio.assert_called_once()
        self.assertEqual(ask.call_count, 2)
        self.assertIn("User wants funny moments", ask.call_args_list[0].args[0])

    def test_error_is_visible_in_progress(self) -> None:
        events = self.root / "events.jsonl"
        with patch.object(sys, "argv", ["clipforge", str(self.root / "missing"), "--progress-file", str(events)]):
            with self.assertRaises(SystemExit) as exit_code:
                cli.main()
        self.assertEqual(exit_code.exception.code, 1)
        error = json.loads(events.read_text().splitlines()[-1])
        self.assertEqual(error["stage"], "error")
        self.assertIn("does not exist", error["message"])
