FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STUDIOVOICE_BLENDER_BINARY=blender \
    STUDIOVOICE_3D_EEVEE_SAMPLES=24 \
    STUDIOVOICE_3D_THREADS=4 \
    LIBGL_ALWAYS_SOFTWARE=1

WORKDIR /app
# Blender supplies the headless EEVEE renderer and the procedural 3D actor rig.
# Mesa/EGL libraries allow headless CPU rendering without an attached display.
RUN apt-get update && apt-get install -y --no-install-recommends \
    blender ffmpeg fonts-dejavu-core libjpeg62-turbo libgl1 libegl1 \
    libgl1-mesa-dri libxrender1 libxfixes3 libxi6 libxkbcommon0 libsm6 \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt "Pillow>=10.4,<12"
COPY backend /app/backend
COPY workers /app/workers
CMD ["python", "-m", "workers.conventional.worker"]
