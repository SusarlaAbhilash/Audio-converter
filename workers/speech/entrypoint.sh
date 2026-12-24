#!/usr/bin/env bash
set -euo pipefail

THREADS="\${STUDIOVOICE_TTS_THREADS:-4}"
python /app/tools/mithi_server.py \
  --model-dir /app/models/mithi-v1-edge \
  --host 0.0.0.0 \
  --port 8080 \
  --threads "$THREADS" &
TTS_PID=$!

cleanup() {
  kill "$TTS_PID" 2>/dev/null || true
  wait "$TTS_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

python - <<'PY'
import os
import time
import httpx

headers = {}
token = os.environ.get("STUDIOVOICE_TTS_TOKEN", "")
if token:
    headers["Authorization"] = f"Bearer {token}"
for attempt in range(900):
    try:
        response = httpx.get("http://127.0.0.1:8080/health", headers=headers, timeout=3)
        response.raise_for_status()
        if response.json().get("ready"):
            print("Mithi is ready. Starting the durable Audio Studio queue consumer.")
            break
    except Exception:
        pass
    time.sleep(1)
else:
    raise SystemExit("Mithi speech service did not become ready within 15 minutes.")
PY

python -m workers.speech.audio_job_worker
