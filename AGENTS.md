# ClipForge — agent guide

Turns long videos (streams, podcasts, interviews) into a few high-retention vertical (9:16, 1080x1920) clips, fully automatically. Runs locally on an Apple Silicon Mac.

## Layout
- `pipeline/` — Python 3.12 (uv, venv at `pipeline/.venv`). Orchestration, transcription, clip selection, face tracking, FastAPI server.
  - `clipforge/cli.py` entry point: `pipeline/.venv/bin/python -m clipforge.cli <video>` (supports `--style bold|clean|pill|kinetic|neon`, `--hook-style auto|editorial|glass|pill|off`, `--quality hd|draft`, `--fast`, `--fps auto|30|60`, `--color-grade`, `--music`, `--no-proofread`)
  - `media.py` ffmpeg/ffprobe helpers (adaptive silence detect, 18ms jump-cut audio crossfades, VideoToolbox HW cut + `-g 30` keyframes with libx264 fallback, zero-latency measured EBU R128 mastering + `finalize_master` to `-14 LUFS` / `-1 dBTP` Rec.709 `bt709` `yuv420p`) · `transcribe.py` mlx-whisper word timestamps + lossless English early-exit lang detect · `voice.py` HTDemucs (MPS pre-loaded) + SpeechBrain ECAPA diarization · `select_clips.py` Claude via `claude -p --json-schema` (parallel multi-window Opus/Sonnet selection + batched 5-per-prompt Sonnet review, no-spoiler curiosity hooks) · `captions.py` subword merge, stretched-word trim, parallel Haiku proofreading (`proofread_many`), n-gram emphasis · `reframe.py` downscaled YuNet + cached MediaPipe blendshapes + anti-avatar filter + HSV scene cuts + deadzone smoothing · `facecam.py` gaming facecam + 10Hz strided opening faces + burned-in subtitle detector · `hype.py` 44× faster keyframe motion scan on talk / VideoToolbox decode on gaming · `music.py` 10 Hz RMS envelope ducking + `/api/music` custom tracks · `brands.py` brand templates · `server.py` local web app & queue with Preview (`draft`) → one-click `POST /api/jobs/{id}/upgrade` to 1080p HD (`./clipforge start|share|stop`).
- `render/` — Remotion 4 (React 18, TypeScript). Composition id `Clip` (`Clip.tsx`, `Captions.tsx`, `HookCard.tsx`, `safeZone.ts`, `Gaming.tsx`, `effects.ts`, `sound.ts`, `timeline.ts`, `types.ts`). Uses Remotion's patched `chrome-headless-shell` (`--gl=angle` Metal GPU + `Page.remotionCreateFramePool` shared-memory capture, persistent hardlinked bundle cache in `work/remotion-bundle/`), single-decode canvas for `wide`/`split`/`contain`, and 2× parallel multi-clip rendering.
  - Clip videos are copied into `render/public/jobs/<job>/` and referenced with `staticFile()`.
  - 48 kHz stereo music beds in `assets/music/{hype,funny,emotional,chill,custom}/` (`scripts/make_music.py`) and 48 kHz stereo SFX in `render/public/sfx/` (`render/scripts/make-sfx.mjs`).
- `web/` — React + Vite local UI (`web/dist/` served by `server.py`).
- `work/<job>/` cache (words.json, clips.json, reframe/burned/proofread caches, props) · `output/<job>/` finished clips · `input/` sample videos.

## Recent State & Next Focus
- **Completed (Production Quality + Trendy Visuals + N4 Speed Optimization)**:
  - **Production Quality & Visuals**: Broadcast Rec.709 `bt709`/`yuv420p` + `-14 LUFS`/`-1 dBTP` mastering, 4K (`height<=2160`) downloads (`-N 8`), dynamic fps (30fps talk / 60fps gaming), anti-avatar reframing, upper-third headroom, 5 trendy caption presets, 4 animated hook styles, Reels/TikTok safe zones, jump-cut zoom toggling, 48 kHz stereo music/SFX + RMS audio ducking + custom music uploader.
  - **N4 End-to-End Speedups (Measured on Apple M5 Pro)**: `chrome-headless-shell` + `--gl=angle` Metal GPU + Apple VideoToolbox HW encode + persistent bundle cache + single-decode canvas + 2× parallel rendering cut 3-clip renders from **~13 min → 32.9s (540p Preview) / 45.2s (1080p HD)** (**17–24× faster**), single clip from **246.6s → 11.7s Preview / 14.8s HD Upgrade**, and 88-min AV1 `hype.analyze` from **156.5s → 3.53s (44.4× faster)**. Added Preview (540p) + one-click Upgrade to 1080p HD + Fast Mode (Sonnet) across CLI, server, and Web UI.
  - All 94 Python tests, 8 Remotion tests, and `web` build pass.

## Rules
- Dependencies are already installed. Do NOT add new dependencies without saying so in your final message.
- No network access is available in the sandbox; don't try to download things.
- Keep it simple and readable. No frameworks beyond what's here. Type hints in Python, strict TS.
- Props contract between Python and Remotion is the `ClipProps` type in `render/src/types.ts` — keep both sides in sync.
- Caches in `work/` must make re-runs fast: never re-transcribe a video that already has `words.json`.
- When done, list every file you changed and anything you could not verify.
