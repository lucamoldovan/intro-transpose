#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is required. Install Python 3.10–3.12 first."
  exit 1
fi
if ! command -v npm >/dev/null 2>&1; then
  echo "Node.js and npm are required to build the React interface."
  exit 1
fi

if [ ! -d .venv ]; then python3 -m venv .venv; fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r webapp/requirements.txt
npm --prefix webapp install
npm --prefix webapp run build

echo "\nCasa Pâinii Music Prep is starting at http://127.0.0.1:8000"
echo "Keep this Terminal window open while using the app. Press Ctrl+C to stop."
exec .venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000
