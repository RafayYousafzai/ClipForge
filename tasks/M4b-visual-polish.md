# M4b — Visual & sound polish (agy, render/ only)

Read AGENTS.md first. Another agent edits `pipeline/` in parallel — do NOT touch `pipeline/`. Do not change existing required fields of `ClipProps` in `render/src/types.ts`; you may add OPTIONAL fields only. No new npm dependencies; no downloads.

Goal: Instagram-Reels-level, "can't stop watching" feel. Current renderer: `render/src/Clip.tsx`. Example props to test with: newest `work/india*/01-*.props.json` (copy needed clip video into render/public if missing — see how videoSrc is resolved).

1. **Color grade:** subtle punchy look — contrast 1.08, saturation 1.15, slight warm tint, soft vignette overlay. Light film grain (animated SVG noise, low opacity).
2. **Transitions:** when layout/speaker changes, a 4-frame quick zoom-blur or white flash (alternate; never same twice in a row). Whoosh SFX on each (existing `public/sfx/whoosh.wav`).
3. **Captions polish (keep current colors/size):** subtle bounce-in per word with overshoot, active word slight rotation (-2°..2°), soft glow behind active box, emphasis words get a short scale "slam" + pop SFX. Max 2 lines, never cover the speaker's face (use face y if available, else keep at ~68%).
4. **Emoji:** for `emoji_moments`, animated emoji (pop in with spring, wiggle, float up and fade) near caption.
5. **Sound design:** generate extra SFX via a small node script `render/scripts/make-sfx.mjs` writing WAVs (riser, bass-hit, click) using math synthesis; bass-hit on hook entry, riser for 1s before the payoff/last 3s, soft click on caption chunk change (very quiet). Keep total SFX tasteful, ≤ 1 per 2s.
6. **Ending loop:** last 0.4s crossfade toward frame 0 visuals so the loop feels seamless; progress bar gradient.
7. Verify: `npx tsc --noEmit`; render 3 stills with `npx remotion still` at different frames from a real props file and look at them. Fix anything ugly.
Final message ≤ 8 lines listing files changed. Don't commit.
