# Conventional Cinema worker

The Conventional Cinema worker consumes the existing Firestore/Pub/Sub production-shot and assembly jobs. It has two visual paths selected by visual_style:

- realistic and 2d: existing deterministic image-based 2D/2.5D renderer.
- 3d: headless Blender scene renderer, using Cycles CPU, followed by FFmpeg encoding.

## Blender 3D path

blender_engine.py validates and serializes scene/shot metadata, calls blender_scene.py in a separate Blender background process, verifies the complete 24 fps frame sequence, and encodes an H.264 MP4 shot. The normal long-form job path then saves the shot checkpoint to private GCS and invokes the shared final assembler. Audio mixing, 5.1/stereo tracks and subtitle muxing remain in the shared assembler.

The scene script provides:
- Procedural indoor, street/city, forest and coast environments.
- Procedural rigged humanoid actors with armature bones and basic face/wardrobe meshes.
- Idle, talk, walk/run, sit, point, turn, laugh, cry, anger and fight action templates.
- Grapheme-timed mouth poses from each dialogue line (approximation; not waveform/phoneme alignment).
- Cinematic camera movement, focal lengths, DOF and key/fill/rim lights.
- Scene cues for vehicles, rain and fire glow.
- Optional user background image plates.
- Imported rigged GLB, glTF and FBX character assets. Embedded actions are selected by action name; if none are present, a conservative bone-name retargeter applies basic humanoid poses.

## Project model assets

Users upload models through the authenticated project media upload-session endpoint. Supported extensions are .glb, .gltf and .fbx; maximum asset size is 500 MiB. The API verifies the project ownership through the private media manifest before the production job stores a GCS URI. The worker downloads model bytes only from the job's server-generated, owner-scoped references; browser-supplied filesystem paths/URIs are never used.

Assign a model to the saved character whose name matches the mapping submitted in character_model_assets. Characters without a model use the deterministic procedural actor. GLB is recommended for self-contained mesh/texture/rig assets. A glTF or FBX with external dependencies must have those dependencies present when Blender imports it.

## Runtime and resource limits

The Dockerfile installs Blender and FFmpeg. Cycles CPU is selected intentionally: Eevee is GPU-based, while the existing Conventional worker deployment may not have a display/GPU device. CPU rendering is compatible but can be slow; allocate a larger VM, RAM and scratch disk for real productions. Default render settings are 12 Cycles samples at 100% of 1280x720 (or 720x1280). Tune:
- STUDIOVOICE_BLENDER_THREADS: Blender render thread count (default: detected CPU count).
- STUDIOVOICE_3D_SAMPLES: Cycles samples (default: 12).
- STUDIOVOICE_3D_RESOLUTION_PERCENT: render scale (default: 100).

Each shot has a bounded Blender process timeout. The shared worker heartbeat and Pub/Sub delivery path continue to update durable job state while rendering.

## Known boundaries and acceptance

The procedural humanoid is a stylized base actor, not a photorealistic digital human. Grapheme-timed mouth poses are not phoneme/audio-aligned lip-sync. Bone-name retargeting assumes a roughly humanoid skeleton; unusual/custom rigs need authored compatible animation clips. Storyboard action classification is rule-based; it does not yet understand arbitrary complex choreography, object contact, collision, crowd behavior or physically simulated stunts.

CI tests exercise payload validation, missing-Blender handling, frame sequence verification and FFmpeg orchestration with mocked subprocesses, plus a real low-resolution three-frame Blender Cycles CPU render. A complete 5–10-second GCP shot, imported-model render and full MP4 acceptance sample must still be checked on the deployed worker before production-scale use.
