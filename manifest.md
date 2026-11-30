# Evidence: robotics replay page in a browser

Head under test: `f1decee3fe0750989b541b241d70a763078e521b` (branch `feat/1166-robotics-agui-replay`). The files of `examples/ag-ui/robotics-replay/` were taken from that commit with `git archive`, served with `python3 -m http.server <port> --bind 127.0.0.1`, and opened in Playwright 1.61.1 Chromium at 1280x1020. Nothing else ran.

The page replays a recorded MOCK run (mock_cli seats, scripted decisions) as a 28-row table, not an animated floor. The "factory" rows and the `send_message` row come from the side log.

| File | Bytes | SHA-256 | Shows |
|---|---|---|---|
| `pr1482/pr1482-still-1-start.png` | 40994 | `58eab869c1425a546877c33f3da990a905b1f5446f1a0c1eb9b54b6bb2fcd93f` | Page loaded, 0 of 28 rows: MOCK banner, trace header (CAO 2.5.5), legend |
| `pr1482/pr1482-still-2-approval.png` | 61950 | `2a3ee886c479a4e5b2478786affeb9312138dffe18bda28ffb655d28b26c6078` | 4 of 28 rows: approval card raised, operator resumes the run |
| `pr1482/pr1482-still-3-factory-floor.png` | 154082 | `9c5b554d7a25f000525710f2a9fcba9a76d9a9828cb8d6ffde914e8ce5b20752` | 20 of 28 rows: assigns, form_team, start_line / start_shipping, the supervisor's send_message, set_pace |
| `pr1482/pr1482-still-4-end.png` | 196389 | `054c784dad3f7e24c16685a566cfb3abbb4ca41ba025ac1dd46087275d306897` | 28 of 28 rows: every call closed by completion, every seat and the session ended |
| `pr1482/pr1482-replay-play.gif` | 1853211 | `9959ff6f8d1ac192e0d0c4f86f298337481c44055f64b5cc302032ac64c560c8` | One take of Play, 28 rows at 450 ms each (12.7 s of rows, 15.6 s with lead-in and tail), 960x765, 10 fps |
| `pr1482/pr1482-replay-play.webm` | 408262 | `e473ebe876defd38571f6d288346a242dbdd80412bac678aa27fcfaf3f31f2e8` | The same take, 1280x1020, VP9 |

Over load, Show all and Play to the end, in headless and in headed Chromium: no console message, no page error, no response with status 400 or more, and no `/favicon.ico` request. The same page with its `<link rel="icon" href="data:,">` removed, in headed Chromium, logged one console error (`Failed to load resource: the server responded with a status of 404 (File not found)`) for `GET /favicon.ico`.
