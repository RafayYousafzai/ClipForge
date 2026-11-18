# ClipForge — agent guide

Turns long videos (streams, podcasts, interviews) into a few high-retention vertical (9:16, 1080x1920) clips, fully automatically. Runs locally on an Apple Silicon Mac.

## Layout
- `pipeline/` — Python 3.12 (uv, venv at `pipeline/.venv`). Orchestration, transcription, clip selection, face tracking.
  - `clipforge/cli.py` entry point: `pipeline/.venv/bin/python -m clipforge.cli <video>`
  - `media.py` ffmpeg/ffprobe helpers · `transcribe.py` mlx-whisper word timestamps · `select_clips.py` asks Claude via the `claude -p` CLI with `--json-schema` · `reframe.py` OpenCV YuNet face tracking → crop keyframes
- `render/` — Remotion 4 (React 18, TypeScript). Composition id `Clip`, renders the cut clip with reframe + captions + hook.
  - Clip videos are copied into `render/public/jobs/<job>/` and referenced with `staticFile()`.
- `work/<job>/` cache (words.json, clips.json, props) · `output/<job>/` finished clips · `input/` sample videos.

## Rules
- Dependencies are already installed. Do NOT add new dependencies without saying so in your final message.
- No network access is available in the sandbox; don't try to download things.
- Keep it simple and readable. No frameworks beyond what's here. Type hints in Python, strict TS.
- Props contract between Python and Remotion is the `ClipProps` type in `render/src/types.ts` — keep both sides in sync.
- Caches in `work/` must make re-runs fast: never re-transcribe a video that already has `words.json`.
- When done, list every file you changed and anything you could not verify.
