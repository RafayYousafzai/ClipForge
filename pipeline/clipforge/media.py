"""Thin ffmpeg/ffprobe helpers."""
import hashlib
import json
import math
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np

COLOR_GRADES = {
    "natural": "eq=contrast=1.04:saturation=1.07",
    "punch": "eq=contrast=1.08:saturation=1.14",
    "cinema": "eq=contrast=1.06:saturation=0.96:gamma=0.97",
    "none": "",
}


def download_path(directory: Path, url: str) -> Path:
    key = hashlib.sha256(url.encode()).hexdigest()[:20]
    return directory / f"url-{key}.mp4"


def probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    data = json.loads(out)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    num, den = video.get("avg_frame_rate", "30/1").split("/")
    fps = float(num) / float(den) if float(den) else 30.0
    # Respect rotation metadata (phone videos)
    rotation = int(video.get("tags", {}).get("rotate", 0)) % 360
    for sd in video.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(sd["rotation"]) % 360
    w, h = int(video["width"]), int(video["height"])
    if rotation in (90, 270):
        w, h = h, w
    duration = video.get("duration") or data["format"]["duration"]
    title = data["format"].get("tags", {}).get("title", "")
    return {"width": w, "height": h, "fps": fps, "duration": float(duration), "title": title,
            "has_audio": any(s["codec_type"] == "audio" for s in data["streams"])}


def write_poster(src: Path, target: Path, seconds: float) -> None:
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        frame = Path(tmp) / "poster.jpg"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(seconds), "-i", str(src),
                        "-map", "0:v:0", "-frames:v", "1", "-vf", "scale=-2:640",
                        "-q:v", "3", str(frame)], check=True)
        frame.replace(target)


def extract_audio(src: Path, dst: Path) -> Path:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(dst)],
        check=True,
    )
    return dst


def _adaptive_silence_db(src: Path, start: float, end: float) -> float:
    """Estimate active speech level inside this clip and return a sensible silence threshold (dB)."""
    try:
        raw = subprocess.check_output(
            ["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-t", str(max(0.5, end - start)),
             "-i", str(src), "-map", "0:a:0", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
        )
        pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        block = 800  # 100 ms windows
        usable = len(pcm) // block * block
        if usable < block:
            return -32.0
        rms = np.sqrt(np.mean(pcm[:usable].reshape(-1, block) ** 2, axis=1))
        active = rms[rms > 1e-4]
        if not len(active):
            return -32.0
        speech_level = float(np.percentile(active, 75))
        speech_db = 20.0 * math.log10(max(speech_level, 1e-5))
        return max(-42.0, min(-22.0, round(speech_db - 18.0, 1)))
    except (OSError, subprocess.SubprocessError, ValueError):
        return -32.0


def detect_silence(src: Path, start: float, end: float) -> list[tuple[float, float]]:
    """Return measured silence in source seconds using an adaptive threshold for this clip."""
    noise_db = _adaptive_silence_db(src, start, end)
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-nostats", "-hide_banner", "-ss", str(start), "-t", str(end - start),
         "-i", str(src), "-map", "0:a:0", "-af", f"silencedetect=noise={noise_db:g}dB:d=0.40",
         "-f", "null", "-"], check=True, capture_output=True, text=True,
    )
    intervals = []
    onset = None
    for edge, value in re.findall(r"silence_(start|end): ([-+.0-9eE]+)", proc.stderr):
        if edge == "start":
            onset = max(start, start + float(value))
        elif onset is not None:
            intervals.append((onset, min(end, start + float(value))))
            onset = None
    return intervals


def cut(src: Path, start: float, end: float, dst: Path) -> Path:
    """Frame-accurate cut, re-encoded to H.264 so the renderer can seek it cleanly."""
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{end - start:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            str(dst),
        ],
        check=True,
    )
    return dst


