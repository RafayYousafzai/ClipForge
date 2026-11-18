"""clipforge <video> — long video in, a few polished vertical clips out."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import media, reframe, transcribe
from .select_clips import prepare_clips, select_clips

ROOT = Path(__file__).resolve().parents[2]
RENDER_DIR = ROOT / "render"
WORK_DIR = ROOT / "work"
OUT_DIR = ROOT / "output"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50] or "clip"


def file_id(p: Path) -> str:
    h = hashlib.sha1()
    h.update(str(p.stat().st_size).encode())
    with p.open("rb") as f:
        h.update(f.read(4 * 1024 * 1024))
    return h.hexdigest()[:12]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("video", type=Path)
    ap.add_argument("-n", "--num-clips", type=int, default=3)
    ap.add_argument("--min", type=int, default=20, help="min clip length (s)")
    ap.add_argument("--max", type=int, default=60, help="max clip length (s)")
    ap.add_argument("--model", default="opus", help="Claude model alias for clip selection")
    ap.add_argument("--reselect", action="store_true", help="ignore cached clip picks")
    ap.add_argument("--select-only", action="store_true", help="stop after picking clips")
    args = ap.parse_args()

    src = args.video.resolve()
    if not src.is_file():
        ap.error(f"Video file does not exist: {src}")
    if args.num_clips < 1 or not 0 < args.min <= args.max:
        ap.error("Require -n >= 1 and 0 < --min <= --max")
    job = f"{slug(src.stem)}-{file_id(src)}"
    work = WORK_DIR / job
    work.mkdir(parents=True, exist_ok=True)
    info = media.probe(src)
    log(f"job {job}: {info['width']}x{info['height']} @ {info['fps']:.2f}fps, {info['duration'] / 60:.1f} min")

    # 1. Transcribe (cached)
    log("transcribing (local Whisper)...")
    audio = work / "audio.wav"
    if not (work / "words.json").exists():
        media.extract_audio(src, audio)
    words = transcribe.transcribe(audio, work / "words.json")
    audio.unlink(missing_ok=True)
    log(f"  {len(words)} words")

    if not words:
        ap.exit(message="No speech detected. No clips to render.\n")

    # 2. Pick moments (cached)
    picks_file = work / "clips.json"
    cached_picks = picks_file.exists() and not args.reselect
    if cached_picks:
        clips = json.loads(picks_file.read_text())
    else:
        log(f"asking Claude ({args.model}) to pick the best {args.num_clips} moments...")
        clips = select_clips(transcribe.to_timed_lines(words), args.num_clips, args.min, args.max, args.model)
    clips = prepare_clips(clips, words, info["duration"], args.num_clips)
    if not cached_picks:
        pending = picks_file.with_suffix(".tmp")
        pending.write_text(json.dumps(clips, indent=2))
        pending.replace(picks_file)
    for i, c in enumerate(clips, 1):
        log(f"  #{i} [{c['score']}] {c['start']:.1f}-{c['end']:.1f}s  \"{c['hook']}\" — {c['reason']}")
    if args.select_only or not clips:
        return

    # 3. Cut, reframe, render each clip
    out_dir = OUT_DIR / job
    out_dir.mkdir(parents=True, exist_ok=True)
    public_job = RENDER_DIR / "public" / "jobs" / job
    public_job.mkdir(parents=True, exist_ok=True)

    for i, c in enumerate(clips, 1):
        name = f"{i:02d}-{slug(c['title'])}"
        log(f"clip {i}/{len(clips)}: {c['title']}")
        cut_path = public_job / f"{name}.mp4"
        media.cut(src, c["start"], c["end"], cut_path)

        vertical_source = info["height"] >= info["width"]
        crop = [{"t": 0.0, "x": 0.5}] if vertical_source else reframe.track(cut_path)
        log(f"  tracked subject ({len(crop)} keyframes)")

        clip_words = [
            {"text": w["text"], "start": round(w["start"] - c["start"], 3), "end": round(w["end"] - c["start"], 3)}
            for w in words if w["start"] >= c["start"] and w["end"] <= c["end"]
        ]
        props = {
            "videoSrc": f"jobs/{job}/{name}.mp4",
            "srcWidth": info["width"],
            "srcHeight": info["height"],
            "durationSec": c["end"] - c["start"],
            "crop": crop,
            "words": clip_words,
            "hook": c["hook"],
            "emphasis": [e.lower() for e in c["emphasis"]],
        }
        props_path = work / f"{name}.props.json"
        props_path.write_text(json.dumps(props))

        out = out_dir / f"{name}.mp4"
        log("  rendering...")
        subprocess.run(
            ["npx", "remotion", "render", "src/index.ts", "Clip", str(out),
             f"--props={props_path}", "--log=error", "--concurrency=50%"],
            cwd=RENDER_DIR, check=True,
        )
        log(f"  ✓ {out}")

    shutil.rmtree(public_job, ignore_errors=True)
    log(f"done → {out_dir}")
    subprocess.run(["open", str(out_dir)])


if __name__ == "__main__":
    main()
