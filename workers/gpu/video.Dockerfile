FROM pytorch/pytorch:2.15.0-cuda13.2-cudnn9-runtime

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/work/models/huggingface \
    WAN_REPO_DIR=/opt/Wan2.2 \
    WAN_MODEL_DIR=/work/models/Wan2.2-TI2V-5B \
    PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libgl1 libglib2.0-0 ca-certificates git \
    && rm -rf /var/lib/apt/lists/*

RUN git clone --depth 1 https://github.com/Wan-Video/Wan2.2.git /opt/Wan2.2 \
    && sed '/^flash_attn$/d' /opt/Wan2.2/requirements.txt > /tmp/wan-requirements.txt \
    && pip install --upgrade pip \
    && pip install -r /tmp/wan-requirements.txt

COPY backend/requirements.txt /app/backend-requirements.txt
COPY workers/gpu/requirements.txt /app/gpu-requirements.txt
RUN pip install -r /app/backend-requirements.txt -r /app/gpu-requirements.txt

COPY backend /app/backend
COPY workers /app/workers
RUN mkdir -p /work/models/huggingface /work/models/Wan2.2-TI2V-5B

CMD ["python", "-m", "workers.gpu.video_worker"]
