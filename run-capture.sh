#!/usr/bin/env bash
# Usage: run-capture.sh <full head sha>. Captures the #1482 replay media at that commit.
set -euo pipefail
SHA="$1"
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="${REPO:?set REPO to a cli-agent-orchestrator checkout}"
PW="${PW:?set PW to a node_modules/playwright directory}"
export PW_CHROMIUM="$(ls -d $HOME/Library/Caches/ms-playwright/chromium_headless_shell-1255/*/chrome-headless-shell | head -1)"
export PATH="$HOME/.local/share/mise/installs/node/26.2.0/bin:$PATH"
OUT="$HERE/out-${SHA:0:8}"
SRV="$(mktemp -d)"
rm -rf "$OUT"; mkdir -p "$OUT"
git -C "$REPO" archive "$SHA" examples/ag-ui/robotics-replay | tar -x -C "$SRV"
PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')
python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$SRV/examples/ag-ui/robotics-replay" >/dev/null 2>&1 &
SPID=$!
trap 'kill "$SPID" 2>/dev/null; rm -rf "$SRV"' EXIT
for _ in $(seq 1 50); do curl -sf "http://127.0.0.1:$PORT/replay.html" >/dev/null && break; sleep 0.1; done
node "$HERE/capture-pr1482-media.mjs" "http://127.0.0.1:$PORT" "$OUT" "$PW"
ffmpeg -loglevel error -y -i "$OUT/pr1482-replay-play.webm" -vf "fps=10,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128[p];[b][p]paletteuse=dither=bayer:bayer_scale=4" "$OUT/pr1482-replay-play.gif"
rm -rf "$OUT/video-tmp"
cd "$OUT"
for f in pr1482-*; do printf '%s %s %s\n' "$f" "$(stat -f %z "$f")" "$(shasum -a 256 "$f" | cut -c1-64)"; done
ffprobe -v error -show_entries format=duration -of csv=p=0 pr1482-replay-play.webm
