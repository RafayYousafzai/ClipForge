# M4a — Smarter clip picks & tighter edits (Codex, pipeline/ only)

Another agent is editing `render/` in parallel — do NOT touch `render/`. If you need a new prop, add it as an OPTIONAL field in the props JSON and note it in your final message.

1. **Audio reaction signals** (`clipforge/signals.py`): from the full audio compute 0.25s-step RMS loudness; detect crowd reactions (laughter/applause/cheering) = loud segments with no Whisper words or loudness ≥ 1.8x rolling median for ≥ 0.6s. Insert markers into the timed transcript sent to Claude, e.g. `[2341.5] (AUDIENCE LAUGHS 2.1s)`. Tell Claude in the prompt that laughs/applause are strong evidence of a great moment and clips should end ~0.5–1.5s into the reaction.
2. **Editor pass:** after selection, a second `claude -p` call (same model) per candidate, given ±20s of transcript context with markers: "Tighten: start on the first line that hooks (drop setup the viewer doesn't need), end right after the payoff/reaction. Return start, end, and whether this clip is genuinely great (keep: bool)." Drop `keep=false`. Re-snap to words.
3. **Cold open (optional, `--cold-open`):** if a clip's punchline is strong, prepend a 1.5–2.5s teaser of the payoff line before the story starts (Claude returns `teaser: {start,end}` or null). Implement in the cut/edit list.
4. **Sharpen low-res sources:** when source height < 1080, in the cut step scale with lanczos to 1080p height and apply `unsharp=5:5:0.8` + mild `hqdn3d`. Keep it fast (videotoolbox not required).
5. Tests for signals detection (synthetic audio) and edit-list with teaser. `--help` works.
Final message ≤ 8 lines. Don't commit.
