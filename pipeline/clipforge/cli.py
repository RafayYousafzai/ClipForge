"""clipforge <video> — turn a long video into polished clips."""
import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import brands, facecam, hype, media, moments, music, preferences, reframe, signals, transcribe, voice
from .captions import (apply_emphasis, assess_words, localize, normalize_words,
                       proofread_captions, proofread_many, reliable_captions)
from .clip_editor import caption_overrides, words_path
from .edit import FPS, HINGLISH_FILLERS, REPLAY_SPEED, edit_words, insert_replay, token
from .moments import VIBES, json_default, save_json
from .ops import file_id, slug, workspace_lock
from .select_clips import build_moment_map, prepare_clips, review_clips, select_clips

ROOT = Path(__file__).resolve().parents[2]
RENDER_DIR = ROOT / "render"
MUSIC_DIR = ROOT / "assets/music"
WORK_DIR = ROOT / "work"
OUT_DIR = ROOT / "output"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


class Progress:
    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.pct = 0
        self._lock = threading.Lock()
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("")

    def emit(self, stage: str, pct: int, message: str, **details: object) -> None:
        with self._lock:
            self.pct = pct
            if self.path:
                with self.path.open("a") as stream:
                    stream.write(json.dumps({"stage": stage, "pct": pct, "message": message, "at": time.time(), **details}, default=json_default) + "\n")


def byte_size(value: int) -> str:
    for unit, size in (("GB", 10**9), ("MB", 10**6), ("KB", 1000)):
        if value >= size:
            return f"{value / size:.1f} {unit}"
    return f"{value} B"


