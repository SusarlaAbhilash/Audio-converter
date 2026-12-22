#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PYTHON_BIN="${PYTHON_BIN:-python3.11}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then echo "Python 3.11/3.12 is required." >&2; exit 1; fi
"$PYTHON_BIN" - <<'PY'
import sys
if not ((3,10) <= sys.version_info[:2] <= (3,12)):
    raise SystemExit("Maya 2 Native reference runtime supports Python 3.10–3.12.")
PY
if [ ! -d .maya-venv ]; then "$PYTHON_BIN" -m venv .maya-venv; fi
source .maya-venv/bin/activate
python -m pip install --upgrade pip
pip install "maya3[server] @ git+https://github.com/MayaResearch/maya2-native" --extra-index-url https://download.pytorch.org/whl/cu128
exec python -m maya3.server --ckpt maya-research/maya2-native --host "${MAYA_HOST:-127.0.0.1}" --port "${MAYA_PORT:-8080}" --max-seats 1
