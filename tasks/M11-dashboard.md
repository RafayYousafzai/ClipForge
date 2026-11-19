# M11 — Small jobs dashboard (single static file)
Create ONE file: `web/public/dashboard.html` (self-contained HTML + CSS + vanilla JS, no libraries, no build step). Do NOT edit any other file. Do NOT run any shell commands.

It is served at `/dashboard.html` by the existing server (same origin, already logged in via HTTP Basic auth, so plain `fetch(location.origin + '/api/...')` works).

API (read-only):
- `GET /api/jobs` → array of `{id, name, options, status, error, created_at}`; statuses include: queued, running, awaiting_choice, rendering, done, error, interrupted, cancelled.
- `GET /api/jobs/{id}` → same + `progress` (array of `{stage, pct, message, clip?}`; last item = current), `suggested`, `candidates`, `clips` (array; each has `url`, `hook`, `score`).

Page (auto-refresh every 3s, no flicker):
- Title "Jobs" + small "live" dot. Top row of 4 stat tiles: Running now · Waiting for pick · Done · Failed (error+interrupted). Count of clips made total.
- "Active" section: for each running/rendering/queued/awaiting_choice job (fetch detail): cleaned name (strip site prefixes, ids, extensions; YouTube URL → "YouTube · <id>"), current stage + message, progress bar with pct, elapsed time since created_at (human: "19m", "1h 4m"), link "Open →" to `/job/<id>`.
- "Recent" section: compact table of the last 20 jobs: name, status pill, clips count (from detail only for done jobs, cache it), created (relative "2h ago"), Open link.
- Style: match the app — background #111, text #f2f2f2, muted #8a8a8a, single accent #FFE600, system font / Inter, rounded 14px cards, no borders except subtle #222. Clean, calm, responsive (phone friendly). Empty states.
