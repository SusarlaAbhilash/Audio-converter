# Conventional Cinema worker

This CPU worker does not load or call FLUX, Wan or other generative AI image/video models. It creates deterministic 2D/2.5D animatic shots from screenplay shot records and user-supplied project artwork using Pillow and FFmpeg.

It supports:
- Project-scoped uploaded character reference images and scene plates.
- Deterministic cinematic framing, slow camera push, subtitles/character labels and image treatment.
- Per-shot MP4 checkpointing to the temporary GCS production prefix.
- Firestore job/scene/shot status and shot-level retries.
- Final MP4 assembly using the shared production runtime.

This renderer is a storyboard/animatic engine, not a rigged photorealistic 3D animation studio. Realistic 3D character performances require imported rigged 3D models and authored/reusable animation clips. The conventional engine will not create unseen realistic actors or locations from text alone.

Run on a private CPU VM or container with the studiovoice-conventional service account, GOOGLE_CLOUD_PROJECT, STUDIOVOICE_GCS_BUCKET, STUDIOVOICE_CONVENTIONAL_SUBSCRIPTION and access to Firestore, Pub/Sub and Cloud Storage. No GPU is required.
