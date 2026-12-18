#!/usr/bin/env bash
# WarmLink AI - one-time local setup for Linux and macOS.
# Checks Python, creates .venv if missing and installs requirements.txt. Safe to re-run.
set -e
cd "$(dirname "$0")"

PY=""
for c in python3.12 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.10 or newer was not found. Install Python 3.12 (https://www.python.org/downloads/) and run this again." >&2
  exit 1
fi
echo "Using: $($PY --version)"

if [ ! -x ".venv/bin/python" ]; then
  echo "Creating the virtual environment (.venv)..."
  "$PY" -m venv .venv || { echo "Could not create the virtual environment (on Debian/Ubuntu: sudo apt install python3-venv)." >&2; exit 1; }
fi

echo "Installing requirements..."
.venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt
echo "Setup complete."
