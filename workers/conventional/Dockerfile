FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STUDIOVOICE_3D_SAMPLES=12

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg blender fonts-dejavu-core libjpeg62-turbo libgl1 libgl1-mesa-dri libegl1 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt "Pillow>=10.4,<12"
COPY backend /app/backend
COPY workers /app/workers
CMD ["python", "-m", "workers.conventional.worker"]
