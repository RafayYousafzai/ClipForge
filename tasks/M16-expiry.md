# M16 — Clips auto-delete 1 hour after they're ready (with clear notice)
Server is RUNNING & shared — code edits only; don't start/stop it.

Backend (`pipeline/clipforge/server.py` + ops):
- Record `finished_at` whenever a job's rendering completes (status → done after a render). A job's clips expire at `finished_at + CLIPFORGE_CLIP_TTL` (env, default 3600s). Re-rendering / "Make more clips" resets `finished_at` when the new render finishes.
- Background sweeper thread (every 60s): for done/cancelled/error jobs past expiry → delete `output/<job>/` (all variants + posters), the uploaded source in `input/uploads/<job>/`, `render/public/jobs/<job>`, and the job's transcript/work caches; set status `expired` (keep the job row for history: name, created_at, expired_at). Never touch `input/streams/` or jobs that are running/rendering/queued/uploading/awaiting_choice. Jobs awaiting choice for > 6h also expire (source deleted).
- API exposes `expires_at` (epoch) on job summary/detail.
- Old jobs without finished_at: use last progress event time.

Frontend:
- Done page, directly under the title row: a clear yellow-accent notice: "⏳ These clips are deleted automatically in 42 min — download the ones you want." with a live countdown (updates every 30s; "less than a minute" at the end) and a "Download all (.zip)" button (add `GET /api/jobs/{id}/download.zip` streaming a zip of all clip files).
- Also show the notice on each clip download button tooltip and on the Pick screen as a short line: "Clips are kept for 1 hour after they're ready."
- History/dashboard: expired jobs shown greyed with "Expired"; opening one shows "These clips expired and were deleted. Upload the video again to make new clips."
- Push notification text when done: "Your clips are ready 🎬 — download within 1 hour."

Tests: sweeper deletes the right paths only (temp dirs), never deletes input/streams or active jobs; zip endpoint. `npm run build`, unittest. Final ≤ 5 lines. Don't commit.
