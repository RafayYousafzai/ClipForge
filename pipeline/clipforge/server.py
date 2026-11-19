"""Local web app and its persistent, single-worker CLI queue."""
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles

from .select_clips import VIBES

ROOT = Path(__file__).resolve().parents[2]
LENGTHS = {"short": (15, 30), "medium": (30, 45), "long": (45, 90)}


class JobQueue:
    def __init__(self, root: Path, lock_fd: int) -> None:
        self.root = root
        self.lock_fd = lock_fd
        self.history = root / "work/jobs.json"
        self.runs = root / "work/web-jobs"
        self.runs.mkdir(parents=True, exist_ok=True)
        (root / "output").mkdir(exist_ok=True)
        self.changed = threading.Condition()
        self.jobs: dict[str, dict] = {}
        self.active: subprocess.Popen | None = None
        self.stopping = False
        self.worker = threading.Thread(target=self.work, name="clipforge-worker")

    def save(self) -> None:
        pending = self.history.with_suffix(".tmp")
        pending.write_text(json.dumps(list(self.jobs.values()), indent=2))
        pending.replace(self.history)

    def start(self) -> None:
        if self.history.exists():
            self.jobs = {job["id"]: job for job in json.loads(self.history.read_text())}
            for job in self.jobs.values():
                if job["status"] == "running":
                    events = self.progress(job["id"])
                    last = events[-1] if events else {}
                    if last.get("stage") == "done":
                        job.update(status="done", error=None)
                    else:
                        reason = last.get("message") if last.get("stage") == "error" else None
                        job.update(status="error", error=reason or "The server stopped during this job.")
            self.save()
        self.worker.start()

    def stop_process(self) -> None:
        proc = self.active
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
            except ProcessLookupError:
                pass

    def close(self) -> None:
        with self.changed:
            self.stopping = True
            self.stop_process()
            self.changed.notify_all()
        self.worker.join()

    def enqueue(self, job_id: str, name: str, source: str, options: dict) -> None:
        with self.changed:
            self.jobs[job_id] = {"id": job_id, "name": name, "source": source, "options": options,
                                 "status": "queued", "error": None,
                                 "created_at": datetime.now(timezone.utc).isoformat()}
            try:
                self.save()
            except OSError:
                del self.jobs[job_id]
                raise
            self.changed.notify()

    def work(self) -> None:
        while True:
            with self.changed:
                self.changed.wait_for(lambda: self.stopping or any(j["status"] == "queued" for j in self.jobs.values()))
                if self.stopping:
                    return
                job = next(j for j in self.jobs.values() if j["status"] == "queued")
                job_id = job["id"]
                run = self.runs / job_id
                options = job["options"]
                lo, hi = LENGTHS[options["length"]]
                command = [sys.executable, "-m", "clipforge.cli", job["source"], "-n", options["clips"],
                           "--vibe", options["vibe"], "--min", str(lo), "--max", str(hi),
                           "--style", options["style"], "--captions", options["captions"],
                           "--instructions=" + options["instructions"], "--progress-file", str(run / "progress.jsonl"),
                           "--out-dir", str(self.root / "output" / job_id)]
                try:
                    run.mkdir(exist_ok=True)
                    job["status"] = "running"
                    self.save()
                    with (run / "cli.log").open("ab") as log:
                        proc = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                                stdin=subprocess.DEVNULL, start_new_session=True,
                                                pass_fds=(self.lock_fd,))
                    self.active = proc
                except OSError as exc:
                    job.update(status="error", error=str(exc))
                    self.save()
                    continue

            code = proc.wait()
            with self.changed:
                self.active = None
                if job["status"] == "running":
                    if code == 0:
                        job["status"] = "done"
                    else:
                        events = self.progress(job_id)
                        reason = next((e["message"] for e in reversed(events) if e["stage"] == "error"), None)
                        job.update(status="error", error=reason or ("Server stopped during processing." if self.stopping
                                                                   else f"ClipForge exited with code {code}."))
                    self.save()

    def progress(self, job_id: str) -> list[dict]:
        path = self.runs / job_id / "progress.jsonl"
        if not path.is_file():
            return []
        # The CLI may be partway through appending the last record.
        return [json.loads(line) for line in path.read_bytes().splitlines(keepends=True) if line.endswith(b"\n")]

    def get(self, job_id: str) -> dict:
        if job_id not in self.jobs:
            raise HTTPException(404, "Job not found.")
        return self.jobs[job_id]

    @staticmethod
    def summary(job: dict) -> dict:
        return {k: v for k, v in job.items() if k != "source"}

    def detail(self, job_id: str) -> dict:
        with self.changed:
            job = self.get(job_id)
            events = self.progress(job_id)
            clips = []
            suggested = None
            for event in events:
                if "suggested" in event:
                    suggested = event["suggested"]
                if "result" in event:
                    result = event["result"]
                    clips.append({k: result[k] for k in ("title", "hook", "score", "reason")} |
                                 {"url": f"/media/{job_id}/{quote(result['filename'])}"})
            return {**self.summary(job), "progress": events, "suggested": suggested, "clips": clips}

    def delete(self, job_id: str, action: str | None) -> dict:
        with self.changed:
            job = self.get(job_id)
            live = job["status"] in ("queued", "running")
            if action and action != ("cancel" if live else "remove"):
                raise HTTPException(409, "Job status changed. Refresh and try again.")
            if live:
                if job["status"] == "running":
                    self.stop_process()
                job["status"] = "cancelled"
                self.save()
                return {"id": job_id, "status": "cancelled"}
            for directory in (self.root / "input/uploads", self.root / "output", self.runs):
                path = directory / job_id
                if path.exists():
                    shutil.rmtree(path)
            del self.jobs[job_id]
            self.save()
            return {"id": job_id, "status": "removed"}


