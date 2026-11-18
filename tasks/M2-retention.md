# M2 — Retention editing (make clips addictive, Instagram-Reels level)

Test video: `input/igl-s2e9.mp4` (50 min, 480p, Hindi/Hinglish comedy show, several people). Run the full pipeline on it yourself and iterate until the output looks great. Inspect your own output by extracting frames with ffmpeg and looking at them.

## Build
1. **Language:** Whisper auto-detects. Add `--captions roman|native|english` (default `roman`): for Hindi, captions in Hinglish Roman script (transliterate via Claude in the same selection call or a second cheap `claude -p --model haiku` call on the clip words only, keeping timings). Font fallback for non-Latin.
2. **Jump cuts:** inside each clip remove silences > 0.35s and filler words (um, uh, hmm, matlab-style repeated fillers) using word timestamps. Build an edit list; cut in ffmpeg; remap word timings so captions stay in sync.
3. **Captions v2:** words pop in one by one (spring), active word gets a colored rounded box behind it, emphasis words slam (scale 1.4→1 + tiny shake), 3D-looking layered text shadow. 3 presets selectable via `--style bold|clean|neon`, default `bold`. Optional emoji pop above caption for the 2-4 strongest moments (ask Claude for `emoji_moments: [{word, emoji}]` in selection schema; render as text emoji).
4. **Camera motion:** punch-in zoom (1.0→1.12, eased) on emphasis words and at least every ~4s; quick zoom-out on cut points. Keep face in frame.
5. **Sound:** synthesize SFX locally with ffmpeg (whoosh = band-passed noise sweep, pop = short sine blip) into `render/public/sfx/`; play whoosh on hook entry and on zooms, pop on emoji. Optional `--music <file>` ducked to ~12% under speech. No downloads.
6. **Hook:** the first 1.5s must grab attention: hook card + zoom slam. Clip selection prompt: prefer moments with laughter/punchlines for comedy, controversy, strong reactions.
7. **Auto count:** `-n auto` (new default): Claude returns all candidates with scores; keep those ≥ 75, min 1, max 8. Add `--instructions "text"` passed into the prompt as a soft preference ("User preference, follow if reasonable: ...").
8. **Multi-person framing:** track the face that is currently speaking if detectable (mouth movement / largest face changes) — at minimum, avoid jitter between faces: switch target only if the new face stays dominant > 1s.
9. **Long videos:** transcripts > ~60 min: chunk into ~20 min windows with overlap, score per chunk, then final rank. (This video is 50 min, keep a single call if it fits.)

## Acceptance (verify yourself)
- Full run on `input/igl-s2e9.mp4` with defaults succeeds; clips in `output/`.
- Captions in sync after jump cuts (check 3 frames per clip against words).
- `npx tsc --noEmit` passes. Update README. Commit with git when done (message "M2: retention editing").
- Final message: ≤ 15 lines: what's done, timings, anything not working.
