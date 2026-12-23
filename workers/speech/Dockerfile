FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    OMP_NUM_THREADS=4 \
    MKL_NUM_THREADS=4 \
    STUDIOVOICE_TTS_HOST=0.0.0.0

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    espeak-ng libespeak-ng1 libgomp1 ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt /app/backend/requirements.txt
COPY requirements-local-tts.txt /app/requirements-local-tts.txt
RUN pip install --upgrade pip \
    && pip install "torch>=2.4" --index-url https://download.pytorch.org/whl/cpu \
    && pip install -r /app/backend/requirements.txt -r /app/requirements-local-tts.txt
COPY backend /app/backend
COPY tools /app/tools
RUN python /app/tools/download_mithi_model.py --help >/dev/null 2>&1 || true
RUN python -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='Oomni/mithi-v1-edge', local_dir='/app/models/mithi-v1-edge', allow_patterns=['README.md','LICENSE','config.json','run.py','*.safetensors','indic_encoder/**'])"
EXPOSE 8080
CMD ["python", "/app/tools/mithi_server.py", "--model-dir", "/app/models/mithi-v1-edge", "--host", "0.0.0.0", "--port", "8080", "--threads", "4"]
