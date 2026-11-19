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
    from .edit import FPS

    origin = min(start for start, _ in spans)
    last = max(end for _, end in spans)
    info = probe(src)
    audio = "[0:a]" if info.get("has_audio", True) else "anullsrc=r=48000:cl=stereo,"
    filters = ["[0:v]fps=30[base]"]
    video_inputs = "".join(f"[vsrc{i}]" for i in range(len(spans)))
    audio_inputs = "".join(f"[asrc{i}]" for i in range(len(spans)))
    filters.extend([f"[base]split={len(spans)}{video_inputs}",
                    f"{audio}aresample=48000,asplit={len(spans)}{audio_inputs}"])
    parts = []
    for i, (start, end) in enumerate(spans):
        a, b = start - origin, end - origin
        video = f"[vsrc{i}]trim=start_frame={a}:end_frame={b},setpts=PTS-STARTPTS"
        audio_part = f"[asrc{i}]atrim=start_sample={a * 1600}:end_sample={b * 1600},asetpts=PTS-STARTPTS"
        if i == slow_index:
            frames = 2 * (b - a)
            video += f",setpts=2*PTS,fps=30,tpad=stop_mode=clone:stop=2,trim=end_frame={frames}"
            audio_part += f",atempo=0.5,apad,atrim=end_sample={frames * 1600}"
        filters.extend([f"{video}[v{i}]", f"{audio_part}[a{i}]"])
        parts.append(f"[v{i}][a{i}]")
    enhance = info["height"] < 1080
    output = "[joined]" if enhance else "[v]"
    filters.append("".join(parts) + f"concat=n={len(parts)}:v=1:a=1{output}[a]")
    if enhance:
        filters.append("[joined]scale=-2:1080:flags=lanczos,hqdn3d=1:1:2:2,unsharp=5:5:0.8[v]")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(origin / FPS),
                    "-t", str((last - origin + 2) / FPS), "-i", str(src),
                    "-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dst)], check=True)
