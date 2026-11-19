# M9b — Gaming highlight detection + UI options
Server is RUNNING & shared — code edits only. Builds on M9a. Production reliability: every signal optional, failures degrade gracefully.

## 1. Hype signals (`clipforge/hype.py`) for gaming (also useful for talk)
Per 0.5s step over the full video, compute and normalize:
- **Streamer excitement:** voice loudness spikes vs rolling median, pitch/energy jumps, shouting; transcript exclamations / hype words (no way, bro, let's go, what, yo, oh my god, run, chase, cops, dead, crash, clutch, + Hindi/Urdu: bhai, kya, arey, bhaag, etc.), repeated words, laughter.
- **Game audio spikes:** broadband loud bursts (explosions, crashes, gunfire) — energy in non-speech bands when no Whisper word is active.
- **Visual action:** frame-difference motion energy on the gameplay region (exclude facecam box), sampled at ~4 fps on downscaled frames; detect sudden scene changes/flashes.
- Combine into a hype curve; detect peaks with context windows (build-up 8–20s before peak, 2–5s after).
- Optional **chat replay**: `--chat <file>` accepting Twitch/YouTube chat JSON (yt-dlp `--write-subs --sub-langs live_chat` format and Twitch JSON exports): messages/sec spikes + emote/LOL/LMAO/KEKW/W density → strong signal. If the input is a URL, try fetching live_chat via yt-dlp; ignore on failure.
Cache per job.

## 2. Selection for gaming
Insert hype peaks into the timed transcript sent to Claude as markers like `[1234.5] (HYPE 0.92: loud reaction + explosion + motion)` and `(CHAT SPIKE 45 msg/s)`, capped to the strongest 60. Gaming prompt: great gaming clips = action payoffs, chaos, fails, clutch moments, funny reactions, rage, unexpected events, roleplay drama (GTA RP); a clip can be mostly non-verbal if hype is high; start a few seconds before the action builds; end right after the reaction. Moment map (M7) gets gaming vibes too: `action, funny, fail, clutch, rage, wholesome, drama`.
Long streams (2–8h): chunk transcript windows (~25 min, overlap) + always include top hype peaks per chunk; then final rank. Keep total Claude input bounded.

## 3. Gaming edit polish
Captions smaller in gaming stack layout; hype moments get a quick zoom + shake on the gameplay panel and a bass hit; optional slow-mo (0.5x, 1–2s) replay of the peak right after it when hype ≥ 0.9 (`--replays`, default on for gaming); no jump-cuts during high motion (only cut dead air when both voice and game are quiet).

## 4. UI
On the main form add: **Content** (Auto · Talk/Podcast · Gaming 🎮) and **Format** (Vertical 9:16 · Landscape 16:9 · Square 1:1) chips; gaming vibes appear when Gaming selected; optional "Chat replay file" upload (collapsed under "Advanced"). Pick screen shows a mini hype sparkline per candidate.

## 5. Verify
Unit tests for hype peaks (synthetic audio/video), chat parsing (both formats), chunking bounds. `npm run build`, render tsc, unittest. Final message ≤ 6 lines. Don't commit.