def create_app(root: Path = ROOT) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        (root / "work").mkdir(parents=True, exist_ok=True)
        with (root / "work/server.lock").open("a") as lock:
            # An orphaned CLI retains the lock until its output and progress are final.
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("Another ClipForge server or its CLI job is still running.") from exc
            queue = JobQueue(root, lock.fileno())
            queue.start()
            app.state.queue = queue
            try:
                yield
            finally:
                queue.close()

    app = FastAPI(lifespan=lifespan)

    # Password gate for sharing via a public tunnel (enabled when CLIPFORGE_PASSWORD is set).
    password = os.environ.get("CLIPFORGE_PASSWORD", "")
    if password:
        import base64
        import secrets

        from fastapi import Request
        from fastapi.responses import Response

        @app.middleware("http")
        async def require_password(request: Request, call_next):  # type: ignore[no-untyped-def]
            if request.url.path != "/api/status":
                ok = False
                header = request.headers.get("authorization", "")
                if header.lower().startswith("basic "):
                    try:
                        _, _, given = base64.b64decode(header[6:]).decode().partition(":")
                        ok = secrets.compare_digest(given, password)
                    except Exception:
                        ok = False
                if not ok:
                    return Response("Password required", status_code=401,
                                    headers={"WWW-Authenticate": 'Basic realm="ClipForge"'})
            return await call_next(request)

    @app.get("/api/status")
    def status() -> dict:
        return {"pid": os.getpid()}

    @app.post("/api/jobs", status_code=202)
    def submit(file: Annotated[UploadFile | None, File()] = None,
               url: Annotated[str, Form()] = "", clips: Annotated[str, Form(pattern=r"^(auto|[1-9]|10)$")] = "auto",
               vibe: Annotated[str, Form()] = "auto",
               length: Annotated[Literal["short", "medium", "long"], Form()] = "medium",
               style: Annotated[Literal["bold", "clean", "neon"], Form()] = "bold",
               captions: Annotated[Literal["roman", "native", "english"], Form()] = "roman",
               instructions: Annotated[str, Form()] = "") -> dict:
        url = url.strip()
        if bool(file) == bool(url):
            raise HTTPException(422, "Choose one video file or one link.")
        if vibe not in VIBES:
            raise HTTPException(422, "Unknown vibe.")
        if url:
            try:
                parsed = urlsplit(url)
                valid = parsed.scheme in ("http", "https") and parsed.hostname and not any(c.isspace() for c in url)
            except ValueError:
                valid = False
            if not valid:
                raise HTTPException(422, "Enter a full HTTP or HTTPS video link.")
        job_id = uuid.uuid4().hex
        options = {"clips": clips, "vibe": vibe, "length": length, "style": style,
                   "captions": captions, "instructions": instructions}
        source = name = url
        upload = root / "input/uploads" / job_id
        try:
            if file:
                name = Path((file.filename or "video").replace("\\", "/")).name
                if name in ("", ".", ".."):
                    name = "video"
                upload.mkdir(parents=True)
                target = upload / name
                with target.open("xb") as output:
                    shutil.copyfileobj(file.file, output, length=1024 * 1024)
                    if output.tell() == 0:
                        raise HTTPException(422, "The uploaded video is empty.")
                source = str(target)
            app.state.queue.enqueue(job_id, name, source, options)
        except Exception:
            if upload.exists():
                shutil.rmtree(upload)
            raise
        return {"id": job_id}

    @app.get("/api/jobs")
    def history() -> list[dict]:
        queue = app.state.queue
        with queue.changed:
            return [queue.summary(j) for j in reversed(queue.jobs.values())]

    @app.get("/api/jobs/{job_id}")
    def detail(job_id: str) -> dict:
        return app.state.queue.detail(job_id)

    @app.delete("/api/jobs/{job_id}")
    def delete(job_id: str, action: Literal["cancel", "remove"] | None = None) -> dict:
        return app.state.queue.delete(job_id, action)

    app.mount("/media", StaticFiles(directory=root / "output", check_dir=False), name="media")
    app.mount("/", StaticFiles(directory=root / "web/dist", html=True, check_dir=False), name="web")
    return app


app = create_app()
