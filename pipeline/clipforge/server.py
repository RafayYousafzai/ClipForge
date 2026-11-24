"""Local web app and its persistent, single-worker CLI queue."""
import asyncio
import fcntl
import hashlib
import json
import logging
import mimetypes
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from collections.abc import AsyncIterator, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, BinaryIO, Literal
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field, Json, StrictInt

from . import brands, music, preferences
from .clip_editor import CaptionStyle, ClipEdit, EditorSource, HookStyle, editor_draft, words_path
from .music import BUILTIN_MUSIC, Effects, Music
from .moments import json_default, save_json
from .push import TITLES, SubscribeRequest, deliver, vapid_keys
from .media import download_path, probe, write_poster
from .moments import VIBES
from .ops import file_id, remove_job_files, slug, workspace_lock

ROOT = Path(__file__).resolve().parents[2]
LENGTHS = {"short": (15, 30), "medium": (30, 45), "long": (45, 90)}
CHUNK_SIZE = 8 * 1024 * 1024
UPLOAD_TIMEOUT = 30 * 60


Quality = Literal["draft", "hd"]


class UploadRequest(BaseModel):
    name: str
    size: Annotated[StrictInt, Field(gt=0)]
    content: Literal["auto", "talk", "gaming"] = "auto"
    format: Literal["vertical", "landscape", "square"] = "vertical"
    clips: Annotated[str, Field(pattern=r"^(auto|[1-9]|10)$")] = "auto"
    vibe: str = "auto"
    length: Literal["short", "medium", "long"] = "medium"
    style: CaptionStyle = "bold"
    hook_style: HookStyle = "auto"
    captions: Literal["roman", "native", "english"] = "roman"
    instructions: str = ""
    effects: Effects = "balanced"
    music: Music = "auto"
    brand: str = "default"
    quality: Quality = "hd"
    fast: bool = False


def video_name(name: str) -> str:
    leaf = Path(name.replace("\\", "/")).name
    return "video" if leaf in ("", ".", "..") else leaf


class RenderOptions(BaseModel):
    format: Literal["vertical", "landscape", "square"] | None = None
    style: CaptionStyle | None = None
    hook_style: HookStyle | None = None
    captions: Literal["auto", "roman", "english", "native"] | None = None
    effects: Effects | None = None
    music: Music | None = None
    brand: str | None = None
    quality: Quality | None = None


class RenderRequest(RenderOptions):
    clips: list[StrictInt]
    shown: list[StrictInt] | None = None


class UpgradeRequest(BaseModel):
    clips: list[StrictInt]
    variant: str = ""


def brand_choice(work: Path, choice: str) -> dict:
    try:
        return brands.resolve(work, choice)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def validate_web_music(library: Path, choice: str) -> str:
    if choice in BUILTIN_MUSIC:
        return choice
    if choice.startswith("custom:") and music.valid_music_choice(library, choice):
        return choice
    raise HTTPException(422, "Unknown music selection.")


def variant_name(options: dict, render: dict) -> str:
    """'' for the job's original output options, else e.g. 'landscape-bold-english'."""
    keys = ("format", "style", "captions")
    base = (options.get("format", "vertical"), options.get("style"), options.get("captions"))
    want = tuple(render.get(k) or b for k, b in zip(keys, base))
    merged = options | render
    defaults = {"effects": "balanced", "music": "off", "hook_style": "auto", "brandProps": None}
    changed = any(options.get(k, default) != merged.get(k, default) for k, default in defaults.items())
    if not changed:
        return "" if want == base else "-".join(str(v) for v in want)
    brand = merged.get("brandProps")
    stamp = hashlib.sha256(json.dumps(brand, sort_keys=True).encode()).hexdigest()[:10] if brand else "none"
    music_slug = str(merged.get("music", "off")).replace(":", "_").replace("/", "_")
    parts = [*want, merged.get("effects", "balanced"), music_slug, stamp]
    if merged.get("hook_style", "auto") != options.get("hook_style", "auto"):
        parts.append(f"h-{merged.get('hook_style', 'auto')}")
    return "-".join(str(v) for v in parts)


class MoreRequest(BaseModel):
    vibes: list[str]
    instructions: str = ""
    length: str | None = None
    output: RenderOptions | None = None


def source_path(root: Path, job: dict) -> Path:
    source = job["source"]
    if source.lower().startswith(("http://", "https://")):
        return download_path(root / "input", source)
    return Path(source)


def cache_name(root: Path, job: dict) -> str | None:
    selection = root / "work/web-jobs" / job["id"] / "clips.json"
    if selection.is_file():
        key = json.loads(selection.read_text()).get("source_id")
        if key:
            return key
    path = source_path(root, job)
    return f"{slug(path.stem)}-{file_id(path)}" if path.is_file() else None


class ZipBuffer(bytearray):
    """Unseekable output so zipfile writes a stream with data descriptors."""
    def write(self, data: bytes) -> int:
        self.extend(data)
        return len(data)

    def flush(self) -> None:
        pass


