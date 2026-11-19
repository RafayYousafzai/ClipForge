# M6 — Choose clips before rendering + engaging loading

The server is currently STOPPED (power cut). A previous attempt was interrupted; partial edits exist in media.py and transcribe.py — review, keep what is good, continue. Also: on server startup, mark jobs left in "running"/"rendering" state as "interrupted" with a Retry button in the UI (retry reuses caches).

## 1. Two-phase jobs (save processing power)
Rendering is the expensive part (~1.5 min per clip). Flow becomes: analyze → user chooses → render only chosen clips.
- CLI: `--select-only` already exists. Add `--only <i,j,k>` to render only those candidate indices from cached `clips.json` (no reselect, no re-transcribe).
- Selection should return up to 10 ranked candidates (with title, hook, score, reason, start/end, duration) plus `suggested.count/why`.
- Server: job runs phase 1 (`--select-only`), then status `awaiting_choice` with `candidates` + `suggested`. New `POST /api/jobs/{id}/render` body `{clips: [indices]}` → status `rendering`, runs phase 2 with `--only`. Keep queue single-worker; a job awaiting choice must NOT block the queue.
- Form option "Clips": keep `Auto` but it now means "let me choose after analysis" (default). If user picked a number upfront (1/3/5/8), auto-render the top N without pausing.
- UI for `awaiting_choice`: banner "AI found N moments — recommends K", candidate list as cards (hook, score badge, reason, duration, timestamp), recommended ones pre-checked; quick buttons "Top 1 / Top 3 / AI pick (K) / All"; big "Render X clips →" showing estimated time (≈ 1.5 min × X). Optional: a 5s preview of each candidate's source moment via `<video>` with `#t=start,end` on `/media/source/{job}` (serve the original input file).

## 2. Engaging loading
- Stage timeline (Download → Listen → Find moments → Pick → Edit → Render) with animated active step, checkmarks, elapsed time + ETA per stage (estimate from video duration: transcribe ≈ duration/40, select ≈ 2–3 min, render ≈ 90s/clip).
- While transcribing/selecting: rotating fun status lines ("Listening for the punchlines…", "Counting audience laughs…", "Hunting for the perfect hook…"), and show live transcript snippets streaming in if available (write a few sample lines to progress as they appear), and the detected language/laugh count once known.
- While rendering: skeleton 9:16 cards with shimmer for each pending clip; each card flips to the finished video as it completes; per-clip progress bar (parse Remotion render % from stdout into progress lines).
- Subtle animated gradient/pulse on the active stage; keep the bold black + #FFE600 design. Respect prefers-reduced-motion.

## Verify
Update/add API tests (mock subprocess) for awaiting_choice → render flow and queue not blocked. `npm run build`, unittest pass. Final message ≤ 8 lines. Don't commit.
