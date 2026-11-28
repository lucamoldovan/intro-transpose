#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"
"$PYTHON_BIN" - <<'PY'
import sys
if not ((3, 10) <= sys.version_info[:2] < (3, 13)):
    raise SystemExit(
        "Casa Painii Music Prep requires Python 3.10, 3.11 or 3.12. "
        f"Detected {sys.version.split()[0]}."
    )
print("Building with Python", sys.version.split()[0])
PY

"$PYTHON_BIN" -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

python -m py_compile app.py audio_engine.py
python -m unittest discover -s tests -v

pyinstaller --noconfirm --clean --windowed \
  --name "Casa Painii Music Prep" \
  --collect-all librosa \
  --collect-all numba \
  --collect-all llvmlite \
  --collect-all scipy \
  --collect-all soundfile \
  --collect-all imageio_ffmpeg \
  app.py

echo
echo "Built: $(pwd)/dist/Casa Painii Music Prep.app"
echo "Move the app into Applications."