def _measure_lufs(src: Path, start: float, duration: float) -> float | None:
    """Return EBU R128 integrated loudness (LUFS) for a slice of src, or None if silent/unmeasurable."""
    try:
        proc = subprocess.run(
            ["ffmpeg", "-nostdin", "-nostats", "-hide_banner", "-ss", str(start), "-t", str(max(0.5, duration)),
             "-i", str(src), "-map", "0:a:0", "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
            check=True, capture_output=True, text=True,
        )
        matches = re.findall(r"\bI:\s*([-+]?\d+(?:\.\d+)?)\s*LUFS", proc.stderr)
        if not matches:
            return None
        lufs = float(matches[-1])
        return lufs if math.isfinite(lufs) and lufs > -55.0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def cut_edits(src: Path, spans: list[tuple[int, int]], dst: Path, slow_index: int | None = None, *,
              fps: int = 30, master_audio: bool = True, color_grade: str = "natural") -> None:
    """Trim both streams on one frame clock with click-free audio crossfades and broadcast vocal mastering."""
    from .edit import REPLAY_SPEED

    origin = min(start for start, _ in spans)
    last = max(end for _, end in spans)
    info = probe(src)
    has_audio = info.get("has_audio", True)
    audio = "[0:a]" if has_audio else "anullsrc=r=48000:cl=stereo,"
    video_inputs = "".join(f"[vsrc{i}]" for i in range(len(spans)))
    audio_inputs = "".join(f"[asrc{i}]" for i in range(len(spans)))
    lufs = _measure_lufs(src, origin / fps, (last - origin + 2) / fps) if master_audio and has_audio else None
    if lufs is not None:
        gain_db = max(-14.0, min(18.0, -15.0 - lufs))
        audio_master = (
            f"{audio}aresample=48000,highpass=f=75,volume={gain_db:.2f}dB,"
            "acompressor=threshold=-16dB:ratio=2.4:attack=8:release=110:makeup=1,"
            "alimiter=limit=0.82:attack=2:release=35:level=false"
        )
    else:
        audio_master = f"{audio}aresample=48000"
    filters = [f"[0:v]split={len(spans)}{video_inputs}",
               f"{audio_master},asplit={len(spans)}{audio_inputs}"]
    samples_per_frame = 48000 // fps
    replay_fade = round(.12 * 48000)
    cut_fade = round(.018 * 48000)
    # Index each crossfade by the incoming span. Short adjacent cuts cap its length.
    overlap: dict[int, int] = {}
    for i in range(1, len(spans)):
        is_replay_edge = slow_index is not None and (i == slow_index or i - 1 == slow_index)
        want = replay_fade if is_replay_edge else cut_fade
        prev_len = (spans[i - 1][1] - spans[i - 1][0]) * samples_per_frame
        curr_len = (spans[i][1] - spans[i][0]) * samples_per_frame
        cap = min(want, prev_len // 3, curr_len // 3)
        if cap >= 64:
            overlap[i] = cap
    audio_join = "[a0]"
    for i, (start, end) in enumerate(spans):
        a, b = start - origin, end - origin
        frames = b - a
        before = overlap.get(i, 0)
        after = overlap.get(i + 1, 0)
        video = f"[vsrc{i}]fps={fps},trim=start_frame={a}:end_frame={b},setpts=PTS-STARTPTS"
        audio_filter = ""
        if i == slow_index:
            frames = round(frames / REPLAY_SPEED)
            # Supply lookahead for minterpolate right through the last source frame.
            video = (f"[vsrc{i}]trim=start={a / fps}:end={b / fps},setpts=PTS-STARTPTS,"
                     "tpad=stop_mode=clone:stop=2,"
                     f"minterpolate=fps={max(60, fps)}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"
                     f"settb=AVTB,setpts=PTS/{REPLAY_SPEED},fps={fps},tpad=stop_mode=clone:stop_duration=1,"
                     f"trim=end_frame={frames}")
            # Replay carries both edge handles so fade-down/up land cleanly on its neighbor boundaries.
            samples = frames * samples_per_frame + before + after
            first_sample = max(0, b * samples_per_frame - frames * samples_per_frame - before)
            audio_filter = ",lowpass=f=1200,volume=0.15"
            if not after:
                audio_filter += f",afade=t=out:ss={max(0, samples - replay_fade)}:ns={min(replay_fade, samples)}"
        else:
            # For non-replay jump cuts, the outgoing span supplies the 18ms overlap tail.
            # If the next span IS slow_index, slow_index already supplies that handle via `before`.
            tail = 0 if (slow_index is not None and i + 1 == slow_index) else after
            first_sample = a * samples_per_frame
            samples = frames * samples_per_frame + tail
        audio_part = (f"[asrc{i}]atrim=start_sample={first_sample}:end_sample={first_sample + samples},"
                      f"asetpts=PTS-STARTPTS,apad=whole_len={samples}{audio_filter}")
        filters.extend([f"{video}[v{i}]", f"{audio_part}[a{i}]"])
        if i:
            join = f"acrossfade=ns={overlap[i]}:c1=tri:c2=tri" if i in overlap else "concat=n=2:v=0:a=1"
            filters.append(f"{audio_join}[a{i}]{join}[joined_audio{i}]")
            audio_join = f"[joined_audio{i}]"
    enhance = info["height"] < 1080
    grade = COLOR_GRADES.get(color_grade, "")
    vchain: list[str] = []
    if enhance:
        vchain.append("hqdn3d=1:1:2:2,scale=-2:1080:flags=lanczos,unsharp=5:5:0.75")
    if grade:
        vchain.append(grade)
    output = "[joined]" if vchain else "[v]"
    filters.append("".join(f"[v{i}]" for i in range(len(spans))) + f"concat=n={len(spans)}:v=1:a=0{output}")
    if vchain:
        filters.append(f"[joined]{','.join(vchain)}[v]")
    common = ["-y", "-v", "error", "-ss", str(origin / fps),
              "-t", str((last - origin + 2) / fps), "-i", str(src),
              "-filter_complex", ";".join(filters), "-map", "[v]", "-map", audio_join,
              "-pix_fmt", "yuv420p", "-g", str(fps),
              "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
    hw_cmd = ["ffmpeg", "-hwaccel", "videotoolbox", *common,
              "-c:v", "h264_videotoolbox", "-q:v", "74", "-c:a", "aac_at", "-b:a", "256k",
              "-movflags", "+faststart", str(dst)]
    sw_cmd = ["ffmpeg", *common,
              "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-c:a", "aac", "-b:a", "256k",
              "-movflags", "+faststart", str(dst)]
    try:
        res = subprocess.run(hw_cmd, capture_output=True)
        if res.returncode != 0 or not dst.is_file() or dst.stat().st_size < 1024:
            raise subprocess.CalledProcessError(res.returncode or 1, hw_cmd)
    except (OSError, subprocess.CalledProcessError):
        subprocess.run(sw_cmd, check=True)


def finalize_master(src: Path, dst: Path) -> None:
    """Ensure publish-ready Rec.709 color tags, faststart moov atom, and -14 LUFS / -1 dBTP mastered audio."""
    info = probe(src)
    has_audio = info.get("has_audio", True)
    audio_chain = "alimiter=limit=0.891:attack=3:release=40:level=false"
    if has_audio:
        lufs = _measure_lufs(src, 0.0, info.get("duration", 60.0))
        if lufs is not None:
            gain_db = max(-6.0, min(10.0, -14.0 - lufs))
            if abs(gain_db) >= 0.2:
                audio_chain = f"volume={gain_db:.2f}dB,{audio_chain}"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src),
           "-c:v", "copy",
           "-bsf:v", "h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1:video_full_range_flag=0"]
    if has_audio:
        cmd.extend(["-af", audio_chain, "-c:a", "aac", "-b:a", "256k"])
    else:
        cmd.extend(["-an"])
    cmd.extend(["-movflags", "+faststart", str(dst)])
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError:
        # Fallback without bitstream filter if stream is non-H.264 or lacks VUI headers.
        fallback = ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-c:v", "copy"]
        if has_audio:
            fallback.extend(["-af", audio_chain, "-c:a", "aac", "-b:a", "256k"])
        else:
            fallback.extend(["-an"])
        fallback.extend(["-movflags", "+faststart", str(dst)])
        subprocess.run(fallback, check=True)
