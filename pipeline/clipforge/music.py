"""Choose local music, manage custom beds, and locate transient/RMS audio envelopes."""
import json
import re
import subprocess
import tempfile
from bisect import bisect_right
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from fastapi import APIRouter, File, HTTPException, UploadFile

from .edit import FPS, REPLAY_SPEED, Span

Music = str
Effects = Literal["calm", "balanced", "hype"]
MOODS = ("hype", "funny", "emotional", "chill")
BUILTIN_MUSIC = ("auto", "off", *MOODS)
CUSTOM_AUDIO_SUFFIXES = (".mp3", ".wav", ".m4a")
MAX_MUSIC_BYTES = 25_000_000
CUSTOM_NAME = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
VIBE_MOOD = {
    "action": "hype", "clutch": "hype", "motivational": "hype", "rage": "hype", "controversial": "hype",
    "funny": "funny", "fail": "funny", "emotional": "emotional", "drama": "emotional", "wholesome": "emotional",
}


def valid_music_choice(library: Path, choice: str) -> bool:
    if choice in BUILTIN_MUSIC:
        return True
    if choice.startswith("custom:"):
        name = choice.removeprefix("custom:")
        return bool(CUSTOM_NAME.fullmatch(name)) and (library / "custom" / name).is_file()
    return Path(choice).is_file()


def select_track(library: Path, choice: str, vibe: str, clip: dict, rank: int) -> Path | None:
    if choice == "off":
        return None
    if choice.startswith("custom:"):
        name = choice.removeprefix("custom:")
        if not CUSTOM_NAME.fullmatch(name):
            raise ValueError(f"Invalid custom track name: {name}")
        target = library / "custom" / name
        if not target.is_file():
            raise ValueError(f"Custom music track not found: {name}")
        return target
    if choice not in ("auto", *MOODS):
        return Path(choice)
    vibe = clip.get("vibe", vibe)
    if vibe == "auto":
        scores = clip.get("features", {}).get("vibes", {})
        vibe = max(scores, key=scores.get) if scores and max(scores.values()) > 0 else "auto"
    mood = VIBE_MOOD.get(vibe, "chill") if choice == "auto" else choice
    tracks = sorted(p for p in (library / mood).glob("*") if p.is_file() and p.suffix.lower() in (".wav", ".mp3", ".m4a"))
    if not tracks:
        raise ValueError(f"No MP3, M4A or WAV tracks in {library / mood}")
    return tracks[(rank - 1) % len(tracks)]


def custom_tracks(library: Path) -> list[dict]:
    folder = library / "custom"
    if not folder.is_dir():
        return []
    items = []
    for path in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if path.is_file() and path.suffix.lower() in CUSTOM_AUDIO_SUFFIXES and CUSTOM_NAME.fullmatch(path.name):
            items.append({"id": f"custom:{path.name}", "name": path.name, "label": path.stem.replace("-", " ").replace("_", " "),
                          "size": path.stat().st_size})
    return items


def _sanitize_audio_filename(raw: str) -> str:
    leaf = Path(raw.replace("\\", "/")).name
    suffix = Path(leaf).suffix.lower()
    if suffix not in CUSTOM_AUDIO_SUFFIXES:
        raise HTTPException(422, "Choose an MP3, WAV, or M4A music track.")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(leaf).stem).strip(".-_")[:80] or "track"
    return f"{stem}{suffix}"


def _verify_audio_stream(path: Path) -> None:
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(path)], text=True
        )
        streams = json.loads(out).get("streams", [])
        if not any(s.get("codec_type") == "audio" for s in streams):
            raise ValueError("No audio stream")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        raise HTTPException(422, "Upload a valid MP3, WAV, or M4A audio file.") from exc