def download_events(lines: Iterable[str], progress: Progress) -> None:
    estimate = 0
    streams: dict[str, int] = {}
    for line in lines:
        total_line = re.fullmatch(r"CF_TOTAL (\d+)", line.strip())
        if total_line:
            estimate = int(total_line[1])
            continue
        match = re.fullmatch(r"CF_BYTES (\S+) (\d+) (\d+|NA) (\d+|NA)", line.strip())
        if not match:
            print(line, end="", flush=True)
            continue
        stream, received, total, eta = match.groups()
        streams[stream] = int(received)
        done = sum(streams.values())
        expected = max(estimate, done - int(received) + int(total)) if total != "NA" else estimate
        parts = ["Downloading"]
        details: dict[str, int] = {}
        if expected:
            pct = min(100, done * 100 // expected)
            parts[0] += f" {pct}%"
            details["download_pct"] = pct
        parts.append(byte_size(done) + (f" / {byte_size(expected)}" if expected else ""))
        if eta != "NA":
            seconds = int(eta)
            details["eta"] = seconds
            parts.append(f"{(seconds + 59) // 60} min left" if seconds >= 60 else f"{seconds} sec left")
        progress.emit("download", max(progress.pct, details.get("download_pct", 0) // 10),
                      " · ".join(parts), **details)


def download(url: str, progress: Progress | None = None) -> Path:
    directory = ROOT / "input"
    directory.mkdir(exist_ok=True)
    target = media.download_path(directory, url)
    if not target.is_file():
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            command = [
                sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--playlist-items", "1",
                "--concurrent-fragments", "8",
                "-f", "bv[height<=2160][ext=mp4]+ba[ext=m4a]/b[height<=2160][ext=mp4]/bv[height<=2160]+ba/b[height<=2160]",
                "--embed-metadata", "--merge-output-format", "mp4", "--remux-video", "mp4",
                "-o", str(Path(tmp) / "source.%(ext)s"),
            ]
            if progress and progress.path:
                command.extend(["--newline", "--progress", "--progress-delta", "2",
                                "--no-simulate", "--print", "before_dl:CF_TOTAL %(filesize,filesize_approx)d",
                                "--progress-template", "download:CF_BYTES %(info.format_id)s %(progress.downloaded_bytes)d "
                                "%(progress.total_bytes,progress.total_bytes_estimate)d %(progress.eta)d"])
                with subprocess.Popen([*command, "--", url], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      text=True, errors="replace") as proc:
                    assert proc.stdout is not None
                    download_events(proc.stdout, progress)
                    if proc.wait():
                        raise RuntimeError(f"Video download failed (exit {proc.returncode}).")
            else:
                subprocess.run([*command, "--", url], check=True)
            (Path(tmp) / "source.mp4").replace(target)
    return target


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("video", help="local video, HTTP(S) link, or cached job directory for --more/--show-more")
    ap.add_argument("--format", choices=["vertical", "landscape", "square"], default="vertical")
    ap.add_argument("--content", choices=["auto", "talk", "gaming"], default="auto")
    ap.add_argument("--separate", choices=["auto", "always", "never"], default="auto",
                    help="isolate vocals for speech analysis (auto for gameplay or noisy audio)")
    ap.add_argument("--queued-render", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--edit-file", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--editor-dir", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--chat", type=Path, help="Twitch or YouTube chat replay JSON")
    ap.add_argument("--replays", action=argparse.BooleanOptionalAction, default=True,
                    help="insert a slow-motion replay at the strongest gaming peak")
    ap.add_argument("--vibe", choices=VIBES, default="auto")
    ap.add_argument("--progress-file", type=Path, help="write JSON lines as the job runs")
    ap.add_argument("--poster-dir", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--out-dir", type=Path, help="write finished MP4s directly to this directory")
    ap.add_argument("-n", "--num-clips", default="auto", metavar="auto|N")
    ap.add_argument("--min", type=int, default=20, help="lower clip length target (s)")
    ap.add_argument("--max", type=int, default=45, help="upper clip length target (s)")
    ap.add_argument("--captions", choices=["roman", "native", "english"], default="roman")
    ap.add_argument("--lang", help="Whisper language code, e.g. hi or en")
    ap.add_argument("--debug-frames", action="store_true", help="write annotated layout previews")
    ap.add_argument("--cold-open", action="store_true", help="preview a strong payoff before the story")
    ap.add_argument("--no-jumpcuts", action="store_true")
    ap.add_argument("--style", choices=["bold", "clean", "pill", "kinetic", "neon"], default="bold")
    ap.add_argument("--hook-style", choices=["auto", "editorial", "glass", "pill", "off"], default="auto")
    ap.add_argument("--quality", choices=["hd", "draft"], default="hd",
                    help="hd (1080p production master) or draft (fast 540p preview)")
    ap.add_argument("--fps", choices=["auto", "30", "60"], default="auto")
    ap.add_argument("--color-grade", choices=["natural", "punch", "cinema", "none"], default="natural")
    ap.add_argument("--emojis", action=argparse.BooleanOptionalAction, default=None,
                    help="show floating emoji accents (defaults by caption style)")
    ap.add_argument("--loop-fade", action="store_true", help="fade the final 0.4s visually into frame 0")
    ap.add_argument("--proofread", action=argparse.BooleanOptionalAction, default=True,
                    help="proofread clip captions with Claude Haiku before rendering")
    ap.add_argument("--speaker-colors", action=argparse.BooleanOptionalAction, default=True,
                    help="tint the active caption by speaker in bold and neon styles")
    ap.add_argument("--music", default="auto", help="auto, off, hype, funny, emotional, chill, custom:<name>, or a local audio file")
    ap.add_argument("--effects", choices=("calm", "balanced", "hype"), default="balanced")
    ap.add_argument("--brand", default="default", help="brand template ID, default, or none")
    ap.add_argument("--brand-json", help=argparse.SUPPRESS)
    ap.add_argument("--instructions", default="")
    ap.add_argument("--fast", action="store_true", help="use Sonnet instead of Opus for faster clip selection")
    ap.add_argument("--model", help="selection model (default: opus for analysis, sonnet for --more/--fast)")
    ap.add_argument("--editor-model", default="sonnet", help="Claude model alias for polishing moments")
    phase = ap.add_mutually_exclusive_group()
    phase.add_argument("--only", metavar="I,J,K", help="render these one-based ranks from cached clips.json")
    ap.add_argument("--selection-file", type=Path, help="save or reuse this job’s selection snapshot")
    ap.add_argument("--reselect", action="store_true", help="ignore cached clip picks")
    phase.add_argument("--select-only", action="store_true", help="stop after picking clips")
    phase.add_argument("--more", action="store_true", help="find additional picks in cached transcript sections")
    phase.add_argument("--show-more", action="store_true", help="reveal the next ten cached picks for free")
    ap.add_argument("--vibes", default="", help="comma-separated vibes for --more")
    ap.add_argument("--request-id", help=argparse.SUPPRESS)
    args = ap.parse_args()
    args.model = args.model or ("sonnet" if (args.more or args.fast) else "opus")

    progress = Progress(args.progress_file)
    try:
        with workspace_lock(WORK_DIR):
            run(args, progress)
    except Exception as exc:
        message = str(exc) or type(exc).__name__
        progress.emit("error", progress.pct, message)
        ap.exit(1, f"ClipForge: {message}\n")


def run(args: argparse.Namespace, progress: Progress) -> None:
    if args.num_clips != "auto" and not re.fullmatch(r"[1-9][0-9]*", args.num_clips):
        raise ValueError("-n must be auto or a positive integer")
    count = None if args.num_clips == "auto" else int(args.num_clips)
    if not music.valid_music_choice(MUSIC_DIR, args.music):
        raise ValueError(f"Music file does not exist: {args.music}")
    if not 0 < args.min <= args.max:
        raise ValueError("Require 0 < --min <= --max")
    remote = args.video.lower().startswith(("http://", "https://"))
    using_cache = args.only is not None or args.more or args.show_more
    if args.vibes and not args.more:
        raise ValueError("--vibes requires --more")
    if using_cache and args.reselect:
        raise ValueError("Cached operations cannot be combined with --reselect")
    if not using_cache:
        progress.emit("download", 0, "Downloading source video" if remote else "Opening local video")
    if remote:
        src = (media.download_path(ROOT / "input", args.video) if using_cache
               else download(args.video, progress))
    else:
        src = Path(args.video).resolve()
    snapshot = args.selection_file
    if (args.more or args.show_more) and src.is_dir():
        snapshot = snapshot or src / "clips.json"
        if not snapshot.is_file():
            raise ValueError("No cached selection in this job directory.")
        job = json.loads(snapshot.read_text()).get("source_id", src.name)
    elif src.is_file():
        job = f"{slug(src.stem)}-{file_id(src)}"
    elif (args.more or args.show_more) and snapshot and snapshot.is_file():
        job = json.loads(snapshot.read_text())["source_id"]
    else:
        raise ValueError(f"Video file does not exist: {src}")
    work = WORK_DIR / job
    picks_file = snapshot or work / "clips.json"
    if args.more or args.show_more:
        if not work.is_dir():
            raise ValueError("No cached analysis. Analyze the video first.")
        with (work / "selection.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            extend_selection(args, progress, work, picks_file)
        return
    if args.only is not None:
        if not picks_file.is_file():
            raise ValueError("No cached selection. Run --select-only first.")
        cached = json.loads(picks_file.read_text())
        clips = cached["clips"]
        if not re.fullmatch(r"[1-9]\d*(,[1-9]\d*)*", args.only):
            raise ValueError("--only expects comma-separated ranks starting at 1")
        indices = [int(rank) for rank in args.only.split(",")]
        if len(set(indices)) != len(indices) or max(indices) > len(clips):
            raise ValueError(f"Choose distinct ranks between 1 and {len(clips)}")
        language, mixed = cached["settings"][2:4]
        if cached.get("source_id", job) != job:
            raise ValueError("The cached selection belongs to a different source video.")
        words = json.loads(words_path(work, cached).read_text())
        if not args.queued_render:
            preferences.record(WORK_DIR / "preferences.json", str(snapshot.resolve()) if snapshot else job,
                               clips, indices, moment_map=picks_file.with_name("moment_map.json"),
                               reactions=cached.get("meta", {}).get("reactions", []))
    work.mkdir(parents=True, exist_ok=True)
    requested = args.content
    if args.only is not None and requested == "auto":
        requested = cached.get("content", "auto")
    content, reason = facecam.content_type(src, work, requested)
    log(f"Content: {content} ({reason})")
    if args.only is None:
        with (work / "selection.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            clips, words, language, mixed = analyze(args, progress, src, work, count, content)
        indices = list(range(1, len(clips) + 1))
    if clips and not args.select_only:
        render(args, progress, src, job, work, clips, indices, words, language, mixed, content)


def analyze(args: argparse.Namespace, progress: Progress, src: Path, work: Path,
            count: int | None, content: str = "talk") -> tuple[list[dict], list[dict], str, bool]:
    info = media.probe(src)
    # 1. Transcribe (cached)
    progress.emit("transcribe", 10, "Preparing the transcript", duration=info["duration"])
    log("transcribing (local Whisper)...")
    audio = work / "audio.wav"

    def ensure_audio() -> None:
        if not audio.exists():
            pending_audio = work / "audio.pending.wav"
            media.extract_audio(src, pending_audio)
            pending_audio.replace(audio)

    gaming = content == "gaming"
    if args.lang and not re.fullmatch("[a-z]{2,3}", args.lang):
        raise ValueError("--lang must be a lowercase Whisper language code")
    if not args.lang and args.captions == "english":
        args.lang = "en"  # English captions: always use a real English transcript
    language, mixed = args.lang or "en", False
    detection = work / "language-decision.json"
    speech_audio: Path | None = None

    def speech_source() -> Path:
        nonlocal speech_audio
        if speech_audio is not None:
            return speech_audio
        vocals = work / "vocals.wav"
        required = args.separate == "always" or (gaming and args.separate == "auto")
        if required and vocals.is_file():
            speech_audio = vocals
            return vocals
        ensure_audio()
        speech_audio = audio
        if args.separate == "never":
            return audio
        try:
            if required or voice.noisy_mix(audio):
                speech_audio = voice.separate(audio, vocals, lambda: progress.emit(
                    "transcribe", progress.pct, "Separating voice from game sound…"))
        except Exception as exc:
            if args.separate == "always":
                raise voice.SeparationError(f"Voice separation failed: {exc}") from exc
            log(f"Voice separation unavailable ({exc}). Using the full mix for speech.")
        return speech_audio

    if args.separate == "always" and info.get("has_audio", True):
        speech_source()
    try:
        if not args.lang and info.get("has_audio", True):
            language, mixed = transcribe.resolve_language(speech_source, detection)
    except voice.SeparationError:
        raise
    except Exception as exc:
        if not gaming:
            raise
        log(f"Language detection unavailable ({exc}). Using {language}.")

    cache = work / language / "words.json"
    if gaming and language == "en":
        gaming_cache = work / "en-gaming-large-v3" / "words.json"
        # Preserve usable existing speech. An empty older talk decode can still benefit from the gaming model.
        if gaming_cache.is_file() or not cache.is_file() or not json.loads(cache.read_text()):
            cache = gaming_cache
    legacy_words = work / "words.json"
    if not cache.exists() and legacy_words.is_file() and not args.lang:
        cache = legacy_words
    cache.parent.mkdir(exist_ok=True)
    progress.emit("transcribe", 12, "Listening to the video", language=language, mixed=mixed)

    def sample(line: str) -> None:
        progress.emit("transcribe", 12, "Listening to the video", snippet=line)

    try:
        if not cache.exists() and not info.get("has_audio", True):
            cache.write_text("[]")
        source = audio if cache.exists() else speech_source()
        words = transcribe.transcribe(source, cache, language, sample if progress.path else None, gaming=gaming)
    except voice.SeparationError:
        raise
    except Exception as exc:
        if not gaming:
            raise
        log(f"Transcript unavailable ({exc}). Selecting from gameplay signals.")
        words = []
        # A later run can retry Whisper while this snapshot stays renderable.
        cache = cache.with_name("unavailable-words.json")
        cache.write_text("[]")
    if words and not all("speaker" in w for w in words) and info.get("has_audio", True):
        try:
            source = speech_source()
            progress.emit("transcribe", 24, "Identifying speakers")
            words = voice.diarize(source, words)
        except voice.SeparationError:
            raise
        except Exception as exc:
            log(f"Speaker labels unavailable ({exc}).")
        else:
            moments.save_json(cache, words)
    log(f"  {len(words)} words")

    if not words and not gaming:
        audio.unlink(missing_ok=True)
        log("No speech detected. No clips to render.")
        progress.emit("done", 100, "No speech detected")
        return [], words, language, mixed

    # 2. Pick moments (cached)
    picks_file = work / "clips.json"
    progress.emit("select", 30, "Selecting moments")
    chat = args.chat
    if chat is None and args.video.lower().startswith(("https://", "http://")):
        chat = hype.fetch_chat(args.video, work)
    key = hype.cache_key(cache, chat)
    hype_file = cache.with_name(f"hype-v1-{key}.json")
    if cache.parent.name == "en-gaming-large-v3":
        key = f"large-v3-{key}"
    map_key = f"{content}-{key}"
    profile = preferences.Profile.load(WORK_DIR / "preferences.json")
    settings = [11, args.cold_open, language, mixed, count, args.min, args.max,
                args.model, args.instructions, args.vibe, args.editor_model, content, key, profile.fingerprint()]
    # The source-level baseline can seed a new web job after another job has paged or searched.
    baseline = work / "initial_clips.json"
    selection_key = hashlib.sha256(json.dumps(settings).encode()).hexdigest()[:20]
    archive = work / f"initial-{selection_key}.json"
    cached = {}
    if not args.reselect:
        if args.selection_file and args.selection_file.is_file():
            snapshot = json.loads(args.selection_file.read_text())
            if isinstance(snapshot, dict) and snapshot.get("source_id") == work.name and snapshot.get("settings") == settings:
                cached = snapshot
        fallbacks = (archive, baseline, picks_file) if args.selection_file else (picks_file, archive, baseline)
        for path in fallbacks:
            if cached or not path.is_file():
                continue
            snapshot = json.loads(path.read_text())
            if isinstance(snapshot, dict) and snapshot.get("settings") == settings:
                cached = snapshot
                break
    moment_map = read_map(work, cache, args.selection_file or picks_file, map_key)
    target = args.selection_file or picks_file
    targets = {target}
    if isinstance(cached, dict) and cached.get("settings") == settings:
        selection = cached
    else:
        try:
            if info.get("has_audio", True):
                ensure_audio()
            reactions = signals.detect_reactions(audio, words) if audio.exists() else []
        except Exception as exc:
            log(f"Audience audio unavailable ({exc}).")
            reactions = []
        progress.emit("select", 31, "Measuring highlight signals")
        data = hype.analyze(src, audio, words, info["duration"], chat, hype_file, gaming=gaming)
        laugh_count = len(reactions)
        message = "Finding standout moments" if reactions else "No live audience detected"
        log(message)
        progress.emit("select", 32, message, laugh_count=laugh_count)
        audio.unlink(missing_ok=True)
        log(f"asking Claude ({args.model}) to select moments...")
        suggested = {}
        new_sections = [] if moment_map is None else None
        candidates = select_clips(words, moments.POOL_SIZE, args.min, args.max, args.model, args.instructions,
                                  hinglish=language == "hi" or mixed, reactions=reactions,
                                  vibe=args.vibe, suggested=suggested, moment_map=new_sections,
                                  gaming=gaming, peaks=data["peaks"], duration=info["duration"], preference=profile.summary())
        if new_sections is not None:
            moment_map = store_map(work, cache, new_sections, map_key)

        def polishing(i: int, total: int) -> None:
            message = f"Polishing moment {i}/{total}"
            progress.emit("select", 33 + 6 * i // total, message)
            log(message)

        # Overlapping windows on long sources may nominate the same moment twice.
        shortlist: list[dict] = []
        for candidate in sorted(candidates, key=lambda c: (c.get("rank", 999), -c["score"])):
            if not any(moments.overlaps(candidate, other) for other in shortlist):
                shortlist.append(candidate)
                if len(shortlist) == moments.POOL_SIZE:
                    break
        reviewed = review_clips(shortlist, words, reactions, args.editor_model, args.cold_open,
                                args.min, args.max, polishing, gaming=gaming, peaks=data["peaks"],
                                cache=work / "editor" / map_key)
        pool = prepare_clips(reviewed, words, info["duration"], moments.POOL_SIZE if count else None,
                             reactions, max_len=args.max, cap=moments.POOL_SIZE, gaming=gaming)
        hype.annotate(pool, data)
        profile.rank(pool, (moment_map or {}).get("sections", []), reactions)
        selection = {"tuned": profile.picks >= 10, "content": content, "duration": info["duration"], "map_key": map_key,
                     "hype_file": str(hype_file.relative_to(work)), "settings": settings, "source_id": work.name,
                     "words_file": str(cache.relative_to(work)),
                     "meta": {"suggested": suggested, "laugh_count": laugh_count, "reactions": reactions},
                     "clips": [], "reserve": pool}
        moments.reveal_page(selection)
        suggested["count"] = min(suggested["count"], len(selection["clips"]))
        targets.update((archive, baseline, picks_file))
    for snapshot in targets:
        moments.save_json(snapshot, selection)
    if moment_map is not None:
        for directory in {snapshot.parent for snapshot in targets} - {cache.parent}:
            moments.save_json(directory / "moment_map.json", moment_map)
    audio.unlink(missing_ok=True)
    emit_picks(progress, selection, f"Found {len(selection['clips'])} moments")
    clips = selection["clips"]
    if not clips:
        progress.emit("done", 100, "No suitable moments found")
    return clips[:count or moments.PAGE_SIZE], words, language, mixed


def read_map(work: Path, cache: Path, target: Path, key: str | None = None) -> dict | None:
    for path in (target.with_name("moment_map.json"), cache.with_name("moment_map.json")):
        if path.is_file():
            data = json.loads(path.read_text())
            if (data.get("source_id") == work.name and data.get("words_file") == str(cache.relative_to(work))
                    and data.get("key") == key):
                return data
    return None


def store_map(work: Path, cache: Path, sections: list[dict], key: str | None = None) -> dict:
    data = {"key": key, "source_id": work.name, "words_file": str(cache.relative_to(work)), "sections": sections}
    moments.save_json(cache.with_name("moment_map.json"), data)
    return data


def emit_picks(progress: Progress, selection: dict, message: str) -> None:
    fields = ("index", "title", "hook", "score", "reason", "start", "end", "duration", "sparkline")
    clips = selection["clips"]
    candidates = [{k: c[k] for k in fields if k in c} for c in clips]
    progress.emit("pick", 40, message, tuned=selection.get("tuned", False), content=selection.get("content", "talk"),
                  candidates=candidates, suggested=selection["meta"]["suggested"],
                  laugh_count=selection["meta"].get("laugh_count"), reserve_count=len(selection.get("reserve", [])),
                  new_from=selection.get("new_from"), added=selection.get("added"))
    log(message)
    for c in clips:
        log(f"  #{c['index']} {c['title']} [{c['score']}] {c['start']:.1f}–{c['end']:.1f}s "
            f"({c['duration']:.1f}s)  “{c['hook']}” — {c['reason']}")
    suggested = selection["meta"]["suggested"]
    log(f"  Recommended: {suggested['count']} clips — {suggested['why']}")


def extend_selection(args: argparse.Namespace, progress: Progress, work: Path, target: Path) -> None:
    source = target if target.is_file() else work / "clips.json"
    if not source.is_file():
        raise ValueError("No cached selection. Analyze the video first.")
    selection = json.loads(source.read_text())
    if selection.get("source_id", work.name) != work.name:
        raise ValueError("The cached selection belongs to a different source video.")
    # Before per-job snapshots, the shared cache stored unnumbered clips.
    for i, clip in enumerate(selection["clips"], 1):
        clip.setdefault("index", i)
        clip.setdefault("duration", round(clip["end"] - clip["start"], 3))
    original_events = target.parent / "progress.jsonl"
    if source != target and original_events.is_file():
        for line in original_events.read_text().splitlines():
            event = json.loads(line)
            if "result" in event:
                rank = event["clip"]
                if not 1 <= rank <= len(selection["clips"]) or selection["clips"][rank - 1]["title"] != event["result"]["title"]:
                    raise ValueError("The original selection for this render is unavailable.")
    if args.request_id and selection.get("request_id") == args.request_id:
        emit_picks(progress, selection, selection["message"])
        return
    if args.show_more:
        profile = preferences.Profile.load(WORK_DIR / "preferences.json")
        if profile.weights:
            reserve = selection.get("reserve", [])
            sections = []
            if any("features" not in clip for clip in reserve):
                legacy_map = read_map(work, words_path(work, selection), target, selection.get("map_key"))
                sections = (legacy_map or {}).get("sections", [])
            profile.rank(reserve, sections, selection["meta"].get("reactions", []))
            selection["tuned"] = profile.picks >= 10
        added = moments.reveal_page(selection)
    else:
        vibes = list(dict.fromkeys(v.strip() for v in args.vibes.split(",") if v.strip()))
        if any(v not in VIBES[1:] for v in vibes):
            raise ValueError("Unknown vibe. Choose from " + ", ".join(VIBES[1:]))
        added = find_more(args, progress, work, target, selection, vibes)
    message = f"Added {added} more moments" if added else "No additional moments found"
    selection.update(request_id=args.request_id, message=message, added=added)
    moments.save_json(target, selection)
    emit_picks(progress, selection, message)


def find_more(args: argparse.Namespace, progress: Progress, work: Path, target: Path,
              selection: dict, vibes: list[str]) -> int:
    cache = words_path(work, selection)
    words = json.loads(cache.read_text())
    gaming = selection.get("content") == "gaming"
    duration = selection.get("duration") or max((w["end"] for w in words), default=0)
    data = {}
    if "hype_file" in selection:
        data = hype.cached_analysis(work / selection["hype_file"], duration) or {}
    peaks = data.get("peaks", [])
    key = selection.get("map_key")
    moment_map = read_map(work, cache, target, key)
    if moment_map is None:
        progress.emit("select", 30, "Indexing the cached transcript")
        moment_map = store_map(work, cache, build_moment_map(words, gaming=gaming, duration=duration, peaks=peaks), key)
    if target.parent != cache.parent:
        moments.save_json(target.with_name("moment_map.json"), moment_map)
    shown = selection["clips"]
    ranked = moments.rank_sections(moment_map["sections"], vibes, shown)
    if not ranked:
        return 0
    progress.emit("select", 32, f"Searching {len(ranked)} transcript sections")
    excerpt = [w for w in words if any(s["start"] <= w["start"] and w["end"] <= s["end"] for s in ranked)]
    if not excerpt and not (gaming and any(s["start"] <= p["time"] < s["end"] for s in ranked for p in peaks)):
        return 0
    _, cold_open, language, mixed, _, lo, hi = selection["settings"][:7]
    lo, hi = args.min, args.max  # the web server always passes the requested length (default: the job's)
    reactions = [(max(lo, s["start"]), min(hi, s["end"])) for lo, hi in selection["meta"].get("reactions", [])
                 for s in ranked if lo < s["end"] and s["start"] < hi]
    suggested: dict = {}
    profile = preferences.Profile.load(WORK_DIR / "preferences.json")
    picks = select_clips(excerpt, moments.PAGE_SIZE, lo, hi, args.model, args.instructions,
                         hinglish=language == "hi" or mixed, vibe=", ".join(vibes) or "auto",
                         reactions=reactions, suggested=suggested, excerpts=ranked, gaming=gaming, duration=duration, peaks=peaks,
                         preference=profile.summary())
    excluded = shown + selection.get("reserve", [])
    picks = [p for p in picks if any(s["start"] <= p["start"] < p["end"] <= s["end"] for s in ranked)
             and not any(moments.overlaps(p, old) for old in excluded)]
    reviewed = review_clips(picks, excerpt, reactions, args.editor_model, cold_open, lo, hi,
                            lambda i, n: progress.emit("select", 34 + 5 * i // n, f"Polishing moment {i}/{n}"),
                            gaming=gaming, peaks=peaks, cache=work / "editor" / (key or cache.parent.name))
    additions = prepare_clips(reviewed, words, duration, None, reactions,
                              max_len=hi, excluded=excluded, within=ranked, gaming=gaming)
    if data:
        hype.annotate(additions, data)
    profile.rank(additions, moment_map["sections"], reactions)
    if additions:
        selection["tuned"] = profile.picks >= 10
        selection["new_from"] = len(shown) + 1
        for clip in additions:
            clip["vibe"] = vibes[0] if len(vibes) == 1 else suggested.get("vibe", "auto")
        moments.append_clips(selection, additions)
        selection["meta"]["suggested"] = {**suggested, "count": min(suggested["count"], len(additions))}
    return len(additions)


def render_movie(command: list[str], on_progress: Callable[[int], None]) -> None:
    last = 0
    with subprocess.Popen(command, cwd=RENDER_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace") as proc:
        assert proc.stdout is not None
        for line in proc.stdout:
            match = re.match(r"(Rendered|Encoded) (\d+)/(\d+)", line.strip())
            if match and int(match[3]):
                fraction = min(1, int(match[2]) / int(match[3]))
                pct = int(90 * fraction if match[1] == "Rendered" else 90 + 9 * fraction)
                if pct > last:
                    last = pct
                    on_progress(pct)
            else:
                print(line, end="", flush=True)
        if proc.wait():
            raise subprocess.CalledProcessError(proc.returncode, command)
    if len(command) >= 5:
        rendered = Path(command[4])
        if rendered.is_file() and rendered.stat().st_size > 1024:
            mastered = rendered.with_name(rendered.stem + ".master.mp4")
            media.finalize_master(rendered, mastered)
            mastered.replace(rendered)


def layout_props(path: Path, info: dict, duration: float, words: list[dict], reactions: list[float],
                 content: str, output_format: str, cache: Path, debug: Path | None, *,
                 reframe_cache: Path | None = None, fps: int = FPS) -> dict:
    landscape = output_format == "landscape"
    full = landscape and abs(info["width"] / info["height"] - 16 / 9) < .02
    if content == "gaming":
        try:
            scenes = facecam.clip_plan(path, cache, duration)
        except Exception as exc:
            log(f"  Facecam analysis unavailable ({exc}). Using full gameplay.")
            scenes = [{"start": 0., "end": duration, "layout": "gameplay", "fit": "contain"}]
    else:
        scenes = [{"start": 0., "end": duration, "layout": "talk"}]

    tracked: dict = {}
    if not full and any(s["layout"] == "talk" for s in scenes):
        if reframe_cache and debug is None and reframe_cache.is_file():
            try:
                tracked = json.loads(reframe_cache.read_text())
                if "hookSec" in tracked:
                    tracked["hookFrame"] = round(tracked["hookSec"] * fps)
            except (OSError, ValueError, TypeError):
                tracked = {}
        if not tracked:
            try:
                tracked = reframe.track(path, words, reactions, duration, debug, single_subject=output_format == "square")
                if reframe_cache and debug is None and tracked:
                    try:
                        save_json(reframe_cache, tracked)
                    except OSError:
                        pass
            except Exception as exc:
                log(f"  Speaker tracking unavailable ({exc}). Using a static crop.")

    segments = []
    for scene in scenes:
        start, end = scene["start"], scene["end"]
        if scene["layout"] == "talk":
            if full:
                segments.append({"start": start, "end": end, "layout": "full"})
                continue
            cursor = start
            fallback = {**scene, "layout": "single"}
            for shot in tracked.get("segments", []):
                lo, hi = max(start, shot["start"]), min(end, shot["end"])
                if lo >= hi:
                    continue
                if lo > cursor:
                    segments.append({**fallback, "start": cursor, "end": lo})
                if shot["layout"] == "wide" and ("cropX" in scene or output_format == "square"):
                    shot = fallback
                segments.append({**shot, "start": lo, "end": hi})
                cursor = hi
            if cursor < end:
                segments.append({**fallback, "start": cursor})
        elif scene["layout"] == "stack":
            segments.append({**scene, "layout": "stack" if output_format == "vertical" else "pip"})
        else:
            fit = {"landscape": "contain", "square": "crop"}.get(output_format, scene["fit"])
            segments.append({**scene, "layout": "gameplay", "fit": fit})
    props = {"format": output_format, "segments": segments}
    if content == "talk" and "hookFrame" in tracked:
        props["hookFrame"] = tracked["hookFrame"]
    return props


def has_headless_shell() -> bool:
    """True when Remotion's patched chrome-headless-shell is installed (shared-memory capture)."""
    if os.environ.get("CLIPFORGE_SYSTEM_CHROME") == "1":
        return False
    folder = RENDER_DIR / "node_modules/.remotion/chrome-headless-shell"
    return folder.is_dir() and any(folder.iterdir())


def _render_source_hash() -> str:
    digest = hashlib.sha256()
    paths: list[Path] = []
    src_dir = RENDER_DIR / "src"
    if src_dir.is_dir():
        paths.extend(sorted(p for p in src_dir.rglob("*") if p.is_file()))
    for extra in ("package.json", "remotion.config.ts"):
        p = RENDER_DIR / extra
        if p.is_file():
            paths.append(p)
    for path in paths:
        digest.update(str(path.relative_to(RENDER_DIR)).encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:16]


def _link_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _link_tree(src_dir: Path, dst_dir: Path) -> None:
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in src_dir.iterdir():
        target = dst_dir / item.name
        if item.is_dir():
            _link_tree(item, target)
        elif item.is_file():
            _link_file(item, target)


def ensure_bundle(remotion: str, scratch: Path, run_dir: Path) -> tuple[str, Path | None]:
    """Reuse a persistent webpack bundle in work/remotion-bundle/<hash> with zero-copy hardlinked assets."""
    if not (RENDER_DIR / "src/index.ts").is_file() or not Path(remotion).is_file():
        return "src/index.ts", None
    bundle_root = WORK_DIR / "remotion-bundle"
    bundle_root.mkdir(parents=True, exist_ok=True)
    cached = bundle_root / _render_source_hash()
    if not (cached / "index.html").is_file():
        with (bundle_root / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not (cached / "index.html").is_file():
                with tempfile.TemporaryDirectory(dir=bundle_root) as tmp:
                    empty_pub = Path(tmp) / "empty-public"
                    empty_pub.mkdir()
                    built = Path(tmp) / "bundle"
                    result = subprocess.run(
                        [remotion, "bundle", "src/index.ts", f"--public-dir={empty_pub}", f"--out-dir={built}"],
                        cwd=RENDER_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                    )
                    if result.returncode:
                        raise RuntimeError(f"Remotion bundle failed: {result.stdout.strip()}")
                    if cached.exists():
                        shutil.rmtree(cached)
                    built.replace(cached)
    entry = scratch / "entry"
    entry.mkdir(parents=True, exist_ok=True)
    for item in cached.iterdir():
        if item.name == "public":
            continue
        if item.is_dir():
            _link_tree(item, entry / item.name)
        elif item.is_file():
            _link_file(item, entry / item.name)
    public = entry / "public"
    bundle_run_dir = public / "jobs" / run_dir.parent.name / run_dir.name
    bundle_run_dir.mkdir(parents=True)
    for name in ("fonts", "sfx"):
        src_pub = RENDER_DIR / "public" / name
        if src_pub.is_dir():
            _link_tree(src_pub, public / name)
    return str(entry), bundle_run_dir


def bundle_run(remotion: str, scratch: Path, run_dir: Path) -> str:
    return ensure_bundle(remotion, scratch, run_dir)[0]


def render(args: argparse.Namespace, progress: Progress, src: Path, job: str, work: Path,
           clips: list[dict], indices: list[int], words: list[dict], language: str, mixed: bool,
           content: str) -> None:
    # 3. Cut, reframe, render each clip
    out_dir = args.out_dir.resolve() if args.out_dir else OUT_DIR / job / time.strftime("%Y-%m-%d_%H-%M")
    out_dir.mkdir(parents=True, exist_ok=True)
    public_job = RENDER_DIR / "public" / "jobs" / job
    public_job.mkdir(parents=True, exist_ok=True)

    remotion = str(RENDER_DIR / "node_modules/.bin/remotion")
    with tempfile.TemporaryDirectory(dir=public_job) as run, tempfile.TemporaryDirectory(dir=work) as scratch:
        run_dir = Path(run)
        template = (json.loads(args.brand_json) if args.brand_json else
                    brands.resolve(WORK_DIR, args.brand)["brandProps"])
        brand = brands.render_props(WORK_DIR, brands.Brand.model_validate(template)) if template else None
        tracks: dict[Path, str] = {}
        tracks_lock = threading.Lock()
        entry, bundle_run_dir = ensure_bundle(remotion, Path(scratch), run_dir)

        if args.captions == "english":
            from .captions import english_text
            english_text([clips[r - 1] for r in indices], work)
        override = json.loads(args.edit_file.read_text()) if args.edit_file else None
        if override and indices != [override["index"]]:
            raise ValueError("An edit must render only its selected clip.")
        if override:
            options = override["options"]
            args.effects = options["effects"]
            if options.get("style"):
                args.style = options["style"]
            if options.get("hook_style"):
                args.hook_style = options["hook_style"]
            if not options["music"]:
                args.music = "off"
            elif args.music == "off":
                args.music = "auto"
        is_draft = getattr(args, "quality", "hd") == "draft"
        try:
            src_fps = media.probe(src).get("fps", FPS)
        except Exception:
            src_fps = FPS
        if args.fps == "60":
            target_fps = 60
        elif args.fps == "30":
            target_fps = 30
        elif is_draft:
            target_fps = 24
        elif content == "gaming" and src_fps >= 48:
            target_fps = 60
        else:
            target_fps = FPS

        assessed = assess_words([word | {"sourceIndex": i} for i, word in enumerate(words)])
        speech = music.speech_intervals(assessed)
        fillers = HINGLISH_FILLERS if content == "talk" and language in ("en", "hi") else set()
        workers = 2 if len(indices) >= 2 else 1
        headless = has_headless_shell()
        cpus = os.cpu_count() or 4
        if headless:
            concurrency = str(min(8, max(4, cpus // 2)) if workers > 1 else min(12, max(6, cpus * 4 // 5)))
        else:
            concurrency = "2"

        # Pre-compute silence/spans/captions and run Haiku caption proofreading in parallel for multi-clip batches.
        prepared: dict[int, dict] = {}
        proofread_todo: list[tuple[int, list[dict], dict]] = []
        for rank in indices:
            c = clips[rank - 1]
            if override:
                c = c | {k: override[k] for k in ("start", "end", "hook")}
                teaser = c.get("teaser")
                if teaser and not (c["start"] <= teaser["start"] < teaser["end"] <= c["end"]):
                    c.pop("teaser")
            silence = []
            if not args.no_jumpcuts and (content != "gaming" or c.get("quietMotion")):
                try:
                    silence = media.detect_silence(src, c["start"], c["end"])
                except (OSError, subprocess.SubprocessError) as exc:
                    log(f"  Silence detection unavailable ({exc}). Keeping clip intact.")
                if content == "gaming":
                    silence = [(max(a, x), min(b, y)) for a, b in silence for x, y in c["quietMotion"]
                               if x < b and a < y]
                    for peak in c.get("hypePeaks", []):
                        t = peak["time"]
                        silence = [(lo, hi) for a, b in silence for lo, hi in
                                   ((a, min(b, t - 1)), (max(a, t + 1), b)) if lo < hi]
            spans, original = edit_words(assessed, c["start"], c["end"], silence,
                                         english=content == "talk" and language == "en" and not mixed,
                                         teaser=c.get("teaser"), fps=target_fps, fillers=fillers)
            peaks = c.get("hypePeaks", [])
            strongest = max(peaks, key=lambda p: p["score"], default=None)
            slow_index = None
            if content == "gaming" and args.replays and strongest and strongest["score"] >= .9:
                spans, original, slow_index = insert_replay(spans, original, strongest["time"], bool(c.get("teaser")), fps=target_fps)
            total_frames = 0
            reaction_times: list[float] = []
            cut_frames: list[int] = []
            payoff_sec = None
            hype_frames: list[int] = []
            replay_frames = None
            for span_index, (lo, hi) in enumerate(spans):
                stretch = 1 / REPLAY_SPEED if span_index == slow_index else 1
                frames = round((hi - lo) * stretch)
                if span_index == slow_index:
                    replay_frames = [total_frames, total_frames + frames]
                if stretch == 1 and (span_index or not c.get("teaser")):
                    hype_frames.extend(total_frames + int(p["time"] * target_fps - lo) for p in peaks
                                       if p["score"] >= .8 and lo <= p["time"] * target_fps < hi)
                if span_index and stretch == 1 and c.get("teaser"):
                    payoff = c["teaser"]["start"] * target_fps
                    if lo <= payoff < hi:
                        payoff_sec = (total_frames + payoff - lo) / target_fps
                if total_frames:
                    cut_frames.append(total_frames)
                for moment in c.get("reaction_moments", []):
                    if lo <= moment * target_fps < hi:
                        reaction_times.append((total_frames + (moment * target_fps - lo) * stretch) / target_fps)
                total_frames += frames
            kept, decision = reliable_captions(original, [round(f * FPS / target_fps) for f in cut_frames])
            if kept and not override:
                kept = normalize_words(kept)
            clip_words = localize(kept, args.captions, work) if kept else []
            prepared[rank] = {
                "clip": c, "spans": spans, "original": original, "slow_index": slow_index,
                "total_frames": total_frames, "reaction_times": reaction_times, "cut_frames": cut_frames,
                "payoff_sec": payoff_sec, "hype_frames": hype_frames, "replay_frames": replay_frames,
                "kept": kept, "decision": decision, "clip_words": clip_words,
            }
            if clip_words and not override and args.proofread and len(clip_words) >= 4:
                proofread_todo.append((rank, clip_words, c))

        if proofread_todo:
            cleaned = proofread_many([(w, ctx) for _, w, ctx in proofread_todo], work)
            for (rank, _, _), updated in zip(proofread_todo, cleaned, strict=True):
                prepared[rank]["clip_words"] = updated

        clip_fractions: dict[int, float] = {rank: 0.0 for rank in indices}
        pct_lock = threading.Lock()

        def render_one(i: int, rank: int) -> None:
            item = prepared[rank]
            c = item["clip"]
            spans = item["spans"]
            original = item["original"]
            slow_index = item["slow_index"]
            total_frames = item["total_frames"]
            reaction_times = item["reaction_times"]
            cut_frames = item["cut_frames"]
            payoff_sec = item["payoff_sec"]
            hype_frames = item["hype_frames"]
            replay_frames = item["replay_frames"]
            kept = item["kept"]
            clip_words = item["clip_words"]
            name = f"{rank:02d}-{slug(c['title'])}"
            log(f"clip {i}/{len(indices)}: {c['title']}")
            log(f"  {item['decision']}")

            def clip_step(stage: str, fraction: float, label: str, **details: object) -> None:
                with pct_lock:
                    clip_fractions[rank] = max(clip_fractions[rank], fraction)
                    if workers == 1:
                        pct = 40 + int(59 * (i - 1 + fraction) / len(indices))
                    else:
                        pct = 40 + int(59 * sum(clip_fractions.values()) / len(indices))
                progress.emit(stage, pct, f"{label} {i}/{len(indices)}", clip=rank, **details)

            clip_step("cut", 0, "Cutting clip")
            cut_path = run_dir / f"{name}.mp4"
            media.cut_edits(src, spans, cut_path, slow_index, fps=target_fps, color_grade=args.color_grade)
            if bundle_run_dir is not None and cut_path.is_file():
                _link_file(cut_path, bundle_run_dir / cut_path.name)
            cut_info = media.probe(cut_path)

            poster = (args.poster_dir or out_dir) / f"{rank:02d}.poster.jpg"
            media.write_poster(cut_path, poster, cut_info["duration"] / 2)

            apply_emphasis(kept, clip_words, c.get("emphasis", []))
            emoji_moments = list(c.get("emoji_moments", []))
            for source_word, label in zip(kept, clip_words, strict=True):
                key = token(source_word["text"])
                if not args.speaker_colors:
                    label.pop("speaker", None)
                for moment in emoji_moments:
                    if token(moment["word"]) == key:
                        label["emoji"] = moment["emoji"]
                        emoji_moments.remove(moment)
                        break
            if override:
                clip_words = caption_overrides(original, clip_words, override["words"])
            labels = {w.pop("sourceIndex"): w["text"] for w in clip_words if "sourceIndex" in w}
            if override and not override["options"]["captions"]:
                clip_words = []
            clip_step("track", 0.25, "Tracking faces for clip")
            edit_id = hashlib.sha256(json.dumps([spans, slow_index, target_fps]).encode()).hexdigest()[:20]
            # FPS-independent timeline key lets Preview (24fps) and HD (30/60fps) share reframe & burned-caption caches.
            timeline_id = hashlib.sha256(json.dumps([
                [(round(a / target_fps, 3), round(b / target_fps, 3)) for a, b in spans],
                slow_index, args.format,
            ]).encode()).hexdigest()[:20]
            framing = layout_props(cut_path, cut_info, total_frames / target_fps, original, reaction_times,
                                   content, args.format, work / f"facecam-v2-{timeline_id}.json",
                                   work / "debug" if args.debug_frames else None,
                                   reframe_cache=work / f"reframe-v1-{timeline_id}.json", fps=target_fps)
            if c["hook"] and args.hook_style != "off":
                opening = framing.get("hookFrame", 0)
                try:
                    framing["hookFaces"] = facecam.opening_faces(
                        cut_path, work / f"hook-faces-v2-{edit_id}-{opening}.json",
                        min(total_frames, round(2.5 * target_fps)), opening)
                except Exception as exc:
                    log(f"  Hook face detection unavailable ({exc}). Using tracked face positions.")
            burned_band = None
            burned_cache = work / f"burned-v1-{timeline_id}.json"
            if burned_cache.is_file():
                try:
                    burned_band = json.loads(burned_cache.read_text())
                except (OSError, ValueError):
                    burned_band = None
            else:
                try:
                    burned_band = facecam.detect_burned_captions(cut_path)
                    try:
                        save_json(burned_cache, list(burned_band) if burned_band else None)
                    except OSError:
                        pass
                except Exception:
                    burned_band = None
            if burned_band:
                log(f"  Detected existing burned-in captions at y={burned_band[0]:.2f}..{burned_band[1]:.2f}")
            try:
                onsets = music.onset_frames(cut_path, target_fps)
            except (OSError, subprocess.SubprocessError) as exc:
                log(f"  Audio onset detection unavailable ({exc}).")
                onsets = []
            try:
                audio_env = music.audio_envelope(cut_path)
            except (OSError, subprocess.SubprocessError):
                audio_env = []
            track = music.select_track(MUSIC_DIR, args.music, args.vibe, c, rank)
            music_src = None
            if track:
                with tracks_lock:
                    if track not in tracks:
                        filename = f"bed-{len(tracks)}{track.suffix.lower()}"
                        bed_dst = run_dir / filename
                        shutil.copyfile(track, bed_dst)
                        if bundle_run_dir is not None:
                            _link_file(bed_dst, bundle_run_dir / filename)
                        tracks[track] = f"jobs/{job}/{run_dir.name}/{filename}"
                    music_src = tracks[track]
            marked_frames = [round(w["start"] * target_fps) for w in clip_words if w.get("marked")]
            if not marked_frames:
                emphasis_set = {token(e) for e in c.get("emphasis", [])}
                marked_frames = [round(w["start"] * target_fps) for w in original if token(w["text"]) in emphasis_set]
            props = {
                "videoSrc": f"jobs/{job}/{run_dir.name}/{name}.mp4",
                "srcWidth": cut_info["width"],
                "srcHeight": cut_info["height"],
                "fps": target_fps,
                "durationSec": total_frames / target_fps,
                "cutFrames": cut_frames,
                **({"replayFrames": replay_frames} if replay_frames else {}),
                "hypeFrames": sorted(hype_frames),
                "style": args.style,
                "hookStyle": args.hook_style,
                **({"hookHighlight": c["hook_highlight"]} if c.get("hook_highlight") else {}),
                **({"emojis": args.emojis} if args.emojis is not None else {}),
                "loopFade": args.loop_fade,
                "safeZone": "social" if args.format == "vertical" else "none",
                **({"burnedCaptionBand": list(burned_band)} if burned_band else {}),
                "musicSrc": music_src,
                "speech": music.edited_speech(speech, spans, slow_index, fps=target_fps),
                **({"audioEnvelope": audio_env} if audio_env else {}),
                "onsetFrames": onsets,
                "emphasisFrames": marked_frames,
                "reactionFrames": [round(t * target_fps) for t in reaction_times],
                "effects": args.effects,
                **({"brand": brand} if brand else {}),
                **framing,
                **({"payoffSec": payoff_sec} if payoff_sec is not None else {}),
                "words": clip_words,
                "hook": c["hook"],
                "emphasis": [e.lower() for e in c["emphasis"]],
            }
            props_path = work / f"{name}.props.json"
            if override:
                props_path = args.edit_file.with_suffix(".props.json")
            run_props = run_dir / props_path.name
            run_props.write_text(json.dumps(props, default=json_default))
            shutil.copyfile(run_props, props_path)

            out = out_dir / f"{name}.mp4"
            clip_step("render", 0.45, "Rendering clip", clip_pct=0)
            log(f"  rendering ({'540p preview' if is_draft else '1080p HD'}, {target_fps}fps, c={concurrency})...")
            render_start = time.monotonic()
            bitrate = "2500k" if is_draft else ("14M" if target_fps >= 48 else "10M")
            jpeg_quality = "82" if is_draft else "95"
            cmd = [remotion, "render", entry, "Clip", "", f"--props={run_props}",
                   f"--concurrency={concurrency}", "--codec=h264", "--hardware-acceleration=if-possible",
                   "--image-format=jpeg", f"--jpeg-quality={jpeg_quality}",
                   "--pixel-format=yuv420p", "--color-space=bt709", f"--video-bitrate={bitrate}"]
            if headless:
                cmd.append("--gl=angle")
            if is_draft:
                cmd.append("--scale=0.5")
            with tempfile.TemporaryDirectory(dir=out_dir) as pending:
                movie = Path(pending) / out.name
                cmd[4] = str(movie)
                render_movie(
                    cmd,
                    lambda pct: clip_step("render", 0.45 + 0.55 * pct / 100, "Rendering clip", clip_pct=pct),
                )
                movie.replace(out)
            log(f"  ✓ {out} (rendered in {time.monotonic() - render_start:.1f}s)")
            result = {key: c[key] for key in ("title", "hook", "score", "reason")}
            if args.editor_dir:
                args.editor_dir.mkdir(parents=True, exist_ok=True)
                render_settings = {"format": args.format, "style": args.style, "hook_style": args.hook_style,
                                   "captions": args.captions, "effects": args.effects, "music": args.music,
                                   "brandProps": template}
                save_json(args.editor_dir / f"{rank}.json", {"labels": labels, "render": render_settings})
            result["duration"] = props["durationSec"]
            result["quality"] = "draft" if is_draft else "hd"
            music_label = (args.music.removeprefix("custom:") if args.music.startswith("custom:")
                           else args.music if args.music in ("auto", "off", *music.MOODS) else "custom")
            result["editing"] = {"effects": args.effects, "music": music_label,
                                 "hook_style": args.hook_style,
                                 "brand": brand["name"] if brand else "ClipForge"}
            clip_step("render", 1, "Finished clip", clip_pct=100, result={**result, "filename": out.name})

        if workers == 1:
            for i, rank in enumerate(indices, 1):
                render_one(i, rank)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(render_one, i, rank) for i, rank in enumerate(indices, 1)]
                for future in futures:
                    future.result()
    log(f"done → {out_dir}")
    progress.emit("done", 100, f"Finished {len(indices)} clips")
    if not args.progress_file:
        subprocess.run(["open", str(out_dir)])


if __name__ == "__main__":
    # Unwind temporary render/download directories when the web worker cancels us.
    def terminate(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    main()
