"""Half-second highlight evidence on the source timeline. Decode media in bounded blocks."""
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
import time
import wave
from collections.abc import Iterator
from pathlib import Path
from typing import TextIO

import cv2
import numpy as np

from . import facecam
from .moments import save_json

STEP = .5
HYPE_WORDS = set("bro what yo run chase cops dead crash clutch bhai kya arey arre bhaag bhag भाई क्या अरे भाग بھائی کیا بھاگ".split())
HYPE_PHRASES = ("no way", "let's go", "lets go", "oh my god")
LAUGH = re.compile(r"\b(?:ha(?:ha)+|lol+|lmao|laugh(?:s|ing|ter)?)\b", re.I)
EMOTE = re.compile(r"\b(?:lol+|lmao|kekw|w+|pog(?:gers|champ)?|omegalul)\b", re.I)


def fetch_chat(url: str, work: Path) -> Path | None:
    target = work / "source.live_chat.json"
    if target.exists():
        return target
    checked = work / "chat-unavailable"
    try:
        # Recheck later since platforms can publish the replay after the VOD becomes available.
        if checked.exists() and time.time() - checked.stat().st_mtime < 3600:
            return None
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            subprocess.run([sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist",
                            "--skip-download", "--write-subs", "--sub-langs", "live_chat",
                            "--retries", "1", "--socket-timeout", "10", "-o", f"{tmp}/source.%(ext)s",
                            "--", url], check=True, timeout=180, stdout=subprocess.DEVNULL)
            replay = Path(tmp) / target.name
            if not replay.is_file():
                checked.touch()
                return None
            replay.replace(target)
        return target
    except (OSError, subprocess.SubprocessError):
        return None


def array_items(stream: TextIO, prefix: str) -> Iterator[dict]:
    """Stream a Twitch export's comments array, including compact single-line exports."""
    header = re.compile(r'"comments"\s*:\s*\[')
    buf = prefix.lstrip()
    if buf.startswith("["):
        buf = buf[1:]
    else:
        while not (match := header.search(buf)):
            chunk = stream.read(65536)
            if not chunk:
                return
            buf = buf[-64:] + chunk
        buf = buf[match.end():]
    decoder = json.JSONDecoder()
    while True:
        buf = buf.lstrip(" \r\n\t,")
        if buf.startswith("]"):
            return
        try:
            row, end = decoder.raw_decode(buf)
        except json.JSONDecodeError:
            chunk = stream.read(65536)
            if not chunk or len(buf) > 2_000_000:
                return
            buf += chunk
            continue
        if isinstance(row, dict):
            yield row
        buf = buf[end:]


