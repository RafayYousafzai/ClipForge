"""Thin ffmpeg/ffprobe helpers."""
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path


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


def detect_silence(src: Path, start: float, end: float) -> list[tuple[float, float]]:
    """Return measured silence in source seconds, analyzing just this clip."""
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-nostats", "-hide_banner", "-ss", str(start), "-t", str(end - start),
         "-i", str(src), "-map", "0:a:0", "-af", "silencedetect=noise=-32dB:d=0.45",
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


def cut_edits(src: Path, spans: list[tuple[int, int]], dst: Path, slow_index: int | None = None) -> None:
    """Trim both streams on one 30fps clock. Seek once near the clip, even on long inputs."""
    from .edit import FPS, REPLAY_SPEED

    origin = min(start for start, _ in spans)
    last = max(end for _, end in spans)
    info = probe(src)
    audio = "[0:a]" if info.get("has_audio", True) else "anullsrc=r=48000:cl=stereo,"
    video_inputs = "".join(f"[vsrc{i}]" for i in range(len(spans)))
    audio_inputs = "".join(f"[asrc{i}]" for i in range(len(spans)))
    filters = [f"[0:v]split={len(spans)}{video_inputs}",
               f"{audio}aresample=48000,asplit={len(spans)}{audio_inputs}"]
    samples_per_frame = 48000 // FPS
    fade_samples = round(.12 * 48000)
    # Index each crossfade by the incoming span. Short adjacent cuts cap its length.
    overlap: dict[int, int] = {}
    if slow_index is not None:
        for neighbor in (slow_index - 1, slow_index + 1):
            if 0 <= neighbor < len(spans):
                lo, hi = spans[neighbor]
                overlap[max(slow_index, neighbor)] = min(fade_samples, (hi - lo) * samples_per_frame)
    audio_join = "[a0]"
    for i, (start, end) in enumerate(spans):
        a, b = start - origin, end - origin
        frames = b - a
        first_sample = a * samples_per_frame
        samples = frames * samples_per_frame
        video = f"[vsrc{i}]fps={FPS},trim=start_frame={a}:end_frame={b},setpts=PTS-STARTPTS"
        audio_filter = ""
        if i == slow_index:
            frames = round(frames / REPLAY_SPEED)
            # Supply lookahead for minterpolate right through the last source frame.
            video = (f"[vsrc{i}]trim=start={a / FPS}:end={b / FPS},setpts=PTS-STARTPTS,"
                     "tpad=stop_mode=clone:stop=2,"
                     "minterpolate=fps=60:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"
                     f"settb=AVTB,setpts=PTS/{REPLAY_SPEED},fps={FPS},tpad=stop_mode=clone:stop_duration=1,"
                     f"trim=end_frame={frames}")
            # Extra handles overlap the neighboring audio without shortening the edit.
            # Play source ambience at native speed, ending at the original splice.
            before, after = overlap.get(i, 0), overlap.get(i + 1, 0)
            samples = frames * samples_per_frame + before + after
            first_sample = max(0, b * samples_per_frame - frames * samples_per_frame - before)
            audio_filter = ",lowpass=f=1200,volume=0.15"
            if not after:
                audio_filter += f",afade=t=out:ss={samples - fade_samples}:ns={fade_samples}"
        audio_part = (f"[asrc{i}]atrim=start_sample={first_sample}:end_sample={first_sample + samples},"
                      f"asetpts=PTS-STARTPTS,apad=whole_len={samples}{audio_filter}")
        filters.extend([f"{video}[v{i}]", f"{audio_part}[a{i}]"])
        if i:
            join = f"acrossfade=ns={overlap[i]}" if i in overlap else "concat=n=2:v=0:a=1"
            filters.append(f"{audio_join}[a{i}]{join}[joined_audio{i}]")
            audio_join = f"[joined_audio{i}]"
    enhance = info["height"] < 1080
    output = "[joined]" if enhance else "[v]"
    filters.append("".join(f"[v{i}]" for i in range(len(spans))) + f"concat=n={len(spans)}:v=1:a=0{output}")
    if enhance:
        filters.append("[joined]hqdn3d=1:1:2:2,scale=-2:1080:flags=lanczos,unsharp=5:5:0.8[v]")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(origin / FPS),
                    "-t", str((last - origin + 2) / FPS), "-i", str(src),
                    "-filter_complex", ";".join(filters), "-map", "[v]", "-map", audio_join,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dst)], check=True)