def zip_chunks(files: dict[str, BinaryIO], handles: ExitStack) -> Iterator[bytes]:
    buffer = ZipBuffer()
    with handles:
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, source in files.items():
                with archive.open(name, "w", force_zip64=True) as entry:
                    while chunk := source.read(1024 * 1024):
                        entry.write(chunk)
                        yield bytes(buffer)
                        buffer.clear()
        yield bytes(buffer)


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
        self.incoming: dict[str, int] = {}
        self.active: subprocess.Popen | None = None
        self.stopping = False
        self.keys = vapid_keys(root / "work/vapid.json")
        self.push_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="clipforge-push")
        self.clip_ttl = int(os.environ.get("CLIPFORGE_CLIP_TTL", "0"))  # 0 = keep clips forever
        self.stop_sweeping = threading.Event()
        self.sweeper = threading.Thread(target=self.sweep_loop, name="clipforge-expiry")
        self.worker = threading.Thread(target=self.work, name="clipforge-worker")

    def save(self) -> None:
        pending = self.history.with_suffix(".tmp")
        pending.write_text(json.dumps(list(self.jobs.values()), indent=2, default=json_default))
        pending.replace(self.history)

    def start(self) -> None:
        if self.history.exists():
            self.jobs = {job["id"]: job for job in json.loads(self.history.read_text())}
            for job in self.jobs.values():
                if job["status"] == "done" and job.get("finished_at") is None:
                    job["finished_at"] = self.last_progress_time(job)
                if job["status"] == "awaiting_choice" and job.get("choice_at") is None:
                    job["choice_at"] = self.last_progress_time(job)
                if job["status"] in ("running", "rendering"):
                    job.update(status="interrupted", error="The server stopped during this job.")
                if job["status"] == "uploading":
                    target = Path(job["source"])
                    if target.is_file() and target.stat().st_size == job["upload"]["size"]:
                        self.queue_upload(job)
                    else:
                        job.update(status="interrupted", error="The server stopped during upload. Retry to resume.")
            self.expire_uploads()
            self.save()
        self.worker.start()
        self.sweeper.start()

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
        self.stop_sweeping.set()
        self.sweeper.join()
        self.worker.join()
        self.push_worker.shutdown()

    def send(self, job_id: str, subscription: dict, title: str) -> None:
        if deliver(subscription, self.keys["private"], job_id, title):
            return
        endpoint = subscription["endpoint"]
        with self.changed:
            for job in self.jobs.values():
                subscriptions = job.get("subscriptions", {})
                if subscriptions.get(endpoint) == subscription:
                    del subscriptions[endpoint]
            self.save()

    def finish(self, job: dict) -> None:
        if job.get("active_edit") and job["status"] != "interrupted":
            job.pop("active_edit")
            job.pop("edit_render_options", None)
            if job["status"] == "error":
                job.update(status="done", finished_at=time.time())
        if job.get("active_upgrade") and job["status"] != "interrupted":
            job.pop("active_upgrade")
            if job["status"] == "error":
                job.update(status="done", finished_at=time.time())
        self.save()
        status = "error" if job.get("error") and not self.stopping else job["status"]
        if status in TITLES:
            for subscription in job.get("subscriptions", {}).values():
                self.push_worker.submit(self.send, job["id"], subscription, TITLES[status])

    def subscribe(self, request: SubscribeRequest) -> None:
        subscription = request.subscription.model_dump(mode="json")
        with self.changed:
            job = self.get(request.job_id)
            subscriptions = job.setdefault("subscriptions", {})
            if subscriptions.get(subscription["endpoint"]) == subscription:
                return
            subscriptions[subscription["endpoint"]] = subscription
            self.save()
            status = "error" if job.get("error") else job["status"]
            if status in TITLES:
                self.push_worker.submit(self.send, job["id"], subscription, TITLES[status])

    def enqueue(self, job_id: str, name: str, source: str, options: dict, size: int | None = None) -> None:
        with self.changed:
            self.jobs[job_id] = {"id": job_id, "name": name, "source": source, "options": options,
                                 "status": "queued", "queued_at": time.time(), "error": None,
                                 "created_at": datetime.now(timezone.utc).isoformat()}
            if size is not None:
                job = self.jobs[job_id]
                job.pop("queued_at")
                job.update(status="uploading", upload={"received": 0, "size": size}, last_chunk=time.time())
            try:
                self.save()
            except OSError:
                del self.jobs[job_id]
                raise
            self.changed.notify()

    def expire_uploads(self) -> None:
        with self.changed:
            expired = False
            for job in self.jobs.values():
                if job["status"] == "uploading" and time.time() - job["last_chunk"] >= UPLOAD_TIMEOUT:
                    job.update(status="upload_failed", error="Upload expired after 30 minutes of inactivity.")
                    expired = True
            if expired:
                self.save()

    def last_progress_time(self, job: dict) -> float:
        return max((e["at"] for e in self.progress(job["id"]) if e.get("at") is not None),
                   default=datetime.fromisoformat(job["created_at"]).timestamp())

    def expires_at(self, job: dict) -> float | None:
        status = job["status"]
        if self.clip_ttl <= 0:
            return None
        if status not in ("done", "cancelled", "error"):
            return None  # picks wait indefinitely; videos are kept
        picking = False
        if job.get("clips_expired_at") and (job.get("finished_at") or 0) <= job["clips_expired_at"]:
            return None  # clips already deleted
        start = job.get("choice_at" if picking else "finished_at")
        if start is None:
            start = self.last_progress_time(job)
        return start + (6 * 3600 if picking else self.clip_ttl)

    def sweep_loop(self) -> None:
        while not self.stop_sweeping.wait(60):
            try:
                self.expire_jobs()
            except (OSError, ValueError):
                logging.exception("Could not sweep expired jobs")

    def expire_jobs(self) -> None:
        with self.changed:
            now = time.time()
            keys: dict[str, str | None] = {}
            def key(job: dict) -> str | None:
                if job["id"] not in keys:
                    keys[job["id"]] = cache_name(self.root, job)
                return keys[job["id"]]

            for job_id, job in self.jobs.items():
                deadline = self.expires_at(job)
                if deadline is None or deadline > now or job_id in self.incoming:
                    continue
                try:
                    # Only the rendered clips expire; the uploaded video and its transcript stay
                    # so "Make more clips" keeps working (videos are managed in "Your videos").
                    for path in (self.root / "output" / job_id, self.root / "render/public/jobs" / job_id):
                        if path.exists():
                            shutil.rmtree(path)
                except OSError:
                    logging.exception("Could not expire clips of job %s", job_id)
                    continue
                job["clips_expired_at"] = now
                job["notice"] = ("Clips were deleted 1 hour after they were ready. The video is still here — "
                                 "make new clips below.")
                self.save()

    @staticmethod
    def queue_upload(job: dict) -> None:
        job["upload"]["received"] = job["upload"]["size"]
        job.update(status="queued", queued_at=time.time())

    def upload_state(self, job_id: str) -> dict:
        job = self.get(job_id)
        if "upload" not in job:
            raise HTTPException(404, "Upload not found.")
        return {"id": job_id, "status": job["status"], **job["upload"]}

    async def receive(self, job_id: str, offset: int, request: Request) -> dict:
        with self.changed:
            self.expire_uploads()
            state = self.upload_state(job_id)
            job = self.get(job_id)
            if state["status"] != "uploading" or offset != state["received"] or job_id in self.incoming:
                raise HTTPException(409, "Check the current upload offset.")
            limit = min(CHUNK_SIZE, state["size"] - offset)
            target = Path(job["source"])
            part = target.with_name(target.name + ".part")
            self.incoming[job_id] = offset
        try:
            with part.open("r+b") as output:
                # A disconnected or interrupted request can leave an unacknowledged suffix.
                if output.seek(0, os.SEEK_END) < offset:
                    raise HTTPException(409, "Partial file is shorter than its saved offset.")
                output.truncate(offset)
                output.seek(offset)
                async for block in request.stream():
                    with self.changed:
                        if job["status"] != "uploading":
                            raise HTTPException(409, "Upload is no longer active.")
                        if output.tell() + len(block) > offset + limit:
                            raise HTTPException(413, "Chunk exceeds the remaining size or 8 MiB limit.")
                        output.write(block)
                        self.incoming[job_id] = output.tell()
                        job["last_chunk"] = time.time()
                received = output.tell()
            if received == offset:
                raise HTTPException(422, "Empty upload chunk.")
            with self.changed:
                if job["status"] != "uploading":
                    raise HTTPException(409, "Upload is no longer active.")
                complete = received == state["size"]
                if complete:
                    part.replace(target)
                    self.queue_upload(job)
                else:
                    job["upload"]["received"] = received
                try:
                    self.save()
                except OSError:
                    if complete:
                        target.replace(part)
                        job.update(status="uploading")
                        job.pop("queued_at", None)
                    job["upload"]["received"] = offset
                    raise
                self.changed.notify()
                return self.upload_state(job_id)
        finally:
            with self.changed:
                self.incoming.pop(job_id, None)
                if job["status"] == "uploading" and job["upload"]["received"] == offset and part.exists():
                    with part.open("r+b") as output:
                        if output.seek(0, os.SEEK_END) > offset:
                            output.truncate(offset)

    def next_job(self) -> dict | None:
        waiting = (j for j in self.jobs.values() if j["status"] == "queued"
                   or (j["status"] == "rendering" and "queued_at" in j))
        return min(waiting, key=lambda j: j.get("queued_at", 0), default=None)

    def queue_render(self, job: dict, indices: list[int]) -> None:
        job.update(status="rendering", selected=sorted(indices), queued_at=time.time(), error=None)
        job["chosen_at"] = job["queued_at"]
        self.changed.notify()

    def choose(self, job_id: str, indices: list[int], render: dict | None = None,
               shown: list[int] | None = None) -> dict:
        with self.changed:
            job = self.get(job_id)
            if job["status"] not in ("awaiting_choice", "done"):
                raise HTTPException(409, "Wait for this job to finish before rendering.")
            render = job.get("pending_render_options", {}) | {k: v for k, v in (render or {}).items() if v}
            if "brand" in render:
                render.update(brand_choice(self.root / "work", render["brand"]))
            if "music" in render:
                validate_web_music(self.root / "assets/music", render["music"])
            if render.get("captions") == "auto":
                render["captions"] = "roman"  # roman = native language's Latin script; English stays English
            available = {c["index"] for c in job["candidates"]}
            if not indices or len(indices) != len(set(indices)) or not available.issuperset(indices):
                raise HTTPException(422, "Choose one or more distinct candidate ranks from this job.")
            visible = set(shown) if shown is not None else available
            if not set(indices) <= visible <= available:
                raise HTTPException(422, "Displayed candidates must include the selected ranks.")
            snapshot = self.runs / job_id / "clips.json"
            selection = json.loads(snapshot.read_text()) if snapshot.is_file() else {"clips": job["candidates"]}
            candidates = [{**clip, "index": i} for i, clip in enumerate(selection["clips"], 1) if i in visible]
            preferences.record(self.root / "work/preferences.json", job_id, candidates, indices,
                               moment_map=snapshot.with_name("moment_map.json"),
                               reactions=selection.get("meta", {}).get("reactions", []))
            job.pop("pending_render_options", None)
            job["render_options"] = render
            self.queue_render(job, indices)
            self.save()
            return {"id": job_id, "status": job["status"]}

    def editor(self, job_id: str, index: int, variant: str | None) -> EditorSource:
        """Read the exact finished version and its original selection under the queue lock."""
        job = self.get(job_id)
        if job["status"] == "expired":
            raise HTTPException(410, "These clips expired.")
        detail = self.detail(job_id)
        versions = {c["variant"]: c for c in detail["clips"] if c["index"] == index}
        if variant is None:
            variant = "" if "" in versions else next(reversed(versions), "")
        clip = versions.get(variant)
        if not clip:
            raise HTTPException(404, "Finished clip unavailable.")
        run = self.runs / job_id
        cache = cache_name(self.root, job)
        if not cache or not source_path(self.root, job).is_file():
            raise HTTPException(409, "The source video is unavailable.")
        work = self.root / "work" / cache
        snapshot = run / "clips.json"
        if not snapshot.is_file():
            snapshot = work / "clips.json"
        try:
            selection = json.loads(snapshot.read_text())
            original = selection["clips"][index - 1]
            if snapshot.parent == work and original["title"] != clip["title"]:
                raise HTTPException(409, "The original clip selection is unavailable.")
            words = json.loads(words_path(work, selection).read_text())
        except (FileNotFoundError, KeyError, IndexError):
            raise HTTPException(409, "The cached selection or transcript is unavailable.")
        duration = selection.get("duration") or next((e["duration"] for e in detail["progress"] if "duration" in e), None)
        if duration is None:
            try:
                duration = probe(source_path(self.root, job))["duration"]
            except (OSError, ValueError, StopIteration, subprocess.SubprocessError) as exc:
                raise HTTPException(409, "The source video duration is unavailable.") from exc
        previous = run / "edits" / f"{variant}.json"
        prior = json.loads(previous.read_text()) if previous.is_file() else {}
        metadata = run / "editor" / (variant or "original") / f"{index}.json"
        state = json.loads(metadata.read_text()) if metadata.is_file() else {}
        render = job["options"].copy()
        if variant and not state:
            # Older versions encoded format/style/language in the variant directory.
            if variant == variant_name(render, job.get("render_options", {})):
                render.update(job.get("render_options", {}))
            render.update(zip(("format", "style", "captions"), variant.split("-")[:3]))
            render.update({k: v for k, v in (clip.get("editing") or {}).items() if k in ("effects", "music")})
        render.update(state.get("render", {}))
        draft = editor_draft(original, clip["hook"], duration, words, state, prior, render)
        return EditorSource(draft, variant, render, prior, selection)

    def queue_edit(self, job_id: str, index: int, variant: str | None, request: ClipEdit) -> dict:
        with self.changed:
            job = self.get(job_id)
            if job["status"] == "expired":
                raise HTTPException(410, "These clips expired.")
            if job["status"] not in ("done", "cancelled", "error"):
                raise HTTPException(409, "Wait for this job to finish before editing.")
            source = self.editor(job_id, index, variant)
            try:
                request.validate_window(source.draft)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            snapshot = self.runs / job_id / "clips.json"
            if not snapshot.exists():
                save_json(snapshot, source.selection)
            edits = snapshot.parent / "edits"
            edits.mkdir(parents=True, exist_ok=True)
            render = source.render
            base = source.previous.get("base") or source.variant or f"{render.get('format', 'vertical')}-{render['style']}-{render['captions']}"
            number = job.get("edit_number", 0) + 1
            while (edits / f"{base}-edit{number}.json").exists():
                number += 1
            version = f"{base}-edit{number}"
            override = request.model_dump(exclude_none=True)
            changes = {w["i"]: w for w in source.previous.get("words", [])}
            changes.update({w["i"]: w for w in override["words"]})
            override.update(index=index, base=base, words=list(changes.values()))
            save_json(edits / f"{version}.json", override)
            before = job.copy()
            job.update(edit_number=number, active_edit=version, edit_render_options=render)
            self.queue_render(job, [index])
            try:
                self.save()
            except OSError:
                job.clear()
                job.update(before)
                (edits / f"{version}.json").unlink(missing_ok=True)
                raise
            return {"id": job_id, "status": job["status"], "variant": version}

    def queue_upgrade(self, job_id: str, indices: list[int], variant: str = "") -> dict:
        with self.changed:
            job = self.get(job_id)
            if job["status"] == "expired":
                raise HTTPException(410, "These clips expired.")
            if job["status"] not in ("done", "cancelled", "error"):
                raise HTTPException(409, "Wait for this job to finish before upgrading to HD.")
            detail = self.detail(job_id)
            available = {c["index"] for c in detail["clips"] if c.get("variant", "") == variant}
            if not indices or len(indices) != len(set(indices)) or not available.issuperset(indices):
                raise HTTPException(422, "Choose one or more distinct finished clips to upgrade.")
            job["active_upgrade"] = {"variant": variant, "clips": sorted(indices)}
            self.queue_render(job, indices)
            self.save()
            return {"id": job_id, "status": job["status"], "variant": variant, "clips": sorted(indices)}

    def queue_more(self, job_id: str, request: MoreRequest | None) -> dict:
        with self.changed:
            job = self.get(job_id)
            if job["status"] not in ("awaiting_choice", "done"):
                raise HTTPException(409, "Wait for this job to finish before requesting more clips.")
            if request and any(v not in VIBES[1:] for v in request.vibes):
                raise HTTPException(422, "Unknown vibe.")
            if request and request.length is not None and request.length not in LENGTHS:
                raise HTTPException(422, "Unknown length.")
            if request is None and not job.get("reserve_count", 0):
                raise HTTPException(409, "The reserve is empty.")
            if request and request.output:
                pending = request.output.model_dump(exclude_none=True)
                if "brand" in pending:
                    brand_choice(self.root / "work", pending["brand"])
                if "music" in pending:
                    validate_web_music(self.root / "assets/music", pending["music"])
                job["pending_render_options"] = pending
            job["more"] = {"id": uuid.uuid4().hex, "previous": job["status"],
                           "query": request.model_dump(exclude={"output"}) if request else None}
            job.pop("selected", None)
            job.update(status="queued", error=None, queued_at=time.time())
            self.save()
            self.changed.notify()
            return {"id": job_id, "status": "queued"}

    def retry(self, job_id: str) -> dict:
        with self.changed:
            job = self.get(job_id)
            if job["status"] != "interrupted":
                raise HTTPException(409, "Only interrupted jobs can be retried.")
            upload = job.get("upload")
            if upload and upload["received"] < upload["size"]:
                target = Path(job["source"])
                part = target.with_name(target.name + ".part")
                part.parent.mkdir(parents=True, exist_ok=True)
                part.touch(exist_ok=True)
                upload["received"] = min(upload["received"], part.stat().st_size)
                job.update(status="uploading", last_chunk=time.time(), error=None)
            elif job.get("selected"):
                self.queue_render(job, job["selected"])
            else:
                if not job.get("more"):
                    (self.runs / job_id / "progress.jsonl").unlink(missing_ok=True)
                job.update(status="queued", queued_at=time.time(), error=None)
                self.changed.notify()
            self.save()
            return {"id": job_id, "status": job["status"]}

    def work(self) -> None:
        while True:
            with self.changed:
                self.changed.wait_for(lambda: self.stopping or self.next_job() is not None)
                if self.stopping:
                    return
                job = self.next_job()
                assert job is not None
                job_id = job["id"]
                run = self.runs / job_id
                options = job["options"]
                more_query = (job.get("more") or {}).get("query") or {}
                lo, hi = LENGTHS[more_query.get("length") or options["length"]]
                rendering = bool(job.get("selected"))
                render_opts = {**options, **(job.get("render_options") or {})} if rendering else options
                variant = variant_name(options, job.get("render_options") or {}) if rendering else ""
                edit = job.get("active_edit")
                upgrade = job.get("active_upgrade")
                if edit:
                    render_opts = job["edit_render_options"]
                    variant = edit
                elif upgrade:
                    variant = upgrade["variant"]
                    # Preserve edited variant's settings & overrides when upgrading it to HD.
                    if variant and (run / "edits" / f"{variant}.json").is_file():
                        edit = variant
                    meta_path = run / "editor" / (variant or "original") / f"{job['selected'][0]}.json"
                    if meta_path.is_file():
                        saved_render = json.loads(meta_path.read_text()).get("render", {})
                        if saved_render:
                            render_opts = {**render_opts, **saved_render}
                quality = "hd" if upgrade else render_opts.get("quality", options.get("quality", "hd"))
                out = self.root / "output" / job_id / variant if variant else self.root / "output" / job_id
                command = [sys.executable, "-m", "clipforge.cli", job["source"],
                           "--content", options.get("content", "auto"), "--format", render_opts.get("format", "vertical"),
                           "--vibe", options["vibe"], "--min", str(lo), "--max", str(hi),
                           "--effects", render_opts.get("effects", "balanced"), "--music", render_opts.get("music", "off"),
                           "--brand-json", json.dumps(render_opts.get("brandProps")),
                           "--style", render_opts["style"], "--hook-style", render_opts.get("hook_style", "auto"),
                           "--quality", quality,
                           "--captions", render_opts["captions"],
                           "--selection-file", str(run / "clips.json"),
                           "--out-dir", str(out)]
                if options.get("fast"):
                    command.append("--fast")
                if edit:
                    command.extend(["--edit-file", str(run / "edits" / f"{edit}.json")])
                if options.get("chat"):
                    command.extend(["--chat", str(run / "chat.json")])
                job.pop("queued_at", None)
                more = job.get("more")
                if not more:
                    command.append("--instructions=" + options["instructions"])
                if rendering:
                    if upgrade:
                        pending = list(job["selected"])
                    else:
                        completed = {e["clip"] for e in self.progress(job_id)
                                     if "result" in e and e.get("variant", "") == variant
                                     and (out / e["result"]["filename"]).is_file()}
                        pending = [i for i in job["selected"] if i not in completed]
                    if not pending:
                        job.update(status="done", error=None, finished_at=time.time())
                        self.finish(job)
                        continue
                    command.extend(["--queued-render", "--only", ",".join(map(str, pending)),
                                    "--poster-dir", str(out if edit else self.root / "output" / job_id),
                                    "--editor-dir", str(run / "editor" / (variant or "original"))])
                    job["attempt"] = job.get("attempt", 0) + 1
                    job.setdefault("attempt_variants", {})[str(job["attempt"])] = variant
                    progress_file = run / f"render-{job['attempt']}.jsonl"
                elif more:
                    query = more["query"]
                    if query is None:
                        command.append("--show-more")
                    else:
                        command.extend(["--more", "--vibes=" + ",".join(query["vibes"]),
                                        "--instructions=" + query["instructions"]])
                    command.extend(["--request-id", more["id"]])
                    progress_file = run / f"more-{more['id']}.jsonl"
                else:
                    command.append("--select-only")
                    progress_file = run / "progress.jsonl"
                command.extend(["--progress-file", str(progress_file)])
                try:
                    run.mkdir(exist_ok=True)
                    job["status"] = "rendering" if rendering else "running"
                    self.save()
                    with (run / "cli.log").open("ab") as log:
                        proc = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                                stdin=subprocess.DEVNULL, start_new_session=True,
                                                pass_fds=(self.lock_fd,))
                    self.active = proc
                except OSError as exc:
                    job.update(status=more["previous"] if more else "error", error=str(exc))
                    job.pop("more", None)
                    self.finish(job)
                    continue

            code = proc.wait()
            with self.changed:
                self.active = None
                # A cancelled process can exit after a new render has been queued.
                if job["status"] not in ("running", "rendering") or "queued_at" in job:
                    continue
                events = self.read_events(progress_file)
                last = events[-1] if events else {}
                if self.stopping:
                    job.update(status="interrupted", error="The server stopped during this job.")
                elif code:
                    reason = last.get("message") if last.get("stage") == "error" else None
                    job.update(status=more["previous"] if more else "error", error=reason or f"ClipForge exited with code {code}.")
                elif not rendering and last.get("stage") == "pick":
                    job.update(status="awaiting_choice", choice_at=time.time(), candidates=last["candidates"], suggested=last["suggested"])
                    job.update(tuned=last.get("tuned", False), content=last.get("content", options.get("content", "auto")), reserve_count=last.get("reserve_count", 0), new_from=last.get("new_from"))
                    job.pop("notice", None)
                    if more and last.get("added") == 0:
                        source = Path(job.get("source", ""))
                        length = ""
                        try:
                            length = f" This video is only {round(float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(source)], capture_output=True, text=True, timeout=20).stdout))}s long and its best parts are already clips." if source.is_file() else ""
                        except Exception:
                            length = ""
                        job["notice"] = ("No new moments found." + length +
                                         " Try a different vibe, upload a longer video, or change Format/Language to re-make the clips you have.")
                        job["status"] = more["previous"]
                    if not more and options["clips"] != "auto":
                        top = job["candidates"][:int(options["clips"])]
                        self.queue_render(job, [c["index"] for c in top])
                elif last.get("stage") == "done":
                    job.update(status="done", finished_at=time.time())
                else:
                    job.update(status=more["previous"] if more else "error",
                               error="ClipForge exited without a final progress record.")
                if not self.stopping:
                    job.pop("more", None)
                self.finish(job)

    @staticmethod
    def read_events(path: Path) -> list[dict]:
        if not path.is_file():
            return []
        # A power cut can leave the final JSON line incomplete.
        return [json.loads(line) for line in path.read_bytes().splitlines(keepends=True) if line.endswith(b"\n")]

    def progress(self, job_id: str) -> list[dict]:
        run = self.runs / job_id
        events = self.read_events(run / "progress.jsonl")
        job = self.get(job_id)
        if "chosen_at" in job:
            events.append({"stage": "queue", "pct": 40, "message": "Waiting to render", "at": job["chosen_at"]})
        previous_batch: list[dict] = []
        for attempt in range(1, job.get("attempt", 0) + 1):
            if previous_batch and previous_batch[-1]["stage"] != "done":
                previous = previous_batch[-1]
                events.append({"stage": "interrupted", "pct": previous.get("pct", 40),
                               "at": previous.get("at"), "message": "Render interrupted"})
            batch = self.read_events(run / f"render-{attempt}.jsonl")
            variant = job.get("attempt_variants", {}).get(str(attempt), "")
            if variant:
                for event in batch:
                    event["variant"] = variant
            events.extend(batch)
            previous_batch = batch
        for path in sorted(run.glob("more-*.jsonl")):
            events.extend(self.read_events(path))
        if all(e.get("at") is not None for e in events):
            events.sort(key=lambda e: e["at"])
        if job["status"] == "done" and events and events[-1]["stage"] != "done":
            last = events[-1]
            message = last["message"] if last["stage"] == "pick" else "Finished rendering"
            events.append({"stage": "done", "pct": 100, "at": last.get("at"), "message": message})
        return events

    def get(self, job_id: str) -> dict:
        if job_id not in self.jobs:
            raise HTTPException(404, "Job not found.")
        return self.jobs[job_id]

    def summary(self, job: dict) -> dict:
        result = {k: v for k, v in job.items() if k not in ("source", "candidates", "suggested", "more", "subscriptions", "last_chunk", "edit_render_options")}
        if job["status"] == "uploading" and job["id"] in self.incoming:
            result["upload"] = {**job["upload"], "received": self.incoming[job["id"]]}
        result["expires_at"] = self.expires_at(job)
        return result

    def detail(self, job_id: str) -> dict:
        with self.changed:
            job = self.get(job_id)
            events = self.progress(job_id)
            clips = {}
            suggested = job.get("suggested")
            for event in events:
                if "suggested" in event and not job.get("suggested"):
                    suggested = event["suggested"]
                if "result" in event:
                    result = event["result"]
                    rank = event["clip"]
                    variant = event.get("variant", "")
                    path = f"{variant}/{result['filename']}" if variant else result["filename"]
                    file_path = self.root / "output" / job_id / path
                    if not file_path.is_file():
                        continue  # replaced or deleted render
                    clips[(variant, rank)] = {k: result[k] for k in ("title", "hook", "score", "reason")} | {
                        "index": rank, "url": f"/media/{job_id}/{quote(path)}", "variant": variant,
                        "quality": result.get("quality", "hd"), "version": int(file_path.stat().st_mtime_ns),
                        "editing": result.get("editing"), "duration": result.get("duration"),
                        "format": variant.split("-")[0] if variant else job["options"].get("format", "vertical")}
            return {**self.summary(job), "progress": events, "suggested": suggested,
                    "candidates": job.get("candidates", []), "clips": list(clips.values())}

    def delete(self, job_id: str, action: str | None) -> dict:
        with self.changed:
            job = self.get(job_id)
            live = job["status"] in ("uploading", "queued", "running", "rendering")
            if action and action != ("cancel" if live else "remove"):
                raise HTTPException(409, "Job status changed. Refresh and try again.")
            if live:
                if job["status"] in ("running", "rendering") and "queued_at" not in job:
                    self.stop_process()
                finished = any("result" in e for e in self.progress(job_id))
                if job.get("more"):
                    # Cancelling a "find more" search returns the job to where it was.
                    job.update(status=job.pop("more")["previous"], error=None)
                    job.pop("queued_at", None)
                    self.save()
                    return {"id": job_id, "status": job["status"]}
                if finished:
                    # Cancelling an extra render keeps the job and its finished clips.
                    job.update(status="done", error=None)
                    job.pop("active_edit", None)
                    job.pop("active_upgrade", None)
                    job.pop("edit_render_options", None)
                    job.setdefault("finished_at", self.last_progress_time(job))
                    job.pop("queued_at", None)
                    self.save()
                    return {"id": job_id, "status": "done"}
                job["status"] = "cancelled"
                self.save()
                return {"id": job_id, "status": "cancelled"}
            for directory in (self.root / "output", self.runs):
                path = directory / job_id
                if path.exists():
                    shutil.rmtree(path)
            del self.jobs[job_id]
            self.save()
            return {"id": job_id, "status": "removed"}


VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
_durations: dict[tuple[str, float], float | None] = {}


def library_key(path: Path) -> str:
    import hashlib
    return hashlib.sha1(str(path.resolve()).encode()).hexdigest()[:16]


def video_duration(path: Path) -> float | None:
    stat = path.stat()
    cache = (str(path), stat.st_mtime)
    if cache not in _durations:
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                  str(path)], capture_output=True, text=True, timeout=20).stdout.strip()
            _durations[cache] = float(out) if out else None
        except (OSError, ValueError, subprocess.SubprocessError):
            _durations[cache] = None
    return _durations[cache]


def library_entries(root: Path, jobs: list[dict]) -> list[dict]:
    """Every video we still have: uploads/downloads referenced by jobs + input/streams."""
    entries: dict[str, dict] = {}
    def add(path: Path, name: str, job: dict | None) -> None:
        if not path.is_file() or path.suffix.lower() not in VIDEO_SUFFIXES or path.name.endswith(".part"):
            return
        key = library_key(path)
        entry = entries.setdefault(key, {"key": key, "name": name, "path": path, "size": path.stat().st_size,
                                         "added": path.stat().st_mtime, "jobs": 0, "last_job": None})
        if job:
            entry["jobs"] += 1
            if not entry["last_job"] or job.get("created_at", "") > entry["last_job"]["created_at"]:
                entry["last_job"] = {"id": job["id"], "created_at": job.get("created_at", "")}
    for job in jobs:
        if job.get("status") in ("uploading", "expired") or "source" not in job:
            continue
        try:
            add(source_path(root, job), job.get("name") or "video", job)
        except (OSError, ValueError):
            continue
    streams = root / "input/streams"
    if streams.is_dir():
        for path in streams.iterdir():
            add(path, path.stem, None)
    result = []
    for e in sorted(entries.values(), key=lambda e: -e["added"]):
        result.append({k: v for k, v in e.items() if k != "path"} | {"duration": video_duration(e["path"])})
    return result


