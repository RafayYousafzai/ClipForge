# N3 — Clip editor (trim, caption text, hook text) + re-render  (branch `next`)
Server RUNNING on 7861 — code edits only. No new deps.
- On a finished clip (lightbox) add "Edit": an editor view with the clip video, a timeline with draggable start/end handles (±15s around the original, snapping to word boundaries), editable hook text, an editable transcript list (word-level text edits, delete word = hide in captions; timings unchanged), toggles: captions on/off, music on/off, effects intensity.
- "Save & re-render" → `POST /api/jobs/{id}/clips/{index}/edit` {start,end,hook,words:[{i,text,hidden}],options} → stores an edit override in the job run dir and renders ONLY that clip as a new version (variant name suffix `-edit<n>`), keeps original. Progress shown on the card; expiry clock resets.
- Keep it simple and clean (same design language). Keyboard: space play/pause, ←/→ nudge 0.1s.
Tests: API validation, override applied to props (trim/hook/word edits). Build/tsc/unittest. Final ≤ 6 lines. Don't commit.
