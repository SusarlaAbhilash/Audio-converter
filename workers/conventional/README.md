# Conventional Cinema worker

This private CPU worker does not load FLUX, Wan or other generative image/video models. It supports two render paths selected from the production visual style.

## Blender 3D mode

For `visual_style=3d`, the worker launches headless Blender (EEVEE) for every screenplay shot. The scene builder creates original procedural stylized humanoids and their hierarchical armatures, attaches facial/body geometry to bones, and animates:

- Idle breathing and head movement.
- Walk/run-style alternating leg and arm cycles when shot direction indicates movement.
- Dialogue gestures and coarse text-timed mouth-open/mouth-closed shapes.
- Stable character styling keyed by saved character ID, with supported description hints for hair, skin, wardrobe, glasses and beard.
- Multi-character establishing/action blocking from persisted scene speaker lists.
- Procedural indoor/outdoor environments, office/control-room props, coast/forest/city elements and rain-streak treatment.
- Uploaded scene artwork as a 3D backdrop, cinematic camera moves, depth of field and key/fill/rim lighting.
- Landscape/portrait H.264 shot clips at 24 fps.

The procedural cast and scene construction is deterministic for a given character profile and scene. It is a stylized procedural 3D engine, not a photorealistic AAA actor pipeline. It does not yet import arbitrary FBX/GLB rigs, retarget motion-capture, simulate cloth/hair/physics, or perform phoneme-aligned lip-sync. Mouth motion is an approximate cadence derived from screenplay text; it is not synchronized to the actual dialogue waveform.

## 2D / 2.5D modes

For `visual_style=realistic` or `2d`, the existing Pillow/FFmpeg renderer uses project-owned character/scene artwork, deterministic camera pan/zoom, image treatment, dialogue cards and subtitles.

## Worker operations

- Per-shot MP4 checkpoints to the temporary GCS production prefix.
- Firestore job/scene/shot status, shot-level leases, retries and stale-job recovery.
- Shared final MP4 assembly with subtitles and the optional Audio Library soundtrack.
- Spatial audio mix with selectable 5.1 and stereo AC-3 tracks.

The worker image installs headless Blender, FFmpeg, Pillow and Mesa software-rendering libraries. It does not require an NVIDIA GPU. Blender EEVEE render speed and RAM usage depend on VM CPU/RAM, resolution, samples and shot duration. For smaller CPU workers, tune:

- `STUDIOVOICE_3D_RESOLUTION_PERCENT` (default 100; try 75 for initial validation).
- `STUDIOVOICE_3D_EEVEE_SAMPLES` (default 24; try 16 for initial validation).
- `STUDIOVOICE_3D_THREADS` (default 4; do not exceed available vCPUs).
- `STUDIOVOICE_3D_SHOT_TIMEOUT` (default 3600 seconds).

Before enabling 3D productions on a deployment, run a real Blender/EEVEE/H.264 smoke render from the repository root:

```bash
STUDIOVOICE_3D_RESOLUTION_PERCENT=25 \
STUDIOVOICE_3D_EEVEE_SAMPLES=8 \
STUDIOVOICE_3D_THREADS=2 \
python tools/smoke_test_conventional_3d.py
```

The command creates a temporary 5-second 3D character shot and validates the MP4 with FFprobe. It does not access GCP or change project data. The same smoke test runs in the dedicated GitHub Actions Blender job.

Run on a private CPU VM/container with the `studiovoice-conventional` service account, `GOOGLE_CLOUD_PROJECT`, `STUDIOVOICE_GCS_BUCKET`, `STUDIOVOICE_CONVENTIONAL_SUBSCRIPTION`, Firestore/Pub/Sub access and a persistent scratch volume. No worker HTTP port is exposed.
