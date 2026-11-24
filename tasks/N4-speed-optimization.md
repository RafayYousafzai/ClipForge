# N4 — End-to-End Pipeline Speed Optimization (Completed)

Status: **Completed & verified on Apple M5 Pro (15 CPU cores, 24 GB RAM).**

## Measured Before vs. After (Real 88-Min 1080p60 AV1 Video + Live Job `72c2a2` Clips)

| Stage | Before | After | Speedup |
|---|---:|---:|---:|
| **1 clip Preview (540p, 24fps)** | 246.6s (4m 07s) | **11.67s** (`8.9s` render) | **21.1×** |
| **1 clip HD Upgrade (1080p, 30fps, cached)** | 246.6s (4m 07s) | **14.77s** (`11.5s` render) | **16.7×** |
| **3 clips Preview (540p, 2× parallel)** | ~780s (~13m) | **32.91s** | **23.7×** |
| **3 clips Full HD (1080p, 2× parallel)** | ~780s (~13m) | **45.16s** | **17.3×** |
| **88-min AV1 `hype.analyze` (talk)** | 156.5s (2m 36s) | **3.53s** | **44.4×** |
| **AI Selection + Review (>1h, 25 clips)** | 231s (3m 51s) | **~50s** Opus / **~25s** `--fast` Sonnet | **4.5–9×** |
| **Per-clip prep (proofread + track + cut)** | 24–33s / clip | **~3s** (parallel proofread + cached reframe/burned) | **~8×** |

## Key Optimizations Shipped
1. **Remotion Rendering**: Installed Remotion's patched ARM64 `chrome-headless-shell` (`remotion browser ensure`), fixed `remotion.config.ts` (`process.cwd()`) to prefer it with desktop Chrome fallback, added `--gl=angle` Metal GPU compositing + VideoToolbox HW H.264 (`--video-bitrate=10M`/`14M` instead of `--crf=18`), persistent hardlinked webpack bundle cache (`work/remotion-bundle/`), single-decode `<canvas>` for `wide`/`split`/`contain` blurred backdrops, smart `--fps auto` (30fps talk / 60fps gaming), and 2× parallel multi-clip rendering.
2. **Preview (540p) → One-Click Upgrade to 1080p HD**: Added `--quality draft|hd`, FPS-independent `reframe` + `burned_captions` caching, `POST /api/jobs/{id}/upgrade`, and Web UI Preview/HD badges + `↑ HD` / `Upgrade all to HD` controls.
3. **AI Selection & Proofreading**: Parallelized >1h selection windows + `build_moment_map`, batched `review_clips` (5 candidates/prompt in 1 concurrent wave with per-clip cache & fallback), added `--fast` (Sonnet) toggle, and parallelized Haiku caption proofreading (`proofread_many`).
4. **Media / Face Tracking / Hype / Audio**: 44× faster keyframe motion scan (`-skip_frame nokey`) on talk + VideoToolbox decode on gaming, downscaled YuNet (`MAX_DETECT_WIDTH=960`) + cached `FaceLandmarker`, 10 Hz strided `opening_faces`, `-g 30` + VideoToolbox `cut_edits` with libx264 fallback, lossless English early-exit in `resolve_language`, MPS pre-load in `voice.separate`, and `--concurrent-fragments 8` in `yt_dlp`.
