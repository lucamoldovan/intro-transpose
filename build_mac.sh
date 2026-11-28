#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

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
