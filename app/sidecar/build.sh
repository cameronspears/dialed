#!/bin/sh
# Bundle the Python tuner core as one executable the app ships next to itself.
# Needs PyInstaller in the venv:  .venv/bin/python -m pip install pyinstaller
set -e
APP="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$(cd "$APP/.." && pwd)"
PY="${DIALED_PYTHON:-$ROOT/.venv/bin/python}"
SEP=":"; case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) SEP=";"; PY="${DIALED_PYTHON:-$ROOT/.venv/Scripts/python.exe}";; esac
TRIPLE="$(rustc -vV | sed -n 's/^host: //p')"
OUT="$APP/src-tauri/binaries"
"$PY" -m PyInstaller --version >/dev/null 2>&1 || { echo "PyInstaller missing: $PY -m pip install pyinstaller"; exit 1; }
cd "$ROOT"
"$PY" -m PyInstaller --noconfirm --onefile --name dialed-core \
  --distpath "$OUT" --workpath "$APP/sidecar/.build" --specpath "$APP/sidecar/.build" \
  --paths "$ROOT" --collect-submodules dialed \
  --collect-all libusb_package --collect-all _sounddevice_data \
  --add-data "$ROOT/templates${SEP}templates" \
  --add-data "$ROOT/tests/sim_world.py${SEP}tests" --add-data "$ROOT/tests/speaker_model.py${SEP}tests" \
  "$APP/sidecar/core.py"
EXT=""; [ -f "$OUT/dialed-core.exe" ] && EXT=".exe"
mv "$OUT/dialed-core$EXT" "$OUT/dialed-core-$TRIPLE$EXT"
echo "Built $OUT/dialed-core-$TRIPLE$EXT"
