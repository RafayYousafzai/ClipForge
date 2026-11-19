import json
import signal
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from clipforge.server import create_app


class MockCLI:
    def __init__(self, command: list[str], **kwargs: object) -> None:
        self.command = command
        self.progress = Path(command[command.index("--progress-file") + 1])
        self.output = Path(command[command.index("--out-dir") + 1])
        self.pid = 123456
        self.code: int | None = None
        self.finished = threading.Event()

    def poll(self) -> int | None:
        return self.code

    def finish(self, code: int = 0) -> None:
        self.code = code
        self.finished.set()

    def wait(self, timeout: float | None = None) -> int:
        if not self.finished.wait(timeout or 5):
            raise AssertionError("Mock CLI did not finish")
        assert self.code is not None
        return self.code


class ServerTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        dist = self.root / "web/dist"
        dist.mkdir(parents=True)
        (dist / "index.html").write_text("ClipForge Studio")
        self.processes: list[MockCLI] = []
        self.enterContext(patch("clipforge.server.subprocess.Popen", side_effect=self.spawn))
        self.kill = self.enterContext(patch("clipforge.server.os.killpg", side_effect=self.terminate))
        self.client = self.enterContext(TestClient(create_app(self.root)))

    def spawn(self, command: list[str], **kwargs: object) -> MockCLI:
        process = MockCLI(command, **kwargs)
        self.processes.append(process)
        return process

    def terminate(self, pid: int, sig: int) -> None:
        self.assertEqual(pid, self.processes[-1].pid)
        self.processes[-1].finish(-sig)

    def submit(self, **options: str) -> str:
        response = self.client.post("/api/jobs", data={"url": "https://example.org/talk", **options})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["id"]

    def await_status(self, job_id: str, status: str) -> dict:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            job = self.client.get(f"/api/jobs/{job_id}").json()
            if job["status"] == status:
                return job
            time.sleep(.01)
        self.fail(f"Expected {status}, got {job}")

    def test_fifo_live_clips_range_and_persistence(self) -> None:
        payload = b"video" * 450_000
        response = self.client.post("/api/jobs", files={"file": ("../talk.mp4", payload, "video/mp4")},
                                    data={"clips": "10", "length": "long", "captions": "english",
                                          "style": "neon", "vibe": "funny", "instructions": "-keep the payoff"})
        self.assertEqual(response.status_code, 202, response.text)
        first = response.json()["id"]
        self.await_status(first, "running")
        second = self.submit()
        third = self.submit()
        self.await_status(second, "queued")
        self.assertEqual(len(self.processes), 1)
        process = self.processes[0]
        upload = self.root / "input/uploads" / first / "talk.mp4"
        self.assertEqual(upload.read_bytes(), payload)
        self.assertIn(str(upload), process.command)
        for flag, expected in [("-n", "10"), ("--style", "neon"), ("--min", "45"), ("--max", "90"),
                               ("--vibe", "funny"), ("--captions", "english")]:
            self.assertEqual(process.command[process.command.index(flag) + 1], expected)
        self.assertIn("--instructions=-keep the payoff", process.command)

        suggestion = {"count": 2, "vibe": "funny", "why": "Two distinct punchlines."}
        result = {"title": "Comedy", "hook": "Wait for it", "score": 91, "reason": "Strong finish", "filename": "01-joke.mp4"}
        events = [{"stage": "select", "pct": 40, "message": "Picked", "suggested": suggestion},
                  {"stage": "render", "pct": 69, "message": "Finished clip 1/2", "clip": 1, "result": result}]
        process.output.mkdir()
        (process.output / result["filename"]).write_bytes(b"abcdefghij")
        lines = ''.join(json.dumps(e) + "\n" for e in events)
        process.progress.write_text(lines + '{"stage":')
        live = self.client.get(f"/api/jobs/{first}").json()
        self.assertEqual(live["suggested"], suggestion)
        self.assertEqual(live["progress"], events)
        clip, = live["clips"]
        self.assertEqual(clip["hook"], result["hook"])
        media = self.client.get(clip["url"], headers={"Range": "bytes=2-4"})
        self.assertEqual((media.status_code, media.content), (206, b"cde"))
        self.assertEqual(media.headers["content-range"], "bytes 2-4/10")
        process.progress.write_text(lines)
        process.finish()
        self.await_status(first, "done")
        self.await_status(second, "running")
        self.assertEqual(self.processes[1].output.name, second)
        self.processes[1].progress.write_text('{"stage":"error","pct":30,"message":"Selection failed"}\n')
        self.processes[1].finish(1)
        self.assertEqual(self.await_status(second, "error")["error"], "Selection failed")
        self.await_status(third, "running")
        self.processes[2].finish()
        self.await_status(third, "done")
        self.assertEqual([j["id"] for j in self.client.get("/api/jobs").json()], [third, second, first])
        self.assertEqual(self.client.get("/").text, "ClipForge Studio")
        self.assertEqual(self.client.delete(f"/api/jobs/{first}?action=cancel").status_code, 409)
        saved = json.loads((self.root / "work/jobs.json").read_text())
        self.assertEqual([j["status"] for j in saved], ["done", "error", "done"])
        self.assertEqual(self.client.delete(f"/api/jobs/{first}").json()["status"], "removed")
        self.assertFalse(upload.exists())
        self.assertEqual(self.client.get(clip["url"]).status_code, 404)

    def test_cancel_queued_and_running(self) -> None:
        first = self.submit()
        self.await_status(first, "running")
        queued = self.submit()
        for job in (queued, first):
            self.assertEqual(self.client.delete(f"/api/jobs/{job}").json()["status"], "cancelled")
            self.await_status(job, "cancelled")
        self.kill.assert_called_once_with(self.processes[0].pid, signal.SIGTERM)
        self.assertEqual(len(self.processes), 1)
        self.assertEqual(self.client.delete(f"/api/jobs/{queued}").json()["status"], "removed")
        self.assertEqual(self.client.get(f"/api/jobs/{queued}").status_code, 404)

    def test_restart_resumes_queue_and_keeps_history(self) -> None:
        other = self.root / "restart"
        (other / "work").mkdir(parents=True)
        options = {"clips": "auto", "length": "medium", "style": "bold", "captions": "roman",
                   "instructions": "", "vibe": "auto"}
        entries = [{"id": k, "status": k, "source": "https://example.org/v", "name": "talk",
                    "created_at": "2026-11-01", "options": options, "error": None} for k in ("done", "running", "queued")]
        (other / "work/jobs.json").write_text(json.dumps(entries))
        with TestClient(create_app(other)) as restarted:
            self.assertEqual(restarted.get("/api/jobs/done").json()["status"], "done")
            self.assertEqual(restarted.get("/api/jobs/running").json()["status"], "error")
            self.assertEqual(restarted.get("/api/jobs/queued").json()["status"], "running")
            self.processes[0].finish()

    def test_invalid_submissions(self) -> None:
        api = "/api/jobs"
        for data in ({}, {"url": "file:///a"}, {"url": "https://"}, {"url": "https://[bad"},
                     *({"url": "https://example.org", key: value} for key, value in
                       [("clips", "0"), ("clips", "11"), ("style", "x"), ("vibe", "x"), ("captions", "x"), ("length", "x")])):
            with self.subTest(data=data):
                self.assertEqual(self.client.post(api, data=data).status_code, 422)
        self.assertEqual(self.client.post(api, files={"file": ("a.mp4", b"")}).status_code, 422)
        self.assertEqual(self.client.post(api, data={"url": "https://example.org"}, files={"file": ("a.mp4", b"x")}).status_code, 422)
        self.assertEqual(self.client.get(api).json(), [])
