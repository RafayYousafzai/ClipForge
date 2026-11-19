# ClipForge

Turn a spoken video into captioned 1080×1920 clips on an Apple Silicon Mac.

## Setup

Use Python 3.12, uv, Node.js/npm, FFmpeg (including ffprobe), Chrome, and an authenticated Claude Code CLI.
From the repository root, run these commands to install the locked dependencies:

```sh
(cd pipeline && uv sync --frozen)
(cd render && npm ci)
```

Whisper uses the local Hugging Face cache for `mlx-community/whisper-large-v3-turbo`. Provision it before offline transcription.
For face tracking, place OpenCV Zoo’s `face_detection_yunet_2023mar.onnx` in `pipeline/models/`. Without it, clips use a centered crop.
Clip selection requires Claude access on the first run. Subsequent runs reuse transcripts and selections in `work/<job>/`.

## Usage

```sh
scripts/make_test_video.sh
pipeline/.venv/bin/python -m clipforge.cli input/test.mp4 -n 3
(cd render && npm run render -- out.mp4)
```

Find finished videos in `output/<job>/`. Use `--select-only` to inspect picks, or `--reselect` to request new ones.
Run `cd render && npm run studio` to preview the default composition.

## Retention editing

```sh
pipeline/.venv/bin/python -m clipforge.cli input/igl-s2e9.mp4
pipeline/.venv/bin/python -m clipforge.cli input/igl-s2e9.mp4 -n 3 --style neon \
  --captions english --music ~/Music/bed.mp3 --instructions "Prefer audience reactions"
```

Whisper detects the spoken language. The default `--captions roman` displays Hindi as Roman-script Hinglish. Choose `native` for the transcript as spoken or `english` for translated captions. Claude Haiku processes only the selected words that need localization. Timings, emphasis and emoji cues stay attached to the source word slots. Localized labels are cached by text and mode.

The default `-n auto` keeps up to eight non-overlapping moments scoring 75 or above, or the best available candidate if all score lower. Use `-n N` to request up to N clips. Selection considers comedy payoffs, laughter and strong reactions. For transcripts longer than an hour, it scores overlapping 20-minute windows and ranks the combined candidates. Changing count, length, selection model or instructions refreshes the picks and reuses the transcript.

FFmpeg removes long pauses, vocal fillers and repeated “matlab” before face tracking. The edited audio, words and cut points share a 30 fps timeline. The camera follows the dominant face after it holds for over a second. Each clip opens with a 1.5-second hook card and uses word-by-word captions, emphasis zooms and locally synthesized sounds. Caption styles are `bold` (default), `clean` and `neon`. Optional music loops and ducks to 12% during speech.

Run `(cd render && npx tsc --noEmit)` and `pipeline/.venv/bin/python -m unittest discover -s pipeline/tests` for offline checks. For final review, compare three frames per rendered MP4 with its matching `work/<job>/*.props.json` words. Extract a frame at a word midpoint with `ffmpeg -ss SECONDS -i CLIP.mp4 -frames:v 1 frame.png`.
