# M8 — Close the tab, get notified when clips are ready
Server is RUNNING and shared — don't start/stop it. Code edits only. `pywebpush` is installed.

1. **Per-browser job list:** server keeps jobs global, but the UI remembers this browser's job ids in localStorage and shows only those in History (friends share one login). Each job has its own URL `/job/<id>` (client-side route; server serves index.html for `/job/*`).
2. **After upload/submit:** clear banner "You can close this tab — we'll notify you when it's ready" + "Copy job link" button.
3. **Web Push:** service worker `web/public/sw.js`; generate VAPID keys once into `work/vapid.json`; `GET /api/push/key`, `POST /api/push/subscribe {job_id, subscription}`. Send a push when a job reaches `awaiting_choice` ("Your moments are ready to pick") and `done` ("Your clips are ready 🎬"), and on error. Notification click opens `/job/<id>`. Ask permission with a friendly button ("Notify me when done"), not on page load. Note in UI for iPhone: "Add to Home Screen to get notifications" (add a minimal `manifest.webmanifest` + icons from an inline SVG so it's installable).
4. **While tab is open:** update the document title with progress (e.g. "(42%) Analyzing…", "✅ Clips ready") and play a soft ding at completion.
5. Remove expired/invalid subscriptions on 404/410.
Tests (mock pywebpush) for subscribe + send-on-status-change. `npm run build`. Final message ≤ 6 lines. Don't commit.
