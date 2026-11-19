# M5 — Local web app + one-command start/stop

Installed already: FastAPI, uvicorn, python-multipart, yt-dlp (pipeline venv); `web/` = Vite + React 18 TS + Tailwind v4 (`@tailwindcss/vite`, add plugin to vite.config + `@import "tailwindcss"`). No new deps.

## 1. Pipeline additions (`pipeline/clipforge/`)
- `--vibe auto|funny|emotional|motivational|philosophy|controversial|educational|storytelling` → into the selection prompt ("User wants <vibe> moments"; auto = whatever is strongest). Claude also returns `suggested: {count, vibe, why}` (what it recommends for this video) — store in clips.json meta.
- `--progress-file <path>`: write JSON lines `{stage, pct, message, clip?}` at each step (download, transcribe, select, cut, track, render i/n, done, error).
- `--out-dir <path>` override.
- Input may be a URL: download with yt-dlp (best ≤1080p mp4) into `input/`.

## 2. Backend `pipeline/clipforge/server.py` (FastAPI)
- `POST /api/jobs` (multipart: file OR url, + options: clips auto|1-10, vibe, length short|medium|long, style bold|clean|neon, captions roman|native|english, instructions text) → job id. Jobs run ONE at a time in a background worker thread (subprocess of the CLI), queued in order. Persist jobs to `work/jobs.json` so restarts keep history.
- `GET /api/jobs`, `GET /api/jobs/{id}` (status, progress lines, suggested, clips with title/hook/score/reason/url), `DELETE /api/jobs/{id}` (cancel/remove), `GET /media/...` serving output mp4s (range requests), serve built `web/dist` at `/`.
- Upload size: stream to disk, no in-memory reads.

## 3. Frontend (`web/`) — bold, simple, direct
Design: near-black background, white heavy type (big headline e.g. "Long video in. Viral clips out."), ONE accent color (electric yellow #FFE600, same as captions). Generous spacing, big rounded inputs, chunky pill buttons. Mobile-friendly. No clutter.
- **Hero input like an AI agent box:** one large field — paste a link OR drag-drop/upload a video; under it an optional single-line "Tell the AI what you want (optional)" with placeholder examples rotating ("only the funniest roasts", "emotional moments for Instagram").
- **Option chips** (pills, one row each, defaults pre-selected and labelled "AI pick"):
  - Clips: `Auto (AI decides)` · 1 · 3 · 5 · 8
  - Vibe: `Auto` · Funny 😂 · Emotional 🥹 · Motivational 🔥 · Philosophy 🧠 · Controversial 🌶️ · Educational 📚 · Story 📖
  - Length: Short 15–30s · `Medium 30–45s` · Long 45–90s
  - Caption style: show 3 small visual previews (bold / clean / neon) — CSS mock of the caption look, not images.
  - Captions language: `Auto` · Hinglish · English · Native
- Big "Make clips →" button.
- **Job view:** live progress (poll 1.5s) as a step list with checkmarks + bar; when the AI picks, show a banner "AI suggests: 6 funny clips — <why>". Clips appear as 9:16 cards in a grid as each finishes: inline player, hook, score badge, reason, Download button.
- **History** sidebar/section of past jobs.
- Empty, error and cancel states.

## 4. Start/stop
`./clipforge` bash script at repo root: `start` (build web if dist missing/outdated, launch uvicorn on 127.0.0.1:7860 in background, pid file in `work/`, open browser), `stop`, `status`, `logs`. Also `./clipforge run <video|url> [cli args]` passthrough.

## Verify
pytest (add API tests with FastAPI TestClient, mock the CLI subprocess), `npm run build` in web/, `npx tsc --noEmit` in render/. Sandbox can't run Chrome/Whisper/claude — fine. Update README. Final message ≤ 10 lines. Don't commit.
