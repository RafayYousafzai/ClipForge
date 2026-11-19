"""clipforge <video> — long video in, a few polished vertical clips out."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import media, reframe, signals, transcribe
from .captions import localize
from .edit import FPS, edit_words, token
from .select_clips import prepare_clips, review_clips, select_clips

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
    ap.add_argument("-n", "--num-clips", default="auto", metavar="auto|N")
    ap.add_argument("--min", type=int, default=20, help="min clip length (s)")
    ap.add_argument("--max", type=int, default=45, help="max clip length (s)")
    ap.add_argument("--captions", choices=["roman", "native", "english"], default="roman")
    ap.add_argument("--lang", help="Whisper language code, e.g. hi or en")
    ap.add_argument("--debug-frames", action="store_true", help="write annotated layout previews")
    ap.add_argument("--cold-open", action="store_true", help="preview a strong payoff before the story")
    ap.add_argument("--no-jumpcuts", action="store_true")
    ap.add_argument("--style", choices=["bold", "clean", "neon"], default="bold")
    ap.add_argument("--music", type=Path)
    ap.add_argument("--instructions", default="")
    ap.add_argument("--model", default="opus", help="Claude model alias for clip selection")
    ap.add_argument("--reselect", action="store_true", help="ignore cached clip picks")
    ap.add_argument("--select-only", action="store_true", help="stop after picking clips")
    args = ap.parse_args()

    src = args.video.resolve()
    if not src.is_file():
        ap.error(f"Video file does not exist: {src}")
    if args.num_clips != "auto" and not re.fullmatch(r"[1-9][0-9]*", args.num_clips):
        ap.error("-n must be auto or a positive integer")
    count = None if args.num_clips == "auto" else int(args.num_clips)
    if args.music and not args.music.is_file():
        ap.error(f"Music file does not exist: {args.music}")
    if not 0 < args.min <= args.max:
        ap.error("Require -n >= 1 and 0 < --min <= --max")
    job = f"{slug(src.stem)}-{file_id(src)}"
    work = WORK_DIR / job
    work.mkdir(parents=True, exist_ok=True)
    info = media.probe(src)
    log(f"job {job}: {info['width']}x{info['height']} @ {info['fps']:.2f}fps, {info['duration'] / 60:.1f} min")

    # 1. Transcribe (cached)
    log("transcribing (local Whisper)...")
    audio = work / "audio.wav"

    def ensure_audio() -> None:
        if not audio.exists():
            pending_audio = work / "audio.pending.wav"
            media.extract_audio(src, pending_audio)
            pending_audio.replace(audio)

    if args.lang:
        if not re.fullmatch("[a-z]{2,3}", args.lang):
            ap.error("--lang must be a lowercase Whisper language code")
        language, mixed = args.lang, False
    else:
        detection = work / "language-decision.json"
        if not detection.exists():
            ensure_audio()
        language, mixed = transcribe.resolve_language(audio, detection)
    cache = work / language / "words.json"
    cache.parent.mkdir(exist_ok=True)
    if not cache.exists():
        ensure_audio()
    log(f"  language: {language}")
    words = transcribe.transcribe(audio, cache, language)
    log(f"  {len(words)} words")

    if not words:
        audio.unlink(missing_ok=True)
        ap.exit(message="No speech detected. No clips to render.\n")

    # 2. Pick moments (cached)
    picks_file = work / "clips.json"
    settings = [5, args.cold_open, language, mixed, count, args.min, args.max, args.model, args.instructions]
    cached = json.loads(picks_file.read_text()) if picks_file.exists() and not args.reselect else {}
    if isinstance(cached, dict) and cached.get("settings") == settings:
        clips = cached["clips"]
    else:
        ensure_audio()
        reactions = signals.detect_reactions(audio, words)
        audio.unlink()
        log(f"asking Claude ({args.model}) to select moments...")
        candidates = select_clips(words, count, args.min, args.max, args.model, args.instructions,
                                  hinglish=language == "hi" or mixed, reactions=reactions)
        reviewed = review_clips(candidates, words, reactions, args.model, args.cold_open, args.min, args.max)
        clips = prepare_clips(reviewed, words, info["duration"], count, reactions)
        pending = picks_file.with_suffix(".tmp")
        pending.write_text(json.dumps({"settings": settings, "clips": clips}, indent=2))
        pending.replace(picks_file)
    audio.unlink(missing_ok=True)
    for i, c in enumerate(clips, 1):
        log(f"  #{i} [{c['score']}] {c['start']:.1f}-{c['end']:.1f}s  \"{c['hook']}\" — {c['reason']}")
    if args.select_only or not clips:
        return

    # 3. Cut, reframe, render each clip
    out_dir = OUT_DIR / job / time.strftime("%Y-%m-%d_%H-%M")
    out_dir.mkdir(parents=True, exist_ok=True)
    public_job = RENDER_DIR / "public" / "jobs" / job
    public_job.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=public_job) as run:
        run_dir = Path(run)
        music_src = None
        if args.music:
            music_name = "music" + args.music.suffix
            shutil.copyfile(args.music, run_dir / music_name)
            music_src = f"jobs/{job}/{run_dir.name}/{music_name}"

        for i, c in enumerate(clips, 1):
            name = f"{i:02d}-{slug(c['title'])}"
            log(f"clip {i}/{len(clips)}: {c['title']}")
            cut_path = run_dir / f"{name}.mp4"
            silence = [] if args.no_jumpcuts else media.detect_silence(src, c["start"], c["end"])
            spans, original = edit_words(words, c["start"], c["end"], silence,
                                         english=language == "en" and not mixed, teaser=c.get("teaser"))
            media.cut_edits(src, spans, cut_path)
            cut_info = media.probe(cut_path)

            clip_words = localize(original, args.captions, work)
            emphasis = {token(e) for e in c["emphasis"]}
            moments = list(c.get("emoji_moments", []))
            for source_word, label in zip(original, clip_words, strict=True):
                key = token(source_word["text"])
                label["marked"] = key in emphasis
                for moment in moments:
                    if token(moment["word"]) == key:
                        label["emoji"] = moment["emoji"]
                        moments.remove(moment)
                        break
            total_frames = 0
            reaction_times = []
            cut_frames = []
            payoff_sec = None
            for span_index, (lo, hi) in enumerate(spans):
                # The teaser is replayed in the story after its opening preview.
                if span_index and c.get("teaser"):
                    payoff = c["teaser"]["start"] * FPS
                    if lo <= payoff < hi:
                        payoff_sec = (total_frames + payoff - lo) / FPS
                if total_frames:
                    cut_frames.append(total_frames)
                for moment in c.get("reaction_moments", []):
                    if lo <= moment * FPS < hi:
                        reaction_times.append((total_frames - lo) / FPS + moment)
                total_frames += hi - lo
            framing = reframe.track(cut_path, original, reaction_times, total_frames / FPS,
                                    work / "debug" if args.debug_frames else None)
            props = {
                "videoSrc": f"jobs/{job}/{run_dir.name}/{name}.mp4",
                "srcWidth": cut_info["width"],
                "srcHeight": cut_info["height"],
                "durationSec": total_frames / FPS,
                "cutFrames": cut_frames,
                "style": args.style,
                "musicSrc": music_src,
                **framing,
                **({"payoffSec": payoff_sec} if payoff_sec is not None else {}),
                "words": clip_words,
                "hook": c["hook"],
                "emphasis": [e.lower() for e in c["emphasis"]],
            }
            props_path = work / f"{name}.props.json"
            run_props = run_dir / props_path.name
            run_props.write_text(json.dumps(props))
            shutil.copyfile(run_props, props_path)

            out = out_dir / f"{name}.mp4"
            log("  rendering...")
            subprocess.run(
                ["npx", "remotion", "render", "src/index.ts", "Clip", str(out),
                 f"--props={run_props}", "--log=error", "--concurrency=50%"],
                cwd=RENDER_DIR, check=True,
            )
            log(f"  ✓ {out}")
    log(f"done → {out_dir}")
    subprocess.run(["open", str(out_dir)])


if __name__ == "__main__":
    main()
