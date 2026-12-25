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

## AI Director and code-driven 3D scene compiler

The AI Director is an optional, cloud-backed planning layer for **Conventional Cinema + 3D**. It does not generate or execute Python source. Gemini receives the scene context, character descriptions and up to eight storyboard beats at a time, then returns a bounded JSON direction contract. The backend validates every value and shot ID; the worker stores the plan in the durable Firestore shot checkpoint before rendering.

The Blender compiler consumes only allow-listed fields:
- Shot size, camera angle, movement and bounded focal length.
- Actor action, emotion, blocking and concise visual direction.
- Lighting mood and color temperature.
- A small allow-listed set of procedural practical props.
- Ambience and continuity notes.

The first integration uses Gemini's Generate Content REST API. The model defaults to \`gemini-3.8-flash\`; override it with \`STUDIOVOICE_DIRECTOR_MODEL\` if your Google AI Studio project uses a different available model. The Gemini API key is entered in StudioVoice Settings and stored in the owner's private Firestore \`privateSettings/cinemaDirector\` document. It is never returned by the settings endpoint and is never copied into the production job, shot documents or browser state. The API and Conventional worker service accounts need the existing Firestore access used by StudioVoice. The worker needs outbound HTTPS access to the Gemini API.

To use it:
1. Deploy the updated API and Conventional worker images.
2. Sign in to StudioVoice and open the Settings area containing the Gemini AI Director key field.
3. Save a Gemini API key for the owner account.
4. In Conventional Cinema 3D, select **AI Director · Gemini reasoning** and submit a screenplay.
5. Monitor the production. The worker plans each scene in groups of up to eight shots, saves each validated direction, then renders the shot with the existing Blender/FFmpeg worker. Retries reuse saved directions.

Choose **Rule-based direction** to use the existing renderer without calling Gemini. Existing audio generation, per-shot dialogue TTS, spatial audio mixing, subtitles and the final stereo/AC-3 assembly remain on the existing production timeline.

### Current scope and quality boundaries

The AI Director plans shots; it does not manufacture a photorealistic digital human from text. Scene construction still uses the current procedural actors/environments or owner-uploaded rigged GLB/glTF/FBX models. For high realism, use detailed rigged character, clothing, hair, facial and environment assets. Current procedural dialogue mouth motion is still approximate grapheme-timed animation, not phoneme-aligned facial capture. A cloud AI call does not require a local NVIDIA GPU, but Blender CPU rendering can be slow and a full 10-minute production has many rendered frames. Test a short sequence on the deployed worker before increasing production length or resolution.

All model output is treated as untrusted creative data. No model-generated source code is executed, external filesystem path is accepted, or model-provided URL is downloaded by the Blender compiler.

## Project model assets

Users upload models through the authenticated project media upload-session endpoint. Supported extensions are .glb, .gltf and .fbx; maximum asset size is 500 MiB. The API verifies the project ownership through the private media manifest before the production job stores a GCS URI. The worker downloads model bytes only from the job's server-generated, owner-scoped references; browser-supplied filesystem paths/URIs are never used.

Assign a model to the saved character whose name matches the mapping submitted in character_model_assets. Characters without a model use the deterministic procedural actor. GLB is recommended for self-contained mesh/texture/rig assets. A glTF or FBX with external dependencies must have those dependencies present when Blender imports it.

## Runtime and resource limits

The Dockerfile installs Blender and FFmpeg. Cycles CPU is selected intentionally: Eevee is GPU-based, while the existing Conventional worker deployment may not have a display/GPU device. CPU rendering is compatible but can be slow; allocate a larger VM, RAM and scratch disk for real productions. Native shot dimensions now follow the selected export profile (for example 1920x1080 or 3840x2160) instead of rendering every shot at 720p and upscaling. The renderer enforces even dimensions, an 8192-pixel edge limit and a 17-megapixel per-frame limit. Default Cycles settings are 12 samples and 100% resolution; 2K/4K CPU rendering can be substantially slower and use more RAM/scratch space. Tune:
- STUDIOVOICE_BLENDER_THREADS: Blender render thread count (default: detected CPU count).
- STUDIOVOICE_3D_SAMPLES: Cycles samples (default: 12).
- STUDIOVOICE_3D_RESOLUTION_PERCENT: render scale (default: 100).

Each shot has a bounded Blender process timeout. The shared worker heartbeat and Pub/Sub delivery path continue to update durable job state while rendering.

## Known boundaries and acceptance

The procedural humanoid is a stylized base actor, not a photorealistic digital human. Grapheme-timed mouth poses are not phoneme/audio-aligned lip-sync. Bone-name retargeting assumes a roughly humanoid skeleton; unusual/custom rigs need authored compatible animation clips. Storyboard action classification is rule-based; it does not yet understand arbitrary complex choreography, object contact, collision, crowd behavior or physically simulated stunts.

CI tests exercise payload validation, missing-Blender handling, frame sequence verification and FFmpeg orchestration with mocked subprocesses, plus a real low-resolution three-frame Blender Cycles CPU render. A complete 5–10-second GCP shot, imported-model render and full MP4 acceptance sample must still be checked on the deployed worker before production-scale use.
