# M1 — Core engine

Goal: `python -m clipforge.cli input/video.mp4` produces N vertical 1080x1920 clips with animated captions in `output/<job>/`.

The Python side is drafted already (`pipeline/clipforge/*.py`). Review it, fix bugs, and build the Remotion side.

## Build
1. `render/` Remotion project:
   - `src/index.ts` (registerRoot), `src/Root.tsx`, `src/Clip.tsx`, `src/types.ts`, `remotion.config.ts`, `tsconfig.json`; add `"render"`/`"studio"` scripts to package.json.
   - Composition `Clip`: 1080x1920, 30fps. Use `calculateMetadata` so `durationInFrames = ceil(durationSec*30)` from props. Provide sensible `defaultProps`.
   - `ClipProps`: `videoSrc` (path under public/), `srcWidth`, `srcHeight`, `durationSec`, `crop: {t:number,x:number}[]`, `words: {text,start,end}[]` (seconds relative to clip start), `hook: string`, `emphasis: string[]` (lowercase).
   - **Reframe:** `OffthreadVideo` scaled so its height fills 1920; translateX follows `crop` (interpolate x between keyframes by current time), clamped so no black edges. If source is already vertical, cover-fit centered.
   - **Captions:** group words into chunks of max 3 words (break early on punctuation or a gap > 0.35s). Show the active chunk centered at ~68% height. Font: Montserrat 900 via `@remotion/google-fonts`, uppercase, ~88px, white with thick black stroke (`paintOrder: stroke`) + soft shadow. The currently spoken word is highlighted (yellow `#FFE600`) and pops in with a `spring` scale 0.8→1. Words whose lowercase/stripped text is in `emphasis` are green `#3CFF7A` and 1.15x bigger. Chunk enters with a quick spring.
   - **Hook:** first 2.6s, hook text at ~18% height in a rounded white card with black text, entering with a 3D flip (perspective 1200px, rotateX from -90deg with spring) and exiting with fade+scale.
   - **Progress bar:** 8px bar at the bottom, white 85% opacity.
2. Python: verify `cli.py`, `select_clips.py`, `reframe.py`, `media.py`, `transcribe.py` for bugs. Notably:
   - `snap_to_words` must guarantee start < end and stay inside the video duration.
   - Clips must not overlap after snapping (drop the lower-scored one if so).
   - Render call must work from `render/` cwd with absolute output paths.
3. `scripts/make_test_video.sh`: build a ~3 min synthetic test video at `input/test.mp4` with macOS `say` (a few paragraphs of interesting spoken content, each a self-contained mini-story) over a 1920x1080 `testsrc2` background, so the pipeline can be smoke-tested without a real video.
4. `README.md`: setup + usage in under 30 lines.

## Acceptance (I will verify)
- `npx tsc --noEmit` passes in `render/`.
- `npx remotion render src/index.ts Clip out.mp4` works with defaultProps (you may include a tiny placeholder or make defaultProps tolerate a missing video by rendering a solid background).
- Python modules import cleanly; `python -m clipforge.cli --help` works.
- No overlaps, no mid-word cuts, captions in sync.
