# M10 — Job page redesign: use the whole screen, less scrolling, smoother loading
Server is RUNNING & shared — code edits only. No new deps (CSS animations only; framer-motion NOT allowed).
User: header (big "Analyzing." title + filename) looks perfect — keep its size/style. Everything else stacks in one long left column → too much vertical scrolling, right/bottom space wasted. Wants modern, simple, not confusing, smoother & more engaging loading.

## Layout (desktop ≥ 1024px), fits in one viewport at 1440x900 and 1280x800 without page scroll during Analyze/Render
- Header row: big title + filename (left), compact actions (Cancel / Copy link) right-aligned on same row.
- Below: 2-column grid `minmax(0,1fr) 340px`, gap 24px.
  - **Main stage (left, large):** shows ONE thing depending on stage — Analyzing: animated status line + live transcript feed (max ~6 lines, newest fades in, older fade out; inner scroll if needed); Pick: candidate cards in a responsive grid (3–4 per row) with sticky bottom bar ("Render X clips → ~N min"); Rendering/Done: 9:16 clip tiles grid (4–5 per row).
  - **Side rail (right, sticky):** vertical step list (Download/Listen/Find/Pick/Edit/Render) with check/active/pending, overall % bar, elapsed + ETA, detected language/audience/content-type chips, Notify-me button, Find-more panel (collapsed accordion when done).
- Tablet/phone: single column; side rail becomes a compact horizontal step strip at top.
- Main stage & lists scroll internally rather than the page.

## Motion (simple, smooth, purposeful)
- Active step: soft pulsing dot; completed step: SVG checkmark stroke-draw (300ms).
- Progress bar: eased width transition + subtle moving shimmer.
- Stage changes: 200ms fade/slide crossfade of the main stage content.
- Transcript lines: fade-up in like subtitles.
- Render tiles: shimmer skeleton → flip/fade into the video when done; per-tile thin progress ring or bar.
- Pick cards: stagger-in 40ms each on first show.
- Respect `prefers-reduced-motion` (disable all non-essential animation).
- Keep the black + #FFE600 style, same fonts. No extra decorative clutter.

## Verify
`npm run build` + lint. Final message ≤ 5 lines. Don't commit.
