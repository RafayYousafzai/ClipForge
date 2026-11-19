# M12 — Let users change output options when rendering / finding more
Do NOT run shell commands. Edit code only.
Problem: Format (vertical/landscape/square), caption Style (bold/clean/neon) and Captions language (roman/native/english) are fixed at job creation. Users want to render the same moments again in another aspect ratio/style, and choose them on the Pick screen and in "+ Find more".

Backend (`pipeline/clipforge/server.py`, `pipeline/clipforge/cli.py`):
- `POST /api/jobs/{id}/render` body accepts optional `format`, `style`, `captions` (same allowed values as job creation). Pass them to the CLI render phase (`--only ... --format X --style Y --captions Z`). Default = the job's original options.
- Allow re-rendering clips that were already rendered when a different format/style/captions is chosen. Output file names must include the variant so files never overwrite: e.g. `01-<slug>.mp4` for the original options, `01-<slug>.landscape.mp4` / `01-<slug>.landscape-clean.mp4` for others. Job `clips` list returns every variant as its own entry with fields `format`, `style`, `captions`.
- `POST /api/jobs/{id}/more` also accepts optional `format`, `style`, `captions` stored for the later render.
- Check how cli.py names outputs and how server lists clips; make both consistent. Caching (words.json, clips.json, facecam, hype) must be reused — never re-transcribe.

Frontend (`web/src/App.tsx`, `web/src/App.css`):
- On the Pick screen bottom bar and in the "+ Find more" panel add three compact segmented selectors: Format (9:16 · 16:9 · 1:1), Style (Bold · Clean · Neon), Captions (Auto · English · Hinglish · Native) — preselected with the job's options.
- On the Done page, each clip card gets a small "⋯" menu → "Render again as…" opening the same three selectors + "Render" button (calls render with that clip index + options).
- Card shows a tiny format tag (9:16 / 16:9 / 1:1) when variants exist; landscape/square posters use their own aspect ratio in the grid.
Keep the clean style (filled subtle chips, one yellow accent). Final message: files changed + anything unverified.