def library_path(root: Path, jobs: list[dict], key: str) -> tuple[Path, str]:
    for job in jobs:
        if job.get("status") in ("uploading", "expired") or "source" not in job:
            continue
        try:
            path = source_path(root, job)
        except (OSError, ValueError):
            continue
        if path.is_file() and library_key(path) == key:
            return path, job.get("name") or path.name
    streams = root / "input/streams"
    if streams.is_dir():
        for path in streams.iterdir():
            if path.is_file() and library_key(path) == key:
                return path, path.name
    raise HTTPException(404, "Video not found.")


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
            if not (root / "work/brands.json").exists():
                save_json(root / "work/brands.json", brands.catalog(root / "work"))
            queue = JobQueue(root, lock.fileno())
            queue.start()
            app.state.queue = queue
            async def sweep_uploads() -> None:
                while True:
                    await asyncio.sleep(30)
                    queue.expire_uploads()

            sweeper = asyncio.create_task(sweep_uploads())
            try:
                yield
            finally:
                sweeper.cancel()
                await asyncio.gather(sweeper, return_exceptions=True)
                queue.close()

    app = FastAPI(lifespan=lifespan)
    app.include_router(brands.routes(root / "work"))
    app.include_router(music.routes(root / "assets/music"))

    # Password gate for sharing via a public tunnel (enabled when CLIPFORGE_PASSWORD is set).
    password = os.environ.get("CLIPFORGE_PASSWORD", "")
    if password:
        import base64
        import secrets

        from fastapi.responses import Response

        @app.middleware("http")
        async def require_password(request: Request, call_next):  # type: ignore[no-untyped-def]
            if request.url.path != "/api/status":
                ok = False
                header = request.headers.get("authorization", "")
                if header.lower().startswith("basic "):
                    try:
                        user, _, given = base64.b64decode(header[6:]).decode().partition(":")
                        want_user = os.environ.get("CLIPFORGE_USER", "")
                        ok = secrets.compare_digest(given, password) and (
                            not want_user or secrets.compare_digest(user.strip().lower(), want_user))
                    except Exception:
                        ok = False
                if not ok:
                    return Response("Password required", status_code=401,
                                    headers={"WWW-Authenticate": 'Basic realm="ClipForge"'})
            return await call_next(request)

    @app.get("/api/status")
    def status() -> dict:
        return {"pid": os.getpid()}

    def require_upload_space() -> None:
        if shutil.disk_usage(root / "input" if (root / "input").is_dir() else root).free < 5_000_000_000:
            raise HTTPException(507, "Less than 5 GB of disk space is free. Free up space before uploading.")

    def create_upload(data: UploadRequest, chat: UploadFile | None = None) -> dict:
        require_upload_space()
        if data.vibe not in VIBES:
            raise HTTPException(422, "Unknown vibe.")
        validate_web_music(root / "assets/music", data.music)
        name = video_name(data.name)
        if "\x00" in name or len(os.fsencode(name + ".part")) > 255:
            raise HTTPException(422, "Invalid video filename.")
        job_id = uuid.uuid4().hex
        folder = root / "input/uploads" / job_id
        run = app.state.queue.runs / job_id
        folder.mkdir(parents=True)
        try:
            (folder / (name + ".part")).touch()
            if chat:
                run.mkdir()
                with (run / "chat.json").open("xb") as output:
                    shutil.copyfileobj(chat.file, output, length=1024 * 1024)
            options = data.model_dump(exclude={"name", "size"}) | {"chat": bool(chat)}
            options.update(brand_choice(root / "work", data.brand))
            app.state.queue.enqueue(job_id, name, str(folder / name), options, data.size)
        except Exception:
            shutil.rmtree(folder)
            if run.exists():
                shutil.rmtree(run)
            raise
        return {"id": job_id, "received": 0, "size": data.size, "status": "uploading"}

    @app.post("/api/uploads", status_code=201)
    def begin_upload(data: UploadRequest) -> dict:
        return create_upload(data)

    @app.post("/api/uploads/with-chat", status_code=201)
    def begin_chat_upload(metadata: Annotated[Json[UploadRequest], Form()], chat: UploadFile) -> dict:
        return create_upload(metadata, chat)

    @app.get("/api/uploads/{job_id}")
    def upload_offset(job_id: str) -> dict:
        queue = app.state.queue
        with queue.changed:
            queue.expire_uploads()
            return queue.upload_state(job_id)

    @app.put("/api/uploads/{job_id}")
    async def upload_chunk(job_id: str, offset: int, request: Request) -> dict:
        return await app.state.queue.receive(job_id, offset, request)

    @app.get("/api/library")
    def library() -> dict:
        queue = app.state.queue
        with queue.changed:
            jobs = list(queue.jobs.values())
        free = shutil.disk_usage(root).free
        return {"videos": library_entries(root, jobs), "free_bytes": free}

    @app.delete("/api/library/{key}")
    def delete_video(key: str) -> dict:
        queue = app.state.queue
        with queue.changed:
            jobs = list(queue.jobs.values())
            if any(j["status"] in ("queued", "running", "rendering", "uploading") and "source" in j
                   and library_key(source_path(root, j)) == key for j in jobs if not j["source"].startswith("http")):
                raise HTTPException(409, "This video is being processed. Try again when its job finishes.")
        path, _ = library_path(root, jobs, key)
        allowed = [(root / "input").resolve()]
        if not any(str(path.resolve()).startswith(str(a) + os.sep) for a in allowed):
            raise HTTPException(403, "This video can't be deleted from here.")
        path.unlink(missing_ok=True)
        if path.parent.parent.resolve() == (root / "input/uploads").resolve():
            try:
                path.parent.rmdir()
            except OSError:
                pass
        return {"deleted": key}

    @app.post("/api/jobs", status_code=202)
    def submit(file: Annotated[UploadFile | None, File()] = None,
               url: Annotated[str, Form()] = "", library: Annotated[str, Form()] = "", clips: Annotated[str, Form(pattern=r"^(auto|[1-9]|10)$")] = "auto",
               content: Annotated[Literal["auto", "talk", "gaming"], Form()] = "auto",
               format: Annotated[Literal["vertical", "landscape", "square"], Form()] = "vertical",
               effects: Annotated[Effects, Form()] = "balanced",
               music: Annotated[Music, Form()] = "auto",
               brand: Annotated[str, Form()] = "default",
               chat: Annotated[UploadFile | None, File()] = None,
               vibe: Annotated[str, Form()] = "auto",
               length: Annotated[Literal["short", "medium", "long"], Form()] = "medium",
               style: Annotated[CaptionStyle, Form()] = "bold",
               hook_style: Annotated[HookStyle, Form()] = "auto",
               quality: Annotated[Quality, Form()] = "hd",
               fast: Annotated[bool, Form()] = False,
               captions: Annotated[Literal["roman", "native", "english"], Form()] = "roman",
               instructions: Annotated[str, Form()] = "") -> dict:
        url = url.strip()
        library = library.strip()
        if sum(map(bool, (file, url, library))) != 1:
            raise HTTPException(422, "Choose one video file, one link, or one of your videos.")
        reused: tuple[Path, str] | None = None
        if library:
            with app.state.queue.changed:
                reused = library_path(root, list(app.state.queue.jobs.values()), library)
        if file or chat:
            require_upload_space()
        if vibe not in VIBES:
            raise HTTPException(422, "Unknown vibe.")
        validate_web_music(root / "assets/music", music)
        if url:
            try:
                parsed = urlsplit(url)
                valid = parsed.scheme in ("http", "https") and parsed.hostname and not any(c.isspace() for c in url)
            except ValueError:
                valid = False
            if not valid:
                raise HTTPException(422, "Enter a full HTTP or HTTPS video link.")
        job_id = uuid.uuid4().hex
        options = {"content": content, "format": format, "chat": bool(chat), "clips": clips, "vibe": vibe, "length": length,
                   "style": style, "hook_style": hook_style, "quality": quality, "fast": fast,
                   "captions": captions, "instructions": instructions,
                   "effects": effects, "music": music, **brand_choice(root / "work", brand)}
        source = name = url
        if reused:
            source, name = str(reused[0]), reused[1]
        upload = root / "input/uploads" / job_id
        run = root / "work/web-jobs" / job_id
        try:
            if chat:
                run.mkdir(parents=True)
                with (run / "chat.json").open("xb") as output:
                    shutil.copyfileobj(chat.file, output, length=1024 * 1024)
            if file:
                name = video_name(file.filename or "video")
                upload.mkdir(parents=True)
                target = upload / name
                with target.open("xb") as output:
                    shutil.copyfileobj(file.file, output, length=1024 * 1024)
                    if output.tell() == 0:
                        raise HTTPException(422, "The uploaded video is empty.")
                source = str(target)
            app.state.queue.enqueue(job_id, name, source, options)
        except Exception:
            if run.exists():
                shutil.rmtree(run)
            if upload.exists():
                shutil.rmtree(upload)
            raise
        return {"id": job_id}

    @app.get("/api/push/key")
    def push_key() -> dict:
        return {"key": app.state.queue.keys["public"]}

    @app.post("/api/push/subscribe")
    def subscribe(request: SubscribeRequest) -> dict:
        app.state.queue.subscribe(request)
        return {"subscribed": True}

    @app.get("/brand")
    def brand_page() -> FileResponse:
        return FileResponse(root / "web/dist/index.html")

    @app.get("/job/{job_id}")
    def job_page(job_id: str) -> FileResponse:
        return FileResponse(root / "web/dist/index.html")

    @app.get("/api/jobs")
    def history() -> list[dict]:
        queue = app.state.queue
        with queue.changed:
            return [queue.summary(j) for j in reversed(queue.jobs.values())]

    @app.get("/api/jobs/{job_id}")
    def detail(job_id: str) -> dict:
        return app.state.queue.detail(job_id)

    @app.post("/api/jobs/{job_id}/render", status_code=202)
    def render(job_id: str, request: RenderRequest) -> dict:
        return app.state.queue.choose(job_id, request.clips, request.model_dump(exclude={"clips", "shown"}), request.shown)

    @app.post("/api/jobs/{job_id}/upgrade", status_code=202)
    def upgrade(job_id: str, request: UpgradeRequest) -> dict:
        return app.state.queue.queue_upgrade(job_id, request.clips, request.variant)

    @app.get("/api/jobs/{job_id}/clips/{index}/edit")
    def editor(job_id: str, index: int, variant: str | None = None) -> dict:
        queue = app.state.queue
        with queue.changed:
            return queue.editor(job_id, index, variant).draft

    @app.post("/api/jobs/{job_id}/clips/{index}/edit", status_code=202)
    def edit_clip(job_id: str, index: int, request: ClipEdit, variant: str | None = None) -> dict:
        return app.state.queue.queue_edit(job_id, index, variant, request)

    @app.post("/api/jobs/{job_id}/more", status_code=202)
    def more(job_id: str, request: MoreRequest) -> dict:
        return app.state.queue.queue_more(job_id, request)

    @app.post("/api/jobs/{job_id}/show-more", status_code=202)
    def show_more(job_id: str) -> dict:
        return app.state.queue.queue_more(job_id, None)

    @app.post("/api/jobs/{job_id}/retry", status_code=202)
    def retry(job_id: str) -> dict:
        return app.state.queue.retry(job_id)

    @app.get("/api/jobs/{job_id}/download.zip")
    def download_zip(job_id: str) -> StreamingResponse:
        queue = app.state.queue
        with queue.changed, ExitStack() as handles:
            job = queue.get(job_id)
            if job["status"] == "expired":
                raise HTTPException(410, "These clips expired.")
            directory = root / "output" / job_id
            files = {}
            if job["status"] not in ("done", "cancelled", "error"):
                raise HTTPException(409, "Wait for rendering to finish.")
            if directory.resolve() != root.resolve() / "output" / job_id:
                raise HTTPException(404, "Clip directory unavailable.")
            for path in sorted(directory.rglob("*.mp4")):
                if any(part.startswith("tmp") for part in path.relative_to(directory).parts[:-1]):
                    continue
                if path.is_file() and path.resolve() == directory.resolve() / path.relative_to(directory):
                    files[path.relative_to(directory).as_posix()] = handles.enter_context(path.open("rb"))
            if not files:
                raise HTTPException(404, "No finished clips.")
            opened = handles.pop_all()
            return StreamingResponse(zip_chunks(files, opened), media_type="application/zip",
                                     background=BackgroundTask(opened.close),
                                     headers={"Content-Disposition": f'attachment; filename="clips-{job_id}.zip"'})

    @app.get("/media/source/{job_id}")
    def source(job_id: str) -> FileResponse:
        queue = app.state.queue
        with queue.changed:
            job = queue.get(job_id)
            if job["status"] == "expired":
                raise HTTPException(410, "Source expired.")
            path = source_path(root, job)
            if not path.is_file():
                raise HTTPException(404, "Source video unavailable.")
            mime = mimetypes.guess_type(path.name)[0] or ""
            return FileResponse(path, media_type=mime if mime.startswith("video/") else "application/octet-stream",
                                headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/media/{job_id}/{rank}.poster.jpg")
    def poster(job_id: str, rank: int) -> FileResponse:
        queue = app.state.queue
        with queue.changed:
            job = queue.get(job_id)
            directory = root / "output" / job_id
            if job["status"] == "expired":
                raise HTTPException(410, "Poster expired.")
            target = directory / f"{rank:02d}.poster.jpg"
            if target.is_file():
                return FileResponse(target)
            path = source_path(root, job)
            if not path.is_file():
                raise HTTPException(404, "Source video unavailable.")
            moment = next((c for c in job.get("candidates", []) if c["index"] == rank), None)
            directory.mkdir(exist_ok=True)
        if moment is None and "candidates" not in job:
            # Early jobs stored their selection only in the pipeline cache.
            selection = root / "work" / f"{slug(path.stem)}-{file_id(path)}" / "clips.json"
            if selection.is_file():
                clips = json.loads(selection.read_text())["clips"]
                if 1 <= rank <= len(clips):
                    moment = clips[rank - 1]
        if moment is None:
            raise HTTPException(404, "Clip unavailable.")
        midpoint = (moment["start"] + moment["end"]) / 2
        try:
            with workspace_lock(root / "work"):
                write_poster(path, target, midpoint)
        except FileNotFoundError:
            raise HTTPException(404, "Poster unavailable.")
        return FileResponse(target)

    @app.delete("/api/jobs/{job_id}")
    def delete(job_id: str, action: Literal["cancel", "remove"] | None = None) -> dict:
        return app.state.queue.delete(job_id, action)

    app.mount("/media", StaticFiles(directory=root / "output", check_dir=False), name="media")
    app.mount("/", StaticFiles(directory=root / "web/dist", html=True, check_dir=False), name="web")
    return app


app = create_app()
