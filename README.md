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
