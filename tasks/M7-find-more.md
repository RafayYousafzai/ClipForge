# M7 — "Find more clips" from an already-analyzed video (token-cheap)
The server is RUNNING and shared publicly — do NOT start/stop it or kill processes. Code edits only.

Goal: user can get more clips from the same video without re-reading the whole transcript.

1. **Reserve pool:** first selection asks Claude for up to 25 ranked candidates (cheap: same call). Show top 10 on the Pick screen, keep the rest in `clips.json` as reserve. "Show more" reveals the next 10 from reserve — zero AI calls.
2. **Moment map (built once, during first analysis):** split transcript into ~90s sections. In the SAME main selection call (preferred, add to schema) or one extra Sonnet call, get per-section `{start, end, scores: {funny, emotional, motivational, philosophy, controversial, educational, storytelling}, summary (≤12 words)}`. Save `moment_map.json` in the job's work dir.
3. **Find more (new vibe/instructions):** `POST /api/jobs/{id}/more` `{vibes: [..], instructions?: str}` → rank sections locally by chosen vibe scores, drop sections overlapping already-rendered or already-shown clips, take top sections up to ~10% of transcript (min 6 sections, max 20), send ONLY those (with timestamps) to Claude (sonnet by default) to pick new candidates. Then same editor pass + Pick screen. Never return a clip overlapping an existing one.
4. CLI equivalents: `--more --vibes a,b [--instructions ..]` on a job using cache.
5. UI on a finished job (and on Pick screen): "Find more clips" panel — multi-select vibe chips, optional instruction line, "Find more →" button, and a "Show more (free)" button when reserve remains, with a small note like "Uses ~10% of the AI work of a full scan". New candidates appear on the Pick screen; already-made clips stay visible.
6. Old jobs without a moment map: fall back to building it on first "Find more" (one call), then cached.
Tests (mock claude) for section ranking, overlap exclusion, reserve paging, API flow. `npm run build`. Final message ≤ 6 lines. Don't commit.
