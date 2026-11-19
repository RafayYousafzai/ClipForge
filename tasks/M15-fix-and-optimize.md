# M15 — Fix remaining bugs + optimize speed/reliability
Server is RUNNING & shared — code edits only; don't start/stop it or kill processes.
Evidence frames (gaming vertical, English): `work/m15-evidence.png` (4 frames at 0.8s, 2s, 6s, 14s of `work/smoke2/02-loud-reaction-to-big-burst.mp4`; props in `work/timeline-1-*/` / smoke log `work/smoke2.log`).

## A. Gaming render bugs (from evidence)
1. Captions collide with the hook card during the first ~2.5s (caption "DO IT GO ON" sits right under/behind the hook on the divider). While the hook is visible, move captions lower into the gameplay panel (~70% height) or delay them; never overlap.
2. Duplicate word: caption shows "FIRST WENT [WENT]" — the active highlighted word is rendered twice (once plain, once boxed) or the chunk contains a duplicate. Find root cause in `render/src/Captions.tsx` / word chunking / jump-cut remap, fix, add a test for the Python side if it's a data issue.
3. Gameplay crop drifts: at 14s the GTA character is at the far RIGHT edge of the gameplay panel. Third-person character is at the horizontal centre of the SOURCE gameplay frame — the crop centre must map to source centre (check math: excluding the facecam region / cropX coordinate space / Remotion transform may be offset). Default to exact source centre; motion-follow limited to ±8% and only for sustained action. Add a geometry unit test: cropX=0.5 ⇒ panel centre == source centre.

## B. Remaining fixes
4. YouTube download progress: Download step shows 0% for a 20-minute download. Parse yt-dlp progress (`--newline --progress-template`) into progress events: "Downloading 45% · 1.1 GB / 2.6 GB · 3 min left".
5. Title cleanup bug: "NEW Andrew Tate s Emergency Interview" — apostrophes lost ("Tate-s" → "Tate's"). Also strip leading "NEW". Fix `displayTitle`.
6. Old jobs show bogus "684 reactions": hide reaction count when > 1 per 20s of video.

## C. Speed
7. Render speed: currently ~90s per 40s clip. Profile and improve: Remotion `--concurrency` tuned to CPU cores, `--hardware-acceleration if-possible` / VideoToolbox h264 encode on Apple Silicon (verify flag support in installed Remotion 4.0.545), JPEG frames, avoid re-bundling per clip (bundle once per run and reuse via `@remotion/renderer` or `--bundle-cache`). Target ≥ 2x faster. Measure before/after on the evidence clip config (you may not be able to launch Chrome in sandbox — then implement and leave a one-line benchmark command for the supervisor).
8. Generate the poster JPG at render time (from the cut clip before captions) so cards never wait on lazy ffmpeg.
9. Selection: reuse cached results aggressively; ensure the per-candidate editor pass skips candidates already polished (cache by start/end).

## D. Reliability / ops
10. Auto-start after reboot/power cut: add `./clipforge install-autostart` that writes a launchd LaunchAgent (`~/Library/LaunchAgents/com.clipforge.server.plist`) running `./clipforge share` at login with KeepAlive for the server process; `./clipforge uninstall-autostart`. Don't install it yourself — supervisor will run it.
11. Disk hygiene: `./clipforge clean` removes `render/public/jobs/*` leftovers, `work/**/*.wav`, temp dirs, and outputs of jobs removed from history; prints space freed. Server: refuse new uploads with a clear message when free disk < 5 GB.
12. Server restart safety: a restart must never leave a job stuck "running/rendering" — mark interrupted with Retry (verify existing behaviour covers uploads too).

Verify: unittest, `npm run build`, `npx tsc --noEmit`. Final ≤ 10 lines incl. what the supervisor must run. Don't commit.
