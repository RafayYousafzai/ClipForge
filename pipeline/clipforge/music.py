"""Choose local music and locate transient attacks in the final edited audio."""
import subprocess
from bisect import bisect_right
from pathlib import Path
from typing import Literal

import numpy as np

from .edit import FPS, REPLAY_SPEED, Span

Music = Literal["auto", "off", "hype", "funny", "emotional", "chill"]
Effects = Literal["calm", "balanced", "hype"]
MOODS = ("hype", "funny", "emotional", "chill")
VIBE_MOOD = {
    "action": "hype", "clutch": "hype", "motivational": "hype", "rage": "hype", "controversial": "hype",
    "funny": "funny", "fail": "funny", "emotional": "emotional", "drama": "emotional", "wholesome": "emotional",
}


def select_track(library: Path, choice: str, vibe: str, clip: dict, rank: int) -> Path | None:
    if choice == "off":
        return None
    if choice not in ("auto", *MOODS):
        return Path(choice)
    vibe = clip.get("vibe", vibe)
    if vibe == "auto":
        scores = clip.get("features", {}).get("vibes", {})
        vibe = max(scores, key=scores.get) if scores and max(scores.values()) > 0 else "auto"
    mood = VIBE_MOOD.get(vibe, "chill") if choice == "auto" else choice
    tracks = sorted(p for p in (library / mood).glob("*") if p.is_file() and p.suffix.lower() in (".wav", ".mp3"))
    if not tracks:
        raise ValueError(f"No MP3 or WAV tracks in {library / mood}")
    return tracks[(rank - 1) % len(tracks)]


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


def edited_speech(speech: list[tuple[float, float]], spans: list[Span], replay: int | None) -> list[list[float]]:
    mapped = []
    offset = 0
    for i, (lo, hi) in enumerate(spans):
        speed = REPLAY_SPEED if i == replay else 1.
        start, end = lo / FPS, hi / FPS
        index = bisect_right(speech, start, key=lambda interval: interval[1])
        while index < len(speech) and speech[index][0] < end:
            a, b = speech[index]
            mapped.append([offset / FPS + (max(a, start) - start) / speed,
                           offset / FPS + (min(b, end) - start) / speed])
            index += 1
        offset += round((hi - lo) / speed)
    return mapped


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
