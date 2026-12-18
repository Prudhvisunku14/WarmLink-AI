#!/usr/bin/env bash
# WarmLink AI - Live Mode on http://localhost:8080 (Linux / macOS)
# Starts with an empty operations board and no accounts. Never contains demonstration data.
# Optional: bash start_live.sh 9000 uses another port. WARMLINK_NO_OPEN=1 skips opening the browser.
set -e
cd "$(dirname "$0")"
PORT="${1:-8080}"
OPEN="--open"; [ -n "$WARMLINK_NO_OPEN" ] && OPEN=""
[ -x ".venv/bin/python" ] || bash ./setup.sh

if [ ! -f auth.sqlite ]; then
  echo
  echo "No accounts exist yet. Create the first Duty Officer now (the password is typed, not echoed):"
  echo
  .venv/bin/python -X utf8 manage.py create-officer
fi

echo
echo "Starting WarmLink AI in LIVE MODE on http://localhost:$PORT"
echo "Press Ctrl+C to stop."
echo
exec .venv/bin/python -X utf8 run.py --port $PORT $OPEN
