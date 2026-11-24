import asyncio
import json
import signal
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import Request
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect
from pywebpush import WebPushException
from requests import Response

from clipforge.push import vapid_keys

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

    def candidate_event(self, n: int = 3) -> dict:
        return {"stage": "pick", "pct": 40, "message": "Found moments",
                "suggested": {"count": 2, "vibe": "funny", "why": "Two distinct punchlines."},
                "candidates": [{"index": i, "title": f"Comedy {i}", "hook": "Wait for it", "score": 95 - i,
                                "reason": "Strong finish", "start": i * 30, "end": i * 30 + 20, "duration": 20}
                               for i in range(1, n + 1)]}

    def test_resumable_upload_history_offsets_and_final_queue(self) -> None:
        data = {"name": "../game.mov", "size": 8, "content": "gaming", "format": "square", "clips": "3"}
        response = self.client.post("/api/uploads/with-chat", data={"metadata": json.dumps(data)},
                                    files={"chat": ("chat.json", b"[]")})
        self.assertEqual(response.status_code, 201, response.text)
        job_id = response.json()["id"]
        url = f"/api/uploads/{job_id}"
        history, = self.client.get("/api/jobs").json()
        self.assertEqual((history["status"], history["upload"]), ("uploading", {"received": 0, "size": 8}))
        part = self.root / "input/uploads" / job_id / "game.mov.part"
        self.assertEqual(self.client.put(url + "?offset=0", content=b"abc").json()["received"], 3)
        self.assertEqual(part.read_bytes(), b"abc")
        self.assertEqual(self.client.put(url + "?offset=0", content=b"abc").status_code, 409)
        self.assertEqual(self.client.put(url + "?offset=3", content=b"too long").status_code, 413)
        self.assertEqual(self.client.get(url).json()["received"], 3)
        self.assertEqual(self.client.get(f"/api/jobs/{job_id}").json()["upload"]["received"], 3)
        self.assertFalse(self.processes)
        # Simulate an unacknowledged suffix left by a process interruption.
        with part.open("ab") as output:
            output.write(b"old")
        self.assertEqual(self.client.put(url + "?offset=3", content=b"defgh").json()["status"], "queued")
        self.await_status(job_id, "running")
        self.assertEqual(self.client.put(url + "?offset=3", content=b"defgh").status_code, 409)
        self.assertEqual(self.client.get(url).json()["received"], 8)
        self.assertFalse(part.exists())
        self.assertEqual(part.with_suffix("").read_bytes(), b"abcdefgh")
        process, = self.processes
        self.assertIn(str(part.with_suffix("")), process.command)
        self.assertIn("square", process.command)
        self.assertIn("gaming", process.command)
        self.assertEqual(Path(process.command[process.command.index("--chat") + 1]).read_bytes(), b"[]")

    def test_live_partial_chunk_and_disconnect(self) -> None:
        job_id = self.client.post("/api/uploads", json={"name": "a.mov", "size": 8}).json()["id"]
        url = f"/api/uploads/{job_id}"
        queue = self.client.app.state.queue

        async def disconnect() -> None:
            waiting = asyncio.Event()
            close = asyncio.Event()
            first = True

            async def receive() -> dict:
                nonlocal first
                if first:
                    first = False
                    return {"type": "http.request", "body": b"abc", "more_body": True}
                waiting.set()
                await close.wait()
                return {"type": "http.disconnect"}

            request = Request({"type": "http"}, receive)
            pending = asyncio.create_task(queue.receive(job_id, 0, request))
            await waiting.wait()
            try:
                self.assertEqual(self.client.get(f"/api/jobs/{job_id}").json()["upload"]["received"], 3)
                self.assertEqual(self.client.get(url).json()["received"], 0)
                self.assertEqual(self.client.put(url + "?offset=0", content=b"other").status_code, 409)
            finally:
                close.set()
                with self.assertRaises(ClientDisconnect):
                    await pending

        asyncio.run(disconnect())
        part = self.root / "input/uploads" / job_id / "a.mov.part"
        self.assertEqual(part.read_bytes(), b"")
        self.assertEqual(self.client.put(url + "?offset=0", content=b"retry").json()["received"], 5)

    def test_upload_expiry_and_size_limit(self) -> None:
        url = "/api/uploads"
        for invalid in (0, -1, True):
            self.assertEqual(self.client.post(url, json={"name": "a.mov", "size": invalid}).status_code, 422)
        job_id = self.client.post(url, json={"name": "a.mov", "size": 3_000_000_000}).json()["id"]
        chunk = f"{url}/{job_id}?offset=0"
        self.assertEqual(self.client.put(chunk, content=b"").status_code, 422)
        with patch("clipforge.server.CHUNK_SIZE", 4):
            self.assertEqual(self.client.put(chunk, content=b"12345").status_code, 413)
        with patch("clipforge.server.time.time", return_value=time.time() + 1801):
            self.assertEqual(self.client.put(chunk, content=b"123").status_code, 409)
        self.assertEqual(self.client.get(f"/api/jobs/{job_id}").json()["status"], "upload_failed")
        self.assertFalse(self.processes)

    def test_chat_upload_and_gaming_options_reach_cli(self) -> None:
        response = self.client.post("/api/jobs", files={"chat": ("replay.json", b'{"comments":[]}')},
                                    data={"url": "https://example.org/stream", "content": "gaming",
                                          "format": "square", "vibe": "clutch"})
        self.assertEqual(response.status_code, 202)
        job_id = response.json()["id"]
        self.await_status(job_id, "running")
        proc = self.processes[0]
        for flag, expected in [("--format", "square"), ("--content", "gaming"), ("--vibe", "clutch")]:
            self.assertEqual(proc.command[proc.command.index(flag) + 1], expected)
        chat = Path(proc.command[proc.command.index("--chat") + 1])
        self.assertEqual(chat.read_bytes(), b'{"comments":[]}')
        event = self.candidate_event(1)
        event["content"] = "gaming"
        event["candidates"][0]["sparkline"] = [0, .5, 1]
        proc.progress.write_text(json.dumps(event) + "\n")
        proc.finish()
        detail = self.await_status(job_id, "awaiting_choice")
        self.assertEqual(detail["content"], "gaming")
        self.assertEqual(detail["candidates"][0]["sparkline"], [0, .5, 1])

    def test_choose_while_next_job_runs_and_serve_live_clips(self) -> None:
        payload = b"video" * 450_000
        response = self.client.post("/api/jobs", files={"file": ("../talk.mp4", payload, "video/mp4")},
                                    data={"length": "long", "captions": "english", "style": "neon",
                                          "vibe": "funny", "instructions": "-keep the payoff"})
        self.assertEqual(response.status_code, 202, response.text)
        first = response.json()["id"]
        self.await_status(first, "running")
        second = self.submit()
        process = self.processes[0]
        upload = self.root / "input/uploads" / first / "talk.mp4"
        self.assertEqual(upload.read_bytes(), payload)
        self.assertIn(str(upload), process.command)
        self.assertIn("--select-only", process.command)
        for flag, expected in [("--style", "neon"), ("--min", "45"), ("--max", "90"),
                               ("--vibe", "funny"), ("--captions", "english")]:
            self.assertEqual(process.command[process.command.index(flag) + 1], expected)
        self.assertIn("--instructions=-keep the payoff", process.command)
        pick = self.candidate_event()
        process.progress.write_text(json.dumps(pick) + "\n")
        process.finish()
        waiting = self.await_status(first, "awaiting_choice")
        self.assertEqual(waiting["candidates"], pick["candidates"])
        self.assertEqual(waiting["suggested"], pick["suggested"])
        self.await_status(second, "running")
        endpoint = f"/api/jobs/{first}/render"
        for invalid in ([], [0], [4], [2, 2], [True], ["2"]):
            self.assertEqual(self.client.post(endpoint, json={"clips": invalid}).status_code, 422)
        self.assertEqual(self.client.post(endpoint, json={"clips": [3], "shown": [1]}).status_code, 422)
        self.assertEqual(self.client.post(endpoint, json={"clips": [3, 1], "shown": [1, 3]}).json()["status"], "rendering")
        feedback = json.loads((self.root / "work/preferences.json").read_text())[first]
        self.assertEqual(len(feedback), 2)
        self.assertTrue(all(row["picked"] for row in feedback.values()))
        self.assertEqual(self.client.post(endpoint, json={"clips": [2]}).status_code, 409)
        self.assertEqual(len(self.processes), 2)
        preview = self.client.get(f"/media/source/{first}", headers={"Range": "bytes=0-4"})
        self.assertEqual((preview.status_code, preview.content), (206, b"video"))
        self.processes[1].progress.write_text('{"stage":"error","pct":30,"message":"Selection failed"}\n')
        self.processes[1].finish(1)
        self.assertEqual(self.await_status(second, "error")["error"], "Selection failed")
        self.await_process_count(3)
        render = self.processes[2]
        self.assertEqual(render.command[render.command.index("--only") + 1], "1,3")
        self.assertEqual(render.command[render.command.index("--selection-file") + 1],
                         process.command[process.command.index("--selection-file") + 1])
        result = {**pick["candidates"][0], "filename": "01-joke.mp4"}
        event = {"stage": "render", "pct": 69, "message": "Finished clip", "clip": 1, "result": result}
        render.output.mkdir()
        (render.output / result["filename"]).write_bytes(b"abcdefghij")
        render.progress.write_text(json.dumps(event) + '\n{"stage":')
        live = self.client.get(f"/api/jobs/{first}").json()
        self.assertEqual(live["progress"][-1], event)
        self.assertEqual(live["suggested"], pick["suggested"])
        clip, = live["clips"]
        self.assertEqual(clip["index"], 1)
        media = self.client.get(clip["url"], headers={"Range": "bytes=2-4"})
        self.assertEqual((media.status_code, media.content), (206, b"cde"))
        render.progress.write_text(json.dumps(event) + '\n{"stage":"done","pct":100,"message":"Finished"}\n')
        render.finish()
        self.await_status(first, "done")
        self.assertEqual([j["id"] for j in self.client.get("/api/jobs").json()], [second, first])
        self.assertEqual(self.client.get("/").text, "ClipForge Studio")
        self.assertEqual(self.client.delete(f"/api/jobs/{first}?action=cancel").status_code, 409)
        saved = json.loads((self.root / "work/jobs.json").read_text())
        self.assertEqual([j["status"] for j in saved], ["done", "error"])
        self.assertEqual(self.client.delete(f"/api/jobs/{first}").json()["status"], "removed")
        self.assertTrue(upload.exists())  # videos are kept (managed in the video library)
        self.assertEqual(self.client.get(clip["url"]).status_code, 404)
        self.assertEqual(self.client.get(f"/media/source/{first}").status_code, 404)

    def test_edit_validates_source_window_and_versions_only_the_finished_rank(self) -> None:
        job = self.client.post("/api/jobs", files={"file": ("talk.mp4", b"source", "video/mp4")},
                               data={"clips": "1"}).json()["id"]
        self.await_process_count(1)
        analysis = self.processes[0]
        pick = self.candidate_event(2)
        run = analysis.progress.parent
        cache = self.root / "work/talk-cache"
        cache.mkdir()
        snapshot = {"clips": pick["candidates"], "source_id": cache.name, "duration": 60,
                    "words_file": "words.json"}
        (run / "clips.json").write_text(json.dumps(snapshot))
        words = [{"start": n, "end": n + .5, "text": f"word{n}"} for n in (2, 16, 32, 60)]
        (cache / "words.json").write_text(json.dumps(words))
        analysis.progress.write_text(json.dumps(pick) + "\n")
        analysis.finish()
        self.await_process_count(2)

        def finish_render(proc: MockCLI, hook: str) -> dict:
            proc.output.mkdir(exist_ok=True)
            (proc.output / "01-talk.mp4").write_bytes(hook.encode())
            result = pick["candidates"][0] | {"hook": hook, "filename": "01-talk.mp4"}
            proc.progress.write_text(json.dumps({"stage": "render", "pct": 99, "clip": 1, "result": result,
                                                 "message": "Finished clip"}) + '\n{"stage":"done","pct":100}\n')
            proc.finish()
            return self.await_status(job, "done")

        original = finish_render(self.processes[1], "Wait for it")
        endpoint = f"/api/jobs/{job}/clips/1/edit"
        editor = self.client.get(endpoint).json()
        self.assertEqual((editor["min"], editor["max"]), (15, 60))
        self.assertEqual([w["i"] for w in editor["words"]], [1, 2])
        change = {"i": 2, "text": "Corrected", "hidden": False}
        edit = {"start": 16, "end": 57, "hook": "New hook", "words": [change],
                "options": {"captions": True, "music": False, "effects": "calm"}}
        for invalid in ({"start": 14}, {"start": 46}, {"end": 61}, {"end": 34}, {"start": 42, "end": 41},
                        {"start": True}, {"words": [change, change]}, {"words": [change | {"i": 3}]},
                        {"words": [change | {"start": 2}]}, {"words": [change | {"text": "  "}]},
                        {"options": edit["options"] | {"effects": "unknown"}}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client.post(endpoint, json=edit | invalid).status_code, 422)
        self.assertEqual(self.client.post(endpoint + "?variant=missing", json=edit).status_code, 404)
        self.assertEqual(self.client.post(endpoint.replace("/1/", "/2/"), json=edit).status_code, 404)
        response = self.client.post(endpoint, json=edit)
        self.assertEqual(response.status_code, 202, response.text)
        version = response.json()["variant"]
        self.assertTrue(version.endswith("-edit1"))
        self.assertEqual(self.client.post(endpoint, json=edit).status_code, 409)
        self.await_process_count(3)
        proc = self.processes[2]
        self.assertEqual(proc.output.name, version)
        self.assertEqual(proc.command[proc.command.index("--only") + 1], "1")
        override = Path(proc.command[proc.command.index("--edit-file") + 1])
        self.assertEqual(override.parent, run / "edits")
        self.assertEqual(json.loads(override.read_text())["words"], [change])
        proc.progress.write_text('{"stage":"render","message":"Rendering","pct":75,"clip":1,"clip_pct":55}\n')
        progress = self.client.get(f"/api/jobs/{job}").json()
        self.assertIsNone(progress["expires_at"])
        self.assertEqual(progress["progress"][-1]["variant"], version)
        self.assertEqual(progress["active_edit"], version)
        done = finish_render(proc, edit["hook"])
        self.assertIsNone(done["expires_at"])  # clips are kept until deleted
        self.assertNotIn("active_edit", done)
        self.assertEqual([self.client.get(c["url"]).content for c in done["clips"]], [b"Wait for it", b"New hook"])
        endpoint += "?variant=" + version
        reopened = self.client.get(endpoint).json()
        self.assertEqual((reopened["start"], reopened["end"], reopened["hook"]), (16, 57, "New hook"))
        self.assertEqual(reopened["words"][1]["text"], "Corrected")
        self.assertEqual(reopened["options"], edit["options"])
        second = self.client.post(endpoint, json=edit | {"words": []}).json()["variant"]
        self.assertEqual(second, version.removesuffix("1") + "2")
        self.await_process_count(4)
        next_override = json.loads((override.parent / f"{second}.json").read_text())
        self.assertEqual(next_override["words"], [change])
        self.processes[3].finish(1)
        failed = self.await_status(job, "done")
        self.assertTrue(failed["error"])
        self.assertEqual(failed["clips"], done["clips"])
        self.assertEqual(json.loads((run / "clips.json").read_text()), snapshot)

    def await_process_count(self, count: int) -> None:
        deadline = time.monotonic() + 3
        while len(self.processes) < count and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(len(self.processes), count)

    def test_upfront_count_renders_top_ranks(self) -> None:
        job = self.submit(clips="3")
        self.await_status(job, "running")
        self.processes[0].progress.write_text(json.dumps(self.candidate_event(5)) + "\n")
        self.processes[0].finish()
        self.await_process_count(2)
        render = self.processes[1]
        self.assertEqual(render.command[render.command.index("--only") + 1], "1,2,3")
        self.assertEqual(self.await_status(job, "rendering")["selected"], [1, 2, 3])
        self.assertIn("--queued-render", render.command)
        self.assertFalse((self.root / "work/preferences.json").exists())
        render.progress.write_text('{"stage":"done","pct":100,"message":"Finished"}\n')
        render.finish()
        self.await_status(job, "done")

    def test_editing_options_from_home_and_remake_reach_worker(self) -> None:
        result = self.client.post("/api/brands", data={"template": json.dumps({
            "name": "Studio", "default": True, "font": "Georgia", "handle": "@studio"})})
        self.assertEqual(result.status_code, 200, result.text)
        job = self.submit(clips="1", music="chill", effects="calm")
        self.await_status(job, "running")
        self.processes[0].progress.write_text(json.dumps(self.candidate_event(1)) + "\n")
        self.processes[0].finish()
        self.await_process_count(2)
        first = self.processes[1]
        self.assertEqual(first.command[first.command.index("--music") + 1], "chill")
        self.assertEqual(first.command[first.command.index("--effects") + 1], "calm")
        self.assertEqual(json.loads(first.command[first.command.index("--brand-json") + 1])["font"], "Georgia")
        first.progress.write_text('{"stage":"done","pct":100}\n')
        first.finish()
        self.await_status(job, "done")
        response = self.client.post(f"/api/jobs/{job}/render", json={
            "clips": [1], "effects": "hype", "music": "off", "brand": "none"})
        self.assertEqual(response.status_code, 202, response.text)
        self.await_process_count(3)
        remake = self.processes[2]
        self.assertEqual(remake.output.parent, first.output)
        self.assertEqual(remake.command[remake.command.index("--music") + 1], "off")
        self.assertEqual(remake.command[remake.command.index("--effects") + 1], "hype")
        self.assertEqual(remake.command[remake.command.index("--brand-json") + 1], "null")
        remake.progress.write_text('{"stage":"done","pct":100}\n')
        remake.finish()
        self.await_status(job, "done")

    def test_more_from_done_and_free_page_from_picker(self) -> None:
        job = self.submit(clips="1")
        base = f"/api/jobs/{job}"
        self.await_status(job, "running")
        self.assertEqual(self.client.post(base + "/more", json={"vibes": []}).status_code, 409)
        initial = {**self.candidate_event(10), "reserve_count": 15}
        self.processes[0].progress.write_text(json.dumps(initial) + "\n")
        self.processes[0].finish()
        self.await_process_count(2)
        render = self.processes[1]
        result = {**initial["candidates"][0], "filename": "01-comedy.mp4"}
        render.output.mkdir()
        (render.output / result["filename"]).write_bytes(b"original")
        render.progress.write_text(json.dumps({"stage": "render", "clip": 1, "result": result})
                                   + '\n{"stage":"done","pct":100}\n')
        render.finish()
        done = self.await_status(job, "done")
        self.assertEqual(self.client.post(base + "/more", json={"vibes": ["wrong"]}).status_code, 422)
        query = {"vibes": ["funny", "educational"], "instructions": "-specific payoff"}
        self.assertEqual(self.client.post(base + "/more", json=query).status_code, 202)
        self.await_process_count(3)
        targeted = self.processes[2]
        self.assertIn("--more", targeted.command)
        self.assertIn("--vibes=funny,educational", targeted.command)
        self.assertIn("--instructions=-specific payoff", targeted.command)
        self.assertEqual(self.client.get(base).json()["clips"], done["clips"])
        targeted.progress.write_text(json.dumps({**self.candidate_event(11), "reserve_count": 15, "new_from": 11}) + "\n")
        targeted.finish()
        picked = self.await_status(job, "awaiting_choice")
        self.assertEqual((len(picked["candidates"]), picked["new_from"], picked["reserve_count"]), (11, 11, 15))
        self.assertEqual(self.client.post(base + "/show-more").status_code, 202)
        self.await_process_count(4)
        page = self.processes[3]
        self.assertIn("--show-more", page.command)
        page.progress.write_text(json.dumps({**self.candidate_event(21), "reserve_count": 5, "new_from": 11}) + "\n")
        page.finish()
        paged = self.await_status(job, "awaiting_choice")
        self.assertEqual((len(paged["candidates"]), paged["reserve_count"]), (21, 5))
        self.assertEqual(paged["clips"], done["clips"])
        self.assertEqual(self.client.post(base + "/render", json={"clips": [1, 21]}).status_code, 202)
        self.await_process_count(5)
        latest = self.processes[4]
        self.assertEqual(latest.command[latest.command.index("--only") + 1], "21")
        latest.progress.write_text('{"stage":"done","pct":100}\n')
        latest.finish()
        self.assertEqual(self.await_status(job, "done")["clips"], done["clips"])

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

    def test_preview_quality_fast_mode_and_hd_upgrade(self) -> None:
        job = self.submit(clips="1", quality="draft", fast="true")
        self.await_status(job, "running")
        analysis = self.processes[0]
        self.assertIn("--fast", analysis.command)
        self.assertEqual(analysis.command[analysis.command.index("--quality") + 1], "draft")
        pick = self.candidate_event(2)
        analysis.progress.write_text(json.dumps(pick) + "\n")
        analysis.finish()
        self.await_process_count(2)
        draft_proc = self.processes[1]
        self.assertEqual(draft_proc.command[draft_proc.command.index("--quality") + 1], "draft")
        draft_proc.output.mkdir(exist_ok=True)
        (draft_proc.output / "01-comedy-1.mp4").write_bytes(b"draft-540p")
        draft_result = pick["candidates"][0] | {"filename": "01-comedy-1.mp4", "quality": "draft"}
        draft_proc.progress.write_text(json.dumps({"stage": "render", "pct": 99, "clip": 1, "result": draft_result,
                                                   "message": "Finished clip"}) + '\n{"stage":"done","pct":100}\n')
        draft_proc.finish()
        done = self.await_status(job, "done")
        self.assertEqual(done["clips"][0]["quality"], "draft")
        # Upgrade preview clip to 1080p HD in place.
        res = self.client.post(f"/api/jobs/{job}/upgrade", json={"clips": [1], "variant": ""})
        self.assertEqual(res.status_code, 202, res.text)
        self.await_process_count(3)
        hd_proc = self.processes[2]
        self.assertEqual(hd_proc.command[hd_proc.command.index("--quality") + 1], "hd")
        self.assertEqual(hd_proc.command[hd_proc.command.index("--only") + 1], "1")
        (hd_proc.output / "01-comedy-1.mp4").write_bytes(b"full-1080p-hd")
        hd_result = pick["candidates"][0] | {"filename": "01-comedy-1.mp4", "quality": "hd"}
        hd_proc.progress.write_text(json.dumps({"stage": "render", "pct": 99, "clip": 1, "result": hd_result,
                                                "message": "Finished clip"}) + '\n{"stage":"done","pct":100}\n')
        hd_proc.finish()
        upgraded = self.await_status(job, "done")
        self.assertEqual(upgraded["clips"][0]["quality"], "hd")
        self.assertEqual(self.client.get(upgraded["clips"][0]["url"]).content, b"full-1080p-hd")

    def test_restart_partial_upload_retries_from_acknowledged_offset(self) -> None:
        other = self.root / "resuming"
        with TestClient(create_app(other)) as first:
            job_id = first.post("/api/uploads", json={"name": "capture.mov", "size": 5}).json()["id"]
            url = f"/api/uploads/{job_id}"
            first.put(url + "?offset=0", content=b"abc").raise_for_status()
        with TestClient(create_app(other)) as resumed:
            self.assertEqual(resumed.get(url).json()["status"], "interrupted")
            self.assertEqual(resumed.post(f"/api/jobs/{job_id}/retry").json()["status"], "uploading")
            self.assertEqual(resumed.get(url).json()["received"], 3)
            resumed.put(url + "?offset=3", content=b"de").raise_for_status()
            self.await_process_count(1)
            self.assertEqual((other / "input/uploads" / job_id / "capture.mov").read_bytes(), b"abcde")
            self.processes[0].finish()

    def test_disk_guard_for_both_upload_apis(self) -> None:
        with patch("clipforge.server.shutil.disk_usage") as usage:
            usage.return_value.free = 4_999_999_999
            for result in (self.client.post("/api/uploads", json={"name": "a.mov", "size": 1}),
                           self.client.post("/api/jobs", files={"file": ("a.mov", b"a")})):
                self.assertEqual(result.status_code, 507)
                self.assertIn("5 GB", result.json()["detail"])
        self.assertEqual(self.client.get("/api/jobs").json(), [])

    def test_restart_resumes_queue_and_keeps_history(self) -> None:
        other = self.root / "restart"
        (other / "work").mkdir(parents=True)
        options = {"clips": "auto", "length": "medium", "style": "bold", "captions": "roman",
                   "instructions": "", "vibe": "auto"}
        entries = [{"id": k, "status": k, "source": "https://example.org/v", "name": "talk",
                    "created_at": "2026-11-01", "options": options, "error": None} for k in ("done", "running", "rendering", "queued")]
        entries[2].update(selected=[1, 3], attempt=1, candidates=self.candidate_event()["candidates"])
        run = other / "work/web-jobs/rendering"
        run.mkdir(parents=True)
        out = other / "output/rendering"
        out.mkdir(parents=True)
        (out / "01-moment.mp4").touch()
        result = {**entries[2]["candidates"][0], "filename": "01-moment.mp4"}
        (run / "render-1.jsonl").write_text(json.dumps({"stage": "render", "clip": 1, "result": result}) + "\n")
        (other / "work/jobs.json").write_text(json.dumps(entries))
        with TestClient(create_app(other)) as restarted:
            self.assertEqual(restarted.get("/api/jobs/done").json()["status"], "done")
            for job in ("running", "rendering"):
                self.assertEqual(restarted.get(f"/api/jobs/{job}").json()["status"], "interrupted")
                self.assertEqual(restarted.post(f"/api/jobs/{job}/retry").status_code, 202)
            self.assertEqual(restarted.get("/api/jobs/queued").json()["status"], "running")
            self.processes[0].finish()
            self.await_process_count(2)
            self.assertIn("--select-only", self.processes[1].command)
            self.processes[1].finish()
            self.await_process_count(3)
            render = self.processes[2]
            self.assertEqual(render.command[render.command.index("--only") + 1], "3")
            render.finish()

    def test_job_notifications(self) -> None:
        deliveries: list[tuple[str, str]] = []
        sent = threading.Event()

        def receive(**kwargs: object) -> None:
            payload = json.loads(kwargs["data"])
            deliveries.append((payload["job_id"], payload["title"]))
            sent.set()

        self.enterContext(patch("clipforge.push.webpush", side_effect=receive))
        key = self.client.get("/api/push/key").json()["key"]
        self.assertEqual(key, vapid_keys(self.root / "work/vapid.json")["public"])
        job = self.submit()
        self.assertEqual(self.client.get(f"/job/{job}").text, "ClipForge Studio")
        self.await_status(job, "running")
        sub = {"endpoint": "https://fcm.googleapis.com/fcm/send/test",
               "keys": {"p256dh": "public", "auth": "secret"}}
        for job_id, status in [("missing", 404), (job, 200), (job, 200)]:
            response = self.client.post("/api/push/subscribe", json={"job_id": job_id, "subscription": sub})
            self.assertEqual(response.status_code, status)
        self.assertNotIn(sub["endpoint"], self.client.get("/api/jobs").text)
        self.processes[0].progress.write_text(json.dumps(self.candidate_event()) + "\n")
        self.processes[0].finish()
        self.assertTrue(sent.wait(2))
        sent.clear()
        self.client.post(f"/api/jobs/{job}/render", json={"clips": [1]})
        self.await_process_count(2)
        self.processes[1].progress.write_text('{"stage":"done","pct":100}\n')
        self.processes[1].finish()
        self.assertTrue(sent.wait(2))
        self.assertEqual(deliveries, [(job, "Your moments are ready to pick"), (job, "Your clips are ready 🎬 — download within 1 hour.")])

    def test_failed_job_prunes_expired_push_subscriptions(self) -> None:
        for status in (404, 410):
            with self.subTest(status=status):
                response = Response()
                response.status_code = status
                with patch("clipforge.push.webpush", side_effect=WebPushException("expired", response=response)) as push:
                    job = self.submit()
                    self.await_status(job, "running")
                    sub = {"endpoint": "https://web.push.apple.com/test", "keys": {"auth": "a", "p256dh": "b"}}
                    self.client.post("/api/push/subscribe", json={"job_id": job, "subscription": sub}).raise_for_status()
                    self.processes[-1].finish(1)
                    self.await_status(job, "error")
                    deadline = time.monotonic() + 2
                    while time.monotonic() < deadline:
                        saved = json.loads((self.root / "work/jobs.json").read_text())[-1]
                        if not saved["subscriptions"]:
                            break
                        time.sleep(.01)
                    self.assertEqual(saved["subscriptions"], {})
                    self.assertIn("couldn't finish", json.loads(push.call_args.kwargs["data"])["title"])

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
