#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-}"
if [ -z "$PYTHON_BIN" ]; then
  for candidate in python3.11 python3.12 python3.10 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" - <<'PY' >/dev/null 2>&1
import sys
raise SystemExit(0 if (3, 10) <= sys.version_info[:2] <= (3, 12) else 1)
PY
    then
      PYTHON_BIN="$candidate"
      break
    fi
  done
fi

if [ -z "$PYTHON_BIN" ] || ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Python 3.10, 3.11 or 3.12 is required. Set PYTHON_BIN to its executable." >&2
  exit 1
fi
"$PYTHON_BIN" - <<'PY'
import sys
if not ((3, 10) <= sys.version_info[:2] <= (3, 12)):
    raise SystemExit("Maya 2 Native reference runtime supports Python 3.10–3.12.")
PY

if [ ! -d .maya-venv ]; then "$PYTHON_BIN" -m venv .maya-venv; fi
source .maya-venv/bin/activate
python -m pip install --upgrade pip
pip install "maya3[server] @ git+https://github.com/MayaResearch/maya2-native" --extra-index-url https://download.pytorch.org/whl/cu128
exec python -m maya3.server --ckpt maya-research/maya2-native --host "${MAYA_HOST:-127.0.0.1}" --port "${MAYA_PORT:-8080}" --max-seats 1
