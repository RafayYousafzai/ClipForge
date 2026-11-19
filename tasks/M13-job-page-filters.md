# M13 — Job page: same filters as Home, one clear action (user: "very confusing")
Server may be RUNNING & shared — code edits only, don't start/stop it.

User feedback: on the job page it's unclear what to select and what happens. They want the SAME filter panel as the Home page on the job page, to create new videos from this video by changing filters. Keep it clean and obvious.

## Design
Done page (and after Pick), below the clips grid header:
- A card titled **"Make more clips from this video"** with subtitle "Uses the same transcript — no re-upload, much faster."
- Inside: EXACTLY the Home form's option groups (reuse the same component, same chip style): Clips (Auto/1/3/5/8), Content, Format, Vibe (incl. gaming vibes when gaming), Length, Caption style (with the visual previews), Captions language, and the optional "Tell the AI what you want" input. Pre-filled with this job's original options.
- One big button **"Make clips →"**. Behavior:
  - If only output options changed (format/style/captions) → re-render THIS JOB'S CLIPS ONLY (the moments already made in this job, one entry per moment — never the 25 reserve/unrendered candidates) with the new options. Show a small confirm list of those clips, all pre-checked, then render. (existing `/render` accepts format/style/captions.)
  - If vibe / instructions / length / content changed → call `/more` with those (and store format/style/captions for its render) → normal Pick screen → render.
  - Clips = a number → skip Pick, auto-render top N.
- Remove the separate "↻ Make another version" button, the "+ Find more" popover, and the separate output selectors above the Pick grid — this one card replaces all of them. Keep "Show more (free)" as a small link on the Pick screen only.
- Pick screen: keep it simple — banner, quick-select buttons, grid, sticky "Render N clips → ~X min" bar showing the chosen output (e.g. "16:9 · Clean · English") as plain text with an "Edit" link that scrolls to the card.
- Clip cards: group by version with small section headers when more than one version exists ("Vertical 9:16 · Bold", "Landscape 16:9 · Clean · English"), instead of suffixes in titles.
- Backend: `/more` must accept and persist format/style/captions/length/content for the subsequent render; `/render` already accepts format/style/captions. Captions "auto" maps to "roman" server-side (already done in choose()).
Verify `npm run build`, lint, unittest. Final ≤ 5 lines. Don't commit.

## User clarification (must follow)
- "I need language + ratio filters on the job page, update them, then create more videos." The card above is exactly that. Remove every other per-clip / "Render again as" / "Make another version" control — there must be ONE obvious way.
- After cancelling something, the card must still be visible and usable (job returns to Done).
- Never show more videos than this job has unless the user asked for new moments (vibe/instructions changed).
- The progress rail must be hidden whenever status is done/cancelled/error and clips exist.
