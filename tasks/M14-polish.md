# M14 — Upload progress + resumable uploads, hook banner placement, accurate English for noisy streams
Server is RUNNING & shared (public URL via Tailscale Funnel) — code edits only, don't start/stop it.

## 1. Upload progress + resumable chunked uploads
Friends upload big files (500MB–3GB, .mov/.mp4) over a slow link; today the page just "loads" with no feedback, and a dropped connection loses everything.
- Server: `POST /api/uploads` {name, size} → upload id, creates a job immediately with status `uploading` (shows in history/dashboard with progress). `PUT /api/uploads/{id}?offset=N` raw body chunk (8MB) appended to `input/uploads/<job>/<name>.part`; `GET /api/uploads/{id}` → received bytes (for resume). When received == size → rename, then queue the job with the stored options (same as POST /api/jobs). Stale uploads (no chunk for 30 min) → status `upload_failed`. Stream to disk; never hold chunks in memory beyond one chunk.
- Frontend: when a file is chosen and "Make clips" pressed, create upload, then send chunks sequentially with `fetch` (retry each chunk up to 5× with backoff; on page reload with the same file, ask server for offset and continue). Show a clear progress view: "Uploading 45% · 535 MB / 1.2 GB · 3 min left" with speed, plus "Keep this tab open until upload finishes" (after upload completes the existing "you can close this tab" message applies).
- Dashboard (`web/public/dashboard.html`): show `uploading` jobs with % (job detail exposes `upload: {received, size}`).
- Keep the old `POST /api/jobs` multipart path working (CLI/tests).

## 2. Hook banner must not cover the action
In gaming stack layout the hook card sits in the middle of the gameplay panel and covers the character. Place it on the divider between facecam and gameplay (or top of gameplay panel, small), max width 80%, and fade it out after ~2.5s. In talk layouts keep ~18% from top. Never overlap a detected face box.

## 3. Better English transcripts for noisy game streams
When language is English AND content is gaming, use `mlx-community/whisper-large-v3-mlx` (not turbo) for the transcript, and pass `initial_prompt` with gaming vocabulary ("GTA, chat, bro, let's go, cops, chase, clip it…"). Cache under a distinct key so it re-transcribes once.

Verify: unittest, `npm run build`, render `npx tsc --noEmit`. Final ≤ 6 lines. Don't commit.
