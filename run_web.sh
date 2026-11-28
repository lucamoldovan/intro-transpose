#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3.10–3.12 is required."
  exit 1
fi
if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  echo "Node.js 18+ and npm are required to build the React interface."
  exit 1
fi

python3 - <<'PY'
import sys
if not ((3, 10) <= sys.version_info[:2] < (3, 13)):
    raise SystemExit("Python 3.10, 3.11 or 3.12 is required; found " + sys.version.split()[0])
PY
node -e 'if (Number(process.versions.node.split(".")[0]) < 18) process.exit(1)' || {
  echo "Node.js 18 or newer is required."
  exit 1
}

if [ ! -d .venv ]; then python3 -m venv .venv; fi
.venv/bin/python -m pip install -r webapp/requirements.txt
npm --prefix webapp install
npm --prefix webapp run build

echo
echo "Casa Pâinii Music Prep is starting at http://127.0.0.1:8000"
echo "Keep this Terminal window open while using the app. Press Ctrl+C to stop."
exec .venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000