def routes(library: Path) -> APIRouter:
    router = APIRouter(prefix="/api/music")

    @router.get("")
    def list_music() -> dict:
        return {"tracks": custom_tracks(library)}

    @router.post("", status_code=201)
    def upload_music(file: Annotated[UploadFile, File()]) -> dict:
        name = _sanitize_audio_filename(file.filename or "track.mp3")
        raw = file.file.read(MAX_MUSIC_BYTES + 1)
        if not raw:
            raise HTTPException(422, "The uploaded audio file is empty.")
        if len(raw) > MAX_MUSIC_BYTES:
            raise HTTPException(422, "Choose a music track smaller than 25 MB.")
        folder = library / "custom"
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            candidate = Path(tmp) / name
            candidate.write_bytes(raw)
            _verify_audio_stream(candidate)
            target = folder / name
            candidate.replace(target)
        return {"id": f"custom:{name}", "name": name, "tracks": custom_tracks(library)}

    @router.delete("/{name}")
    def delete_music(name: str) -> dict:
        if not CUSTOM_NAME.fullmatch(name):
            raise HTTPException(422, "Invalid track name.")
        target = library / "custom" / name
        if not target.is_file():
            raise HTTPException(404, "Music track not found.")
        target.unlink()
        return {"deleted": name, "tracks": custom_tracks(library)}

    return router


def speech_intervals(words: list[dict]) -> list[tuple[float, float]]:
    """Coalesce overlapping source words before mapping speech through the edit."""
    speech: list[tuple[float, float]] = []
    for w in words:  # assess_words sorts by start time.
        start, end = w["start"], w["end"]
        if end <= start:
            continue
        if speech and start <= speech[-1][1]:
            speech[-1] = speech[-1][0], max(speech[-1][1], end)
        else:
            speech.append((start, end))
    return speech


def edited_speech(speech: list[tuple[float, float]], spans: list[Span], replay: int | None,
                  *, fps: int = FPS) -> list[list[float]]:
    mapped = []
    offset = 0
    for i, (lo, hi) in enumerate(spans):
        speed = REPLAY_SPEED if i == replay else 1.
        start, end = lo / fps, hi / fps
        index = bisect_right(speech, start, key=lambda interval: interval[1])
        while index < len(speech) and speech[index][0] < end:
            a, b = speech[index]
            mapped.append([offset / fps + (max(a, start) - start) / speed,
                           offset / fps + (min(b, end) - start) / speed])
            index += 1
        offset += round((hi - lo) / speed)
    return mapped


def audio_envelope(path: Path, hz: int = 10) -> list[float]:
    """Return a smooth normalized [0..1] RMS activity envelope at `hz` samples/sec for true audio ducking."""
    rate = 8000
    step = rate // hz
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1",
                                   "-ar", str(rate), "-f", "s16le", "-"])
    pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if not len(pcm):
        return []
    pad = (-len(pcm)) % step
    if pad:
        pcm = np.pad(pcm, (0, pad))
    rms = np.sqrt(np.mean(pcm.reshape(-1, step) ** 2, axis=1))
    ref = max(0.03, float(np.percentile(rms, 85)))
    # Fast attack, gentle release (sidechain-style smoothing).
    norm = np.clip((rms - 0.006) / max(ref - 0.006, 0.02), 0.0, 1.0)
    smoothed = np.empty_like(norm)
    level = 0.0
    for i, value in enumerate(norm):
        level = max(float(value), level * 0.72)
        smoothed[i] = level
    return [round(float(v), 3) for v in smoothed]


def onset_frames(path: Path, fps: int) -> list[int]:
    # A spectrum per output frame keeps pulses aligned through cuts, teasers and slowed replays.
    block = 400
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1",
                                   "-ar", str(block * fps), "-f", "s16le", "-"])
    pcm = np.frombuffer(raw, dtype="<i2")
    blocks = pcm[:len(pcm) // block * block].reshape(-1, block)
    if not len(blocks):
        return []
    spectrum = np.log1p(np.abs(np.fft.rfft(blocks * np.hanning(block) / 32768)))
    flux = np.maximum(0, np.diff(spectrum, axis=0, prepend=np.zeros_like(spectrum[:1]))).sum(axis=1)
    events: list[int] = []
    for frame, attack in enumerate(flux):
        nearby = flux[max(0, frame - fps // 2):frame + fps // 2 + 1]
        if (attack > max(2., 2.2 * np.median(nearby)) and attack == max(flux[max(0, frame-2):frame+3])
                and (not events or frame - events[-1] >= fps * .22)):
            events.append(frame)
    return events