def chat_rows(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8-sig") as stream:
        first = stream.readline(65536)
        while first and first.isspace():
            first = stream.readline(65536)
        if not first:
            return
        try:
            row = json.loads(first)
        except ValueError:
            yield from array_items(stream, first)
            return
        if isinstance(row, list):
            yield from row
        elif "comments" in row:
            yield from row["comments"]
        else:
            yield row
            for line in stream:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue


def chat_counts(path: Path, size: int) -> tuple[np.ndarray, np.ndarray]:
    counts, emotes = np.zeros(size), np.zeros(size)
    for row in chat_rows(path):
        try:
            if "content_offset_seconds" in row:
                time = float(row["content_offset_seconds"])
                message = row["message"]
                flags = [bool(message.get("emoticons") or any(f.get("emoticon") for f in message.get("fragments", []))
                              or EMOTE.search(message.get("body", "")))]
            elif "time_in_seconds" in row:
                time = float(row["time_in_seconds"])
                flags = [bool(row.get("emotes") or EMOTE.search(row.get("message") or ""))]
            else:
                replay = row["replayChatItemAction"]
                time = float(replay.get("videoOffsetTimeMsec", row.get("videoOffsetTimeMsec"))) / 1000
                flags = []
                for action in replay.get("actions", []):
                    item = action.get("addChatItemAction", {}).get("item", {})
                    for renderer in ("liveChatTextMessageRenderer", "liveChatPaidMessageRenderer", "liveChatPaidStickerRenderer"):
                        if renderer in item:
                            runs = item[renderer].get("message", {}).get("runs", [])
                            flags.append(any("emoji" in r or EMOTE.search(r.get("text", "")) for r in runs))
            i = math.floor(time / STEP)
            if 0 <= i < size:
                counts[i] += len(flags)
                emotes[i] += sum(flags)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            continue
    return counts, emotes


def baseline(values: np.ndarray) -> np.ndarray:
    padded = np.pad(values, (20, 20), mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(padded, 41), axis=1)


def spike(values: np.ndarray, floor: float) -> np.ndarray:
    typical = baseline(values)
    return np.clip((values - typical) / (2 * typical + floor), 0, 1)


def transcript_signal(words: list[dict], size: int) -> tuple[np.ndarray, np.ndarray]:
    voice = np.zeros(size, dtype=bool)
    excitement = np.zeros(size)
    recent: list[str] = []
    last_end = -10.
    for w in words:
        i = int(w["start"] / STEP)
        if not 0 <= i < size:
            continue
        voice[i:max(i + 1, math.ceil(w["end"] / STEP))] = True
        raw = w["text"].lower().replace("’", "'")
        word = raw.strip(" .,?!:;\"()[]")
        if w["start"] - last_end > 1.5:
            recent.clear()
        phrase = " ".join([*recent, word])
        repeated = bool(recent and recent[-1] == word)
        score = .48 * (word in HYPE_WORDS) + .32 * ("!" in raw) + .38 * repeated
        score += .75 * any(phrase == p or phrase.endswith(" " + p) for p in HYPE_PHRASES)
        excitement[i] = max(excitement[i], min(1., score + .7 * bool(LAUGH.search(raw))))
        recent = [*recent[-1:], word]
        last_end = w["end"]
    return voice, excitement


def audio_signal(path: Path, voice: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    level, pitch, bands = np.zeros((3, len(voice)))
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
            raise ValueError("expected mono PCM16")
        rate = wav.getframerate()
        for i in range(len(level)):
            raw = wav.readframes(round(rate * STEP))
            if not raw:
                break
            samples = np.frombuffer(raw, "<i2").astype(float) / 32768
            level[i] = np.sqrt(np.mean(samples ** 2))
            if level[i] < .003:
                continue
            # Short spectra retain transients and voiced fundamentals within the half-second.
            frames = np.array_split(samples, max(1, len(samples) // 800))
            block = np.stack([f[:len(frames[-1])] for f in frames])
            power = abs(np.fft.rfft(block * np.hanning(block.shape[1]))) ** 2
            hz = np.fft.rfftfreq(block.shape[1], 1 / rate)
            if voice[i]:
                band = (hz >= 80) & (hz <= 450)
                if band.any():
                    pitch[i] = hz[band][power.mean(axis=0)[band].argmax()]
            else:
                outside = (hz < 180) | (hz > 3000)
                bands[i] = np.sqrt(power[:, outside].sum(axis=1).max()) / block.shape[1]
    jump = np.zeros_like(pitch)
    consecutive = (pitch[:-1] > 0) & (pitch[1:] > 0)
    jump[1:] = np.where(consecutive, np.clip((pitch[1:] - pitch[:-1]) / 140, 0, 1), 0)
    loud = spike(level, .065)
    return (np.clip(.8 * loud + .28 * jump + .25 * np.clip(level / .22, 0, 1), 0, 1) * voice,
            np.clip(.65 * spike(bands, .025) + .35 * loud, 0, 1) * ~voice)


def _decode_motion(cmd: list[str], size: int, scenes: list[dict], *, samples_per_step: int = 2) -> np.ndarray:
    width, height = 160, 90
    motion = np.zeros(size)
    previous = None
    scene = 0
    step_hz = samples_per_step / STEP
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        assert proc.stdout
        total = samples_per_step * size
        n = -1
        for n in range(total):
            raw = proc.stdout.read(width * height)
            if len(raw) != width * height:
                break
            frame = np.frombuffer(raw, np.uint8).reshape(height, width)
            if previous is not None:
                diff = cv2.absdiff(previous, frame)
                while scene < len(scenes) and scenes[scene]["end"] <= n / step_hz:
                    scene += 1
                if scene < len(scenes) and (box := scenes[scene].get("facecam")):
                    x, y, w, h = box
                    diff[int(y * height):math.ceil((y + h) * height), int(x * width):math.ceil((x + w) * width)] = 0
                # A small moving target can be lost in a whole-frame mean. Include local action.
                tiles = diff.reshape(9, 10, 16, 10).mean(axis=(1, 3))
                energy = max(diff.mean(), .45 * tiles.max()) / 255
                motion[n // samples_per_step] = max(motion[n // samples_per_step], energy)
            previous = frame
        # Allow rounding differences between the container duration and decoded frames.
        proc.stdout.close()
        status = proc.wait()
        if previous is None or (status and n < total - 1):
            raise ValueError("incomplete video decode")
    return motion


def visual_motion(path: Path, size: int, scenes: list[dict]) -> np.ndarray:
    base = ["-an", "-vf", "fps=4,scale=160:90:flags=area", "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    try:
        return _decode_motion(["ffmpeg", "-nostdin", "-v", "error", "-hwaccel", "videotoolbox", "-i", str(path), *base],
                              size, scenes, samples_per_step=2)
    except (OSError, ValueError, subprocess.SubprocessError):
        return _decode_motion(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), *base],
                              size, scenes, samples_per_step=2)


def visual_motion_keyframes(path: Path, size: int) -> np.ndarray:
    """Fast keyframe-only motion scan for talk videos (~40-50x faster on long 60fps AV1/HEVC VODs)."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-skip_frame", "nokey", "-i", str(path), "-an",
           "-vf", "fps=2,scale=160:90:flags=area", "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    return _decode_motion(cmd, size, [], samples_per_step=1)


def peaks(curve: np.ndarray, channels: dict[str, np.ndarray], rate: np.ndarray,
          duration: float) -> list[dict]:
    blocked = np.zeros(len(curve), dtype=bool)
    found = []
    for i in np.argsort(-curve, kind="stable"):
        if curve[i] < .46:
            break
        # A long plateau produces one onset. Avoid nominating shoulders of a stronger nearby peak.
        if blocked[i] or (i and curve[i] <= curve[i - 1]) or curve[i] < curve[i:i + 4].max():
            continue
        blocked[max(0, i - 12):i + 13] = True
        t, score = i * STEP, float(curve[i])
        labels = [k for k, v in channels.items() if v[i] >= .32]
        found.append({"time": t, "score": round(score, 3), "reason": " + ".join(labels),
                      "start": max(0., t - round(8 + 12 * score)), "end": min(duration, t + 2 + 3 * score),
                      "chatRate": float(rate[i]) if "chat" in labels else 0})
    return found


def cached_analysis(cache: Path, duration: float) -> dict | None:
    size = max(1, math.ceil(duration / STEP))
    try:
        saved = json.loads(cache.read_text())
        for field in ("curve", "motion"):
            if field == "motion" and saved[field] is None:
                continue
            if len(saved[field]) != size or not all(0 <= value <= 1 for value in saved[field]):
                return None
        for peak in saved["peaks"]:
            if not (0 <= peak["start"] <= peak["time"] < peak["end"] <= duration
                    and 0 <= peak["score"] <= 1 and math.isfinite(peak["chatRate"])
                    and isinstance(peak["reason"], str)):
                return None
        if isinstance(saved["peaks"], list):
            return saved
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def analyze(src: Path, audio: Path, words: list[dict], duration: float, chat: Path | None,
            cache: Path, *, gaming: bool = True) -> dict:
    if saved := cached_analysis(cache, duration):
        return saved
    size = max(1, math.ceil(duration / STEP))
    try:
        voice, text = transcript_signal(words, size)
    except (KeyError, ValueError, TypeError, OverflowError) as exc:
        print(f"Transcript signals unavailable ({exc})", flush=True)
        voice, text = np.zeros(size, dtype=bool), np.zeros(size)
    channels = {"hype words": text}
    try:
        channels["loud reaction"], channels["game burst"] = audio_signal(audio, voice)
    except Exception as exc:
        print(f"Hype audio unavailable ({exc})", flush=True)
    scenes: list[dict] = []
    if gaming:
        try:
            scenes = facecam.clip_plan(src, cache.parent / "source-facecam.json", duration)
        except Exception:
            scenes = []
    motion = None
    try:
        motion = visual_motion(src, size, scenes) if gaming else visual_motion_keyframes(src, size)
        channels["motion/flash"] = np.clip(.65 * spike(motion, .09) + .35 * motion / .22, 0, 1)
    except Exception as exc:
        print(f"Hype motion unavailable ({exc})", flush=True)
    rate = np.zeros(size)
    if chat:
        try:
            counts, emotes = chat_counts(chat, size)
            # Rolling one-second counts are already in messages per second.
            rate = counts + np.r_[0, counts[:-1]]
            density = (emotes + np.r_[0, emotes[:-1]]) / np.maximum(rate, 1)
            count_spike = spike(rate, 6) * (.82 + .18 * density)
            emote_spike = spike(density, .65) * np.clip(rate / 8, 0, 1)
            channels["chat"] = np.maximum(count_spike, .9 * emote_spike)
        except Exception as exc:
            print(f"Chat replay unavailable ({exc})", flush=True)
    values = np.stack(list(channels.values()))
    strongest = values.max(axis=0)
    curve = np.clip(strongest + .36 * (values.sum(axis=0) - strongest), 0, 1)
    result = {"curve": curve.round(3).tolist(), "motion": None if motion is None else motion.round(4).tolist(),
              "peaks": peaks(curve, channels, rate, duration)}
    try:
        save_json(cache, result)
    except OSError:
        pass
    return result


def cache_key(words_file: Path, chat: Path | None) -> str:
    digest = hashlib.sha256()
    for path in (words_file, chat):
        if path:
            try:
                with path.open("rb") as stream:
                    digest.update(hashlib.file_digest(stream, "sha256").digest())
            except OSError:
                pass
    return digest.hexdigest()[:20]


def annotate(clips: list[dict], data: dict) -> None:
    """Keep the snapshot self-contained for rendering after another job analyzes the source."""
    for clip in clips:
        lo, hi = math.floor(clip["start"] / STEP), math.ceil(clip["end"] / STEP)
        samples = data["curve"][lo:hi]
        clip["sparkline"] = [float(group.max()) for group in np.array_split(samples, min(40, len(samples)))] if samples else []
        clip["hypePeaks"] = [p for p in data["peaks"] if clip["start"] <= p["time"] < clip["end"]]
        # Keep only quiet visual intervals. Missing motion evidence disables dead-air cuts.
        quiet: list[list[float]] = []
        for i, motion in enumerate((data["motion"] or [])[lo:hi], lo):
            if motion < .025:
                if quiet and quiet[-1][1] == i * STEP:
                    quiet[-1][1] += STEP
                else:
                    quiet.append([i * STEP, (i + 1) * STEP])
        clip["quietMotion"] = quiet
