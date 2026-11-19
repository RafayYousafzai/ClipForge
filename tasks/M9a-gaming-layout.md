# M9a — Gaming streams: facecam detection, gaming layouts, output formats
Server is RUNNING & shared — code edits only, don't start/stop it. Must be production-reliable: never crash a job; fall back gracefully.

## 1. Output format (all content types)
`--format vertical|landscape|square` (1080x1920 / 1920x1080 / 1080x1080), default vertical. Remotion composition size from props (calculateMetadata). Landscape of a 16:9 source = full frame (gentle punch-ins only, no reframe); captions lower-third, hook top-left. Square = center/speaker crop. Captions/hook/emoji scale with output size.

## 2. Content type
`--content auto|talk|gaming`. Auto-detect gaming: sample ~20 frames across the source; gaming if a face is found mostly in a small (<12% of frame area) stable box near an edge/corner while the rest of the frame has high motion/no large faces, OR the filename/title contains game terms (gta, valorant, fortnite, minecraft, cod, warzone, stream, gameplay…). Log the decision + reason.

## 3. Facecam detection (`clipforge/facecam.py`)
Over ~40 sampled frames: detect faces (YuNet, upscale small frames), cluster positions; a facecam = a face whose center stays within a small region in ≥ 60% of samples. Estimate the webcam rectangle: expand the face box (~2.2x width, 2.6x height, 4:3-ish), then refine edges by finding strong straight edges/borders around it (Sobel/Hough on a median frame) when present; clamp to frame. Handle: no facecam (gameplay only), facecam that moves between scenes (re-detect per clip), full-screen "just chatting" segments (then use talk-mode speaker framing for that segment), and greenscreen cutouts (no border → expanded box). Cache per job.

## 4. Gaming layouts (renderer)
- `stack` (default vertical when facecam exists): facecam top ~35% (cover-cropped to that box), gameplay bottom ~65% (crop of the action region: center by default, or follow the highest-motion region smoothly, with a deadzone), thin accent divider; captions on the divider.
- `gameplay` (no facecam): full gameplay fit-to-width over a blurred/zoomed copy, OR center crop when motion is centered — pick by motion spread.
- Landscape gaming: full gameplay with the facecam as a small rounded picture-in-picture (keep the streamer's original corner).
- Per-segment layout switching (e.g. "just chatting" segment → talk framing).
- Never place captions over the facecam face.

## 5. Tests
Synthetic fixtures via ffmpeg (testsrc2 gameplay + a face image/box overlaid in a corner, + a just-chatting segment) for facecam detection, content detection, and layout props. Typecheck render. Final message ≤ 6 lines. Don't commit.
