# M3 — Active speaker framing + more engaging edits (user feedback)

User: "if a person is talking but the crop shows something else, the person is not in the frame at all." Subtitles, gaps, audio are now good — don't regress them.

`mediapipe` is installed; FaceLandmarker model at `pipeline/models/face_landmarker.task` (Tasks API, VIDEO running mode, num_faces=6).

## 1. Active speaker detection (`reframe.py`)
- Sample at ~10 fps. Detect faces + landmarks. Track faces across frames (IoU / center distance) to get stable face IDs.
- Per face: mouth openness = inner-lip distance / face height. Speaking score = rolling std of openness over ~0.6s windows.
- Correlate with audio energy (RMS of the clip audio at the same 10 fps): speaker = face whose mouth activity is high while audio is loud. Smooth decisions; a switch needs the new speaker to win for ≥ 0.7s. Use Whisper word timings to know when someone is speaking at all.
- Output per segment a layout: `single` (crop on speaker), `wide` (whole 16:9 frame letterboxed over a blurred, zoomed copy of the video as background — use when speaker is uncertain, faces are off-screen, or the speaker isn't detectable), `split` (two faces stacked top/bottom, for fast back-and-forth between 2 people within ~3s).
- Never show a crop that contains no face while someone is talking.
- Crop movement: hard cut (no slow pan) when switching speaker; gentle ease only for small drift of the same person.
- Debug: `--debug-frames` writes a PNG per segment with face boxes, IDs and chosen speaker to `work/<job>/debug/`.

## 2. Renderer layouts (`Clip.tsx`)
Support a `segments: {start,end,layout,cropX?,topX?,bottomX?}[]` prop for single / wide / split. Wide: blurred background + centered 16:9 video. Split: two 9:16-half crops, thin divider. Captions stay readable on all layouts (in split, place captions on the divider).

## 3. More engaging
- **Reaction cutaways:** at punchlines/laughter (audio energy spike + Claude marks `reaction_moments` in selection), cut to the listener's face for 0.6–1.2s, then back.
- **Zoom variety:** mix slow push-in (1.0→1.08 over 3s), quick punch (1.0→1.15 in 4 frames) on emphasis, and occasional snap-back; never the same zoom twice in a row.
- **Hook:** first frame must already show a face + hook text (no fade from black). Hook card text 30% bigger.
- **Captions** 15% bigger. Keep current style otherwise.
- **Language auto-detect fix:** average language probabilities across samples; if mean P(hi) ≥ 0.15 choose `hi` (Hinglish is mostly mis-detected as `en`).

## Verify
Unit tests for tracking/switch logic with synthetic face data. `npx tsc --noEmit`. Sandbox can't run Chrome/Whisper/claude — list what the supervisor should run. Final message ≤ 10 lines. Don't commit.
