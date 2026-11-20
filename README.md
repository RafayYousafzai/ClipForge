# ClipForge

Turn a spoken video into captioned 1080×1920 clips on an Apple Silicon Mac.

## Setup

Use Python 3.12, uv, Node.js/npm, FFmpeg (including ffprobe), Chrome, and an authenticated Claude Code CLI.
From the repository root, run these commands to install the locked dependencies:

```sh
(cd pipeline && uv sync --frozen)
(cd render && npm ci)
(cd web && npm ci)
```

Whisper uses the local Hugging Face cache for `mlx-community/whisper-large-v3-turbo`. Provision it before offline transcription.
For face tracking, place OpenCV Zoo’s `face_detection_yunet_2023mar.onnx` in `pipeline/models/`. Without it, clips use a centered crop.
Clip selection requires Claude access on the first run. Subsequent runs reuse transcripts and selections in `work/<job>/`.

## Local web app

Run `./clipforge start` from the repository root. It builds the web app when needed, starts the local server, and opens `http://127.0.0.1:7860`.

Paste a video link or drop a file, choose your settings, and click **Make clips →**. Auto captions keep English and use Roman-script Hinglish for Hindi. With **Clips → Auto**, analysis ranks up to 25 moments and shows the first ten. **Show more (free)** reveals up to ten reserve moments at a time. On the Pick screen or a finished job, **Find more clips** searches for additional moments using your selected vibes and optional instructions. Preview their source timestamps, adjust the recommended selection, then render your picks. Choosing a number upfront renders the top available moments automatically. History shows live progress and each finished clip as it becomes available.

```sh
./clipforge status
./clipforge logs   # follow the server log; Ctrl-C exits the log viewer
./clipforge stop
```

One worker handles analysis and rendering. Jobs waiting for your choice release the worker. After a restart, queued analyses resume and interrupted jobs offer **Retry**. Retrying a render keeps its chosen moments and skips finished files. Cancel keeps finished clips available. Removing a finished, failed, or cancelled job deletes its upload, outputs and history entry. Shared transcript and selection caches stay in `work/`.

The queue is stored in `work/jobs.json`, per-job logs in `work/web-jobs/<id>/`, and web renders in `output/<id>/`. The local API accepts multipart forms at `POST /api/jobs` with one `file` or `url`. Use `GET /api/jobs` for history, `GET /api/jobs/{id}` for progress and clips, and `DELETE /api/jobs/{id}` to cancel or remove. Submit one-based ranks to `POST /api/jobs/{id}/render` as `{"clips":[1,3]}`. Queue a targeted search with `POST /api/jobs/{id}/more` and `{"vibes":["funny","storytelling"],"instructions":"Look for surprise endings"}`. Reveal the next reserve page with `POST /api/jobs/{id}/show-more`. Retry an interrupted job with `POST /api/jobs/{id}/retry`. Interactive API documentation is available at `/docs`.

## Command line

```sh
scripts/make_test_video.sh
./clipforge run input/test.mp4 -n 3
./clipforge run 'https://example.org/video' --vibe funny --min 15 --max 30 \
  --progress-file work/progress.jsonl --out-dir output/highlights
(cd render && npm run render -- out.mp4)
```

Find finished videos in `output/<job>/`. Use `--select-only` to inspect ranked picks. Run the same source with `--only 1,3` to render ranks 1 and 3 from the cached selection. Use `--show-more` to page through the reserve, or `--more --vibes funny,educational --instructions "Look for surprising lessons"` to search again. Both accept the same video or its cached job directory and print the ranks available to render. Use `--reselect` for a fresh full selection.
URL inputs require access to the video host. yt-dlp caches the downloaded MP4 (up to 1080p) in `input/`. An explicit `--out-dir` receives the MP4s directly. Each line of the optional progress file contains a stage, overall percentage, message, and clip number when applicable. The selection cache includes Claude's recommended count, vibe, and reason in `meta.suggested`.
Run `cd render && npm run studio` to preview the default composition.

## Retention editing

```sh
pipeline/.venv/bin/python -m clipforge.cli input/igl-s2e9.mp4
pipeline/.venv/bin/python -m clipforge.cli input/igl-s2e9.mp4 -n 3 --style neon \
  --captions english --music ~/Music/bed.mp3 --instructions "Prefer audience reactions"
```

Whisper detects the spoken language. The default `--captions roman` displays Hindi as Roman-script Hinglish. Choose `native` for the transcript as spoken or `english` for translated captions. Claude Haiku processes only the selected words that need localization. Timings, emphasis and emoji cues stay attached to the source word slots. Localized labels are cached by text and mode.

The default `-n auto` renders the first ten available non-overlapping moments scoring 75 or above, or the best available candidate if all score lower. The initial selection also scores roughly 90-second transcript sections for seven vibes. Follow-up searches send Sonnet the highest-ranked eligible sections (about 10%, with a budget of 6–20 sections when available). Older jobs build the map once from cached words. Use `-n N` to request up to N clips. Selection considers comedy payoffs, laughter and strong reactions. For transcripts longer than an hour, it scores overlapping 20-minute windows and ranks the combined candidates. Changing count, vibe, length, selection model or instructions refreshes the picks and reuses the transcript.

FFmpeg removes long pauses, vocal fillers and repeated “matlab” before face tracking. The edited audio, words and cut points share a 30 fps timeline. The camera follows the dominant face after it holds for over a second. Each clip opens with a 1.5-second hook card and uses word-by-word captions, emphasis zooms and locally synthesized sounds. Caption styles are `bold` (default), `clean` and `neon`. Choose Calm, Balanced (default), or Hype on Home or in Make more clips. Major visual effects are spaced at least 1.5 seconds apart.

Music defaults to Auto and follows the clip’s vibe. To add tracks, drop MP3 or WAV files into `assets/music/<mood>/` under `hype`, `funny`, `emotional`, or `chill`. Each folder ships with an original synth loop. Tracks fade at the clip boundaries and duck to 12% during speech. The CLI accepts `--music auto|off|hype|funny|emotional|chill` or a local file path.

Open **Brand** in the header to save a caption font, colors, a corner logo, and an end-card handle. Mark a template as the workspace default or choose one per render. Templates are saved in `work/brands.json`.

Run `(cd web && npm run build)`, `(cd render && npx tsc --noEmit)`, and `pipeline/.venv/bin/python -m pytest pipeline/tests` for offline checks. The Python suite also runs with `pipeline/.venv/bin/python -m unittest discover -s pipeline/tests`. For final review, compare three frames per rendered MP4 with its matching `work/<job>/*.props.json` words. Extract a frame at a word midpoint with `ffmpeg -ss SECONDS -i CLIP.mp4 -frames:v 1 frame.png`.
