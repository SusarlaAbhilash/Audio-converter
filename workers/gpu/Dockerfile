FROM pytorch/pytorch:2.15.0-cuda13.2-cudnn9-runtime

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/models/huggingface \
    PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libgl1 libglib2.0-0 ca-certificates git \
    && rm -rf /var/lib/apt/lists/*
COPY workers/gpu/requirements.txt /app/requirements.txt
COPY backend/requirements.txt /app/backend-requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt -r /app/backend-requirements.txt
COPY backend /app/backend
COPY workers /app/workers
RUN mkdir -p /models/huggingface

CMD ["python", "-m", "workers.gpu.character_worker"]
