# Evidence: robotics replay page in a browser

Head under test: `023de96d1903c10fa4be726d597f2ca4371fe72f` (branch `feat/1166-robotics-agui-replay`). The files of `examples/ag-ui/robotics-replay/` were taken from that commit with `git archive`, served with `python3 -m http.server <port> --bind 127.0.0.1`, and opened in Playwright 1.65.0 with Chromium headless shell 159.0.8154.6 at 1280x1020. Nothing else ran. `run-capture.sh` and `capture-pr1482-media.mjs` in this folder are the exact scripts; each still is taken only after the script checks the row count.

The page replays a recorded MOCK run (mock_cli seats, scripted decisions) as a 28-row table, not an animated floor. The "factory" rows and the `send_message` row come from the side log.

| File | Bytes | SHA-256 | Shows |
|---|---|---|---|
| `pr1482/pr1482-still-1-start.png` | 40994 | `58eab869c1425a546877c33f3da990a905b1f5446f1a0c1eb9b54b6bb2fcd93f` | Page loaded, 0 of 28 rows: MOCK banner, trace header (CAO 2.5.5), legend |
| `pr1482/pr1482-still-2-approval.png` | 61950 | `2a3ee886c479a4e5b2478786affeb9312138dffe18bda28ffb655d28b26c6078` | 4 of 28 rows: approval card raised, operator resumes the run |
| `pr1482/pr1482-still-3-factory-floor.png` | 154077 | `5b9e8977bd19b73a560d0621f0169704e92d42a4ce651ad1c619b54ba53be238` | 20 of 28 rows: assigns, form_team, start_line / start_shipping, the supervisor's send_message, set_pace |
| `pr1482/pr1482-still-4-end.png` | 196389 | `054c784dad3f7e24c16685a566cfb3abbb4ca41ba025ac1dd46087275d306897` | 28 of 28 rows: every call closed by completion, every seat and the session ended |
| `pr1482/pr1482-replay-play.gif` | 1787717 | `68e32ba5ba30756b1fe7bba6058c46a1ab08f71859f605ccc70414f9e30f0db5` | One take of Play, 28 rows at 450 ms each (12.6 s of rows, 16.0 s with lead-in and tail), 960 wide, 10 fps |
| `pr1482/pr1482-replay-play.webm` | 1489155 | `8a23ac8561f583a4546f0fc7bbcc862c84ceb4e6b3c9dbecbd5235ef13d16a8e` | The same take, 1280x1020 |

Over load, Step, Reset, Show all and Play to the end: no console message, no page error, no response with status 400 or more, and no `/favicon.ico` request.

Compared with the capture at `f1decee3` (branch `evidence/pr1482-f1decee3`): stills 1, 2 and 4 are byte-identical. Still 3 differs in 3 pixels of one row (y=15, x 148-210, the button bar), a rendering difference, not content. The GIF and webm are a new take.
