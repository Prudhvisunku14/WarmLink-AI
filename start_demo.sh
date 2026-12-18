#!/usr/bin/env bash
# WarmLink AI - Demo Mode on http://localhost:8081 (Linux / macOS)
# Real public shelter data plus SIMULATED relief operations, stored separately in demo/.
# Optional: bash start_demo.sh 9000 uses another port. WARMLINK_NO_OPEN=1 skips opening the browser.
set -e
cd "$(dirname "$0")"
PORT="${1:-8081}"
OPEN="--open"; [ -n "$WARMLINK_NO_OPEN" ] && OPEN=""
[ -x ".venv/bin/python" ] || bash ./setup.sh

echo
echo "Starting WarmLink AI in DEMO MODE on http://localhost:$PORT"
echo "Demo logins are written to demo/credentials.txt on the first start (local to this computer)."
echo "Press Ctrl+C to stop."
echo
exec .venv/bin/python -X utf8 run.py --demo --port $PORT $OPEN
