# StudioVoice — GCP screenplay, Conventional Cinema and AI Cinema

StudioVoice is a browser-based film-previsualization and narration workspace. Production jobs run on GCP; the browser is only the client. The product has two production engines:

1. **Conventional Cinema** — deterministic scene and shot rendering. Realistic/2D styles retain the image-based 2D/2.5D renderer; the 3D style uses a headless Blender scene renderer with articulated procedural actors, imported rigged GLB/glTF/FBX models, action retargeting, camera animation, generated sets, selected props/VFX and final MP4 assembly.
2. **AI Cinema** — FLUX character artwork and Wan 2.2 text/image-to-video shots rendered by a private GCP GPU worker, followed by the same final movie assembler.

Both engines share the screenplay, characters, project media library, storyboard/job database and production progress UI.

## Accounts, projects and cross-device persistence

- Firebase Authentication supports Google and email/password login.
- FastAPI verifies Firebase ID tokens and derives the user ID from the verified token.
- Firestore is the database of record when STUDIOVOICE_DATABASE_BACKEND=firestore.
- Projects, screenplay text, voice assignments, characters, media manifests, storage counters, production jobs, scene/shot checkpoints, progress events and output IDs are stored in Firestore.
- Long screenplay and attached text are split into ordered Firestore chunks.
- Audio, video and image bytes are stored in private Cloud Storage; Firestore stores their object references and metadata.
- Signing in with the same account on another device retrieves the same projects, production jobs and media.
- Large uploads use authenticated Cloud Storage resumable sessions.
- Playback/download uses short-lived signed GCS URLs issued after server-side ownership verification.
- Users can delete media from Audio Library or Video Library. The API deletes the object, its object generations, attached text and Firestore metadata, then frees the storage quota.

Default Firestore-mode quotas:
- 12 GiB per project.
- 18 GiB per Firebase account across projects.
- 8 GiB maximum final MP4 output.

Override with STUDIOVOICE_PROJECT_QUOTA_BYTES, STUDIOVOICE_USER_QUOTA_BYTES and STUDIOVOICE_MAX_OUTPUT_BYTES. These are media-library quotas, not VM boot-disk capacity.

## Separate workspaces

- **Video Studio:** scene prompts, character references, engine selector, full-movie production, scene/shot progress and job history.
- **Audio Studio:** screenplay parsing, per-character English/Telugu voices, pronunciation dictionary and WAV narration.
- **Video Library:** uploaded/generated MP4s, playback, download and deletion.
- **Audio Library:** uploaded/generated audio, attached script text, playback, download and deletion.

Generated screenplay WAVs are automatically saved to the Audio Library with the screenplay text used for the render. For AI Cinema, each dialogue/narration shot is also synthesized automatically using the matching saved English or Telugu character voice; its WAV is checkpointed in Cloud Storage and mixed at the correct movie-timeline offset. A separate Audio Library soundtrack and spatial dialogue/Foley/music cues can be layered into either engine. Conventional Cinema does not automatically synthesize character dialogue.

## Character visual choices

All six UI combinations are available:

| Character appearance | Image source |
|---|---|
| Realistic human | Upload reference or generate original design |
| 3D animated | Upload reference or generate original design |
| 2D illustrated | Upload reference or generate original design |

- Uploaded character images are saved with the project.
- AI-generated 2–4 candidate designs use FLUX.1 schnell; the user can approve a canonical reference and retain prompt/seed metadata.
- Saved character references are matched to screenplay speaker names for dialogue shots.

Conventional Cinema's 3D choice now invokes Blender. It can create procedural rigged actors or use uploaded GLB/glTF/FBX models with embedded animations where available. For custom models without clips, the renderer applies conservative humanoid bone-name retargeting.

## Long-form movie pipeline

1. The API saves the screenplay and creates a durable Firestore production job.
2. The storyboard planner separates the screenplay into scenes and individual shots, retaining speaker names, dialogue text and scene order.
3. Each shot is stored as a Firestore checkpoint and queued independently through Pub/Sub.
4. The selected worker renders one shot and saves its intermediate MP4 to a temporary Cloud Storage prefix. For AI Cinema, the GPU worker also synthesizes that shot's English/Telugu dialogue or narration with the saved Audio Studio voice assignment and stores the WAV checkpoint.
5. Firestore records shot status, completed counts, percentage, current stage, elapsed time, ETA, worker heartbeat, stable seed and generated-media references.
6. After all shots finish, the shared FFmpeg assembler concatenates the clips, embeds timed dialogue subtitles and mixes AI-generated per-shot speech, optional Audio Library soundtrack and spatial sound cues into the final 5.1 and stereo audio programmes.
7. The final MP4 is saved as a normal user-owned Video Library item. Intermediate shot clips and dialogue WAVs are removed only after the completed job and final asset are committed.

The browser only observes job status; it does not own the work. Logging out, closing the browser or switching devices does not cancel a production. GCP workers continue while running. If a worker VM stops, processing pauses until it is started again; Pub/Sub retains messages for the configured seven-day period. Shot-level Firestore leases prevent duplicate concurrent rendering, and stale-job recovery can requeue abandoned checkpoints after a worker restart.

The ETA starts with a configurable per-shot estimate and improves using completed-shot timings. It is an estimate, not a guaranteed finish time. The default storyboard limit is 1,200 shots and can be raised after reviewing storage, time and cost.

## Conventional Cinema — no generative AI

- Runs on a private CPU VM; it does not load FLUX, Wan or other generative video models.
- Uses uploaded character/scene artwork, scripted shot compositions, deterministic 2D/2.5D camera pan/zoom, image treatment, speaker labels/dialogue cards and FFmpeg encoding.
- Reuses saved character reference images for matching dialogue speakers.
- Saves shot checkpoints to temporary GCS storage and uses the shared final assembler.

Conventional Cinema now has a Blender 3D path alongside its existing 2D/2.5D renderer:

- Procedural humanoid actors are generated from saved character profiles and attached to hierarchical armatures.
- Project-owned rigged GLB, glTF and FBX characters can be uploaded privately and assigned per character. The importer normalizes model size/placement and uses embedded actions where available; it falls back to bone-name-based humanoid action templates when it cannot select a suitable clip.
- Built-in procedural animation templates include idle, talk, walk/run, sit, point, turn, wave, nod, shrug, crouch/kneel, laugh/cry, fear/anger and fight actions.
- Scene generation creates stylized interiors/exteriors, props, vehicles and weather treatments, with animated camera movement, depth of field and cinematic key/fill/rim lighting.
- Each rendered shot is saved to the existing job checkpoint pipeline; FFmpeg then assembles the screenplay shots and optional dual-track spatial-audio programme into the final MP4.

**Quality boundaries:** this is a controllable stylized procedural 3D production engine, not a photorealistic AAA digital-human system. It does not provide universal retargeting for every custom skeleton, production motion capture, physically simulated hair/cloth/crowds or detailed facial acting. Dialogue mouth shapes are estimated from screenplay graphemes, not aligned to actual waveform phonemes; validated English/Telugu audio-driven lip-sync remains a separate milestone. Use self-contained GLB models where possible; external files referenced by glTF or FBX may need to be packaged with the model. A real Blender render and custom-model import test on the target GCP worker are required before treating the deployment as production-accepted.

## AI Cinema

- FLUX.1 schnell worker for original character artwork and approved canonical character references.
- Wan 2.2 TI2V-5B worker for screenplay-aware text-to-video and image-to-video storyboard shots.
- 5/8/10-second shots at 24 fps, landscape or portrait.
- Scene heading, shot direction, visual style, delivery cue and character-bible descriptions are combined into each prompt.
- Stable per-shot seeds and durable intermediate MP4 checkpoints make retries reproducible.
- Saved Audio Studio assignments are validated before a job starts. Every dialogue/narration shot is synthesized with the relevant English/Telugu Mithi voice; the WAV is checkpointed and mixed at its exact movie-timeline position.
- Final assembly writes dialogue subtitles and two audio programmes: AC-3 5.1 and stereo 2.0. Existing music and spatial sound cues can be added.
- Production state, storyboard, retry status and final files remain in the user's private cloud project across devices.

Wan's single-GPU TI2V-5B path needs approximately 24 GB VRAM; an NVIDIA L4 is a minimum-capacity option, not a guarantee of successful inference for every prompt or job. GPU VRAM is different from VM disk storage. The model snapshot is about 34.2 GB, so it cannot be stored on a 24 GB boot disk. The worker preflights GPU memory and free space, and uses a separate persistent model disk mounted at `/work` (100–150 GB is recommended) with scratch headroom for final assembly. Confirm GPU quota/capacity and model access before enabling AI Cinema. GPU instances incur charges while running.

## Important feature boundaries

- The movie pipeline creates storyboard shots and assembles them into one MP4. It is a scene/shot production and review system, not a guaranteed cinema-release renderer.
- Conventional Cinema includes a Blender procedural/imported-rig 3D path and a retained image-based 2D/2.5D path; its 3D output is stylized, not photorealistic AAA animation.
- AI Cinema depends on the private Wan GPU worker and sufficient GPU VRAM/model storage.
- AI Cinema automatically generates and aligns spoken English/Telugu dialogue WAVs to the shot timeline. It does not yet guarantee that Wan-generated mouth movements visually match that speech.
- EchoMimicV3 or another audio-driven facial/body animation stage is not integrated into the movie worker. Telugu/Indic visual lip-sync is not claimed supported until a language-appropriate audio encoder and real Telugu WAV acceptance tests pass. Telugu TTS and subtitle rendering are supported; Telugu visual lip-sync is a separate capability.
- GitHub CI mocks cloud services/model inference; it does not provision the user's GCP resources or run real Wan inference. End-to-end GCP acceptance testing is required.

## GCP deployment

See the full GCP deployment guide and cinema architecture:
- deploy/gcp/README.md
- docs/GCP_VIDEO_CHARACTER_PIPELINE.md

The bootstrap provisions private Cloud Storage, Firestore Native, a Pub/Sub topic and character/AI-video/conventional subscriptions, Artifact Registry, separate API/speech/GPU/conventional service accounts and scoped IAM permissions.

Set names and run the bootstrap:

~~~bash
export GCP_PROJECT_ID="your-project-id"
export GCP_REGION="asia-south1"
export STUDIOVOICE_GCS_BUCKET="studiovoice-media-unique-suffix"
export STUDIOVOICE_MEDIA_TOPIC="studiovoice-media-jobs"
export STUDIOVOICE_MEDIA_SUBSCRIPTION="studiovoice-media-worker"
export STUDIOVOICE_VIDEO_SUBSCRIPTION="studiovoice-video-worker"
export STUDIOVOICE_CONVENTIONAL_SUBSCRIPTION="studiovoice-conventional-worker"

gcloud auth login
gcloud config set project "$GCP_PROJECT_ID"
bash deploy/gcp/bootstrap.sh
~~~

Deploy the API with STUDIOVOICE_DATABASE_BACKEND=firestore. Configure Firebase sign-in and migrate existing GCS project metadata using tools/migrate_gcs_to_firestore.py --uid FIREBASE_UID. Then build/deploy the speech, Conventional Cinema and AI Cinema workers according to the deployment guide.

### Container images

- Root Dockerfile: FastAPI API/browser app.
- workers/speech/Dockerfile: private Mithi v1 Edge CPU speech worker.
- workers/gpu/Dockerfile: FLUX.1 schnell character-design GPU worker.
- workers/gpu/video.Dockerfile: Wan 2.2 AI Cinema GPU worker.
- workers/conventional/Dockerfile: CPU Conventional Cinema worker with headless Blender, FFmpeg, Cycles CPU rendering and model-import support.

Do not expose worker ports or the Cloud Storage bucket publicly. Cloud Run must allow users to load the sign-in UI; protected data endpoints verify Firebase ID tokens. Keep STUDIOVOICE_AUTH_DISABLED unset/false in production.

## Main production API routes

| Route | Purpose |
|---|---|
| POST /api/productions | Save screenplay, create scene/shot storyboard and start production |
| GET /api/productions?project_id=... | List project production jobs |
| GET /api/productions/{job_id} | Retrieve job, scene/shot progress, events and ETA |
| POST /api/productions/{job_id}/cancel | Request cancellation at a safe shot boundary |
| POST /api/video/generate | Queue a standalone Wan video shot |
| GET /api/projects/{project_id}/media | List cloud media by type |
| DELETE /api/projects/{project_id}/media/{asset_id} | Delete media and free quota |
| POST /api/render | Generate and save a screenplay narration WAV |

## Tests

~~~bash
python -m pip install -r backend/requirements.txt
python -m pytest -q
python -m compileall -q backend tools workers
node --check frontend/app.js
bash -n deploy/gcp/bootstrap.sh
~~~

CI runs on Python 3.11 and 3.12. GCP services and model inference are mocked in CI; actual IAM, queue delivery, Wan inference, FFmpeg assembly, cross-device access and restart recovery must be acceptance-tested in the target GCP project.

## Local development

Windows local TTS scripts remain for development/regression. GCP is the intended production runtime; the browser does not execute the AI models.


## Dual-track spatial audio export — Conventional Cinema

Every completed movie MP4 now carries two separately selectable audio programmes:
- **AC-3 5.1 surround, 48 kHz, 640 kbps** (default track).
- **AC-3 stereo 2.0, 48 kHz, 224 kbps** (compatibility track). 244 kbps is not an available standard AC-3 encoder rate; 224 kbps is the adjacent supported rate.

The CPU mixer uses FFmpeg and NumPy; no AI model or NVIDIA GPU is used. It creates PCM masters and encodes them into the MP4. The final assembler verifies that exactly two AC-3 audio streams exist, with six and two channels at the expected rates and bitrates, before saving the movie to the Video Library.

The production panel accepts audio-library assets as cue sources. Each cue can be positioned at front centre, rear surround, rear-left or rear-right, or moved left-to-right / right-to-left across the horizontal sound field. Mono dialogue and effects are spatialised using equal-power panning. Stereo music beds preserve their stereo image. A diffuse ambience preset spreads mono ambience across the front and surround speakers. Optional timing, duration and gain controls are saved in the production job.

**Use genuine audio files:** dialogue, music, Foley and ambience are sourced from user-uploaded or user-generated Audio Library files. The mixer positions and mixes those files; it does not invent sound effects. Ensure every uploaded source is licensed for the intended use.

**5.1 height limitation:** 5.1 has five ear-level channels plus LFE; it has no overhead/height channel. Rain can be spread through the surrounds to create an enveloping horizontal ambience, but true overhead placement requires an Atmos/height-channel master (for example 5.1.2) or a separately rendered binaural headphone mix. This 5.1 export does not claim Atmos or Dolby certification.

For a file with both tracks, use a player with an audio-track selector (for example VLC or a compatible television/media player). Some browser-native video players do not expose audio-track selection, even though both tracks are present in the MP4.


## Conventional Cinema 3D stage

Select **Conventional Cinema** and **3D animated characters** to route each storyboard shot through Blender in background mode. The CPU Cycles renderer creates a 24 fps image sequence and FFmpeg encodes a shot MP4. The shared production pipeline still owns shot checkpoints, Firestore status, Pub/Sub scheduling, final stitching, subtitles and the dual AC-3 audio export.

The 3D stage currently includes:
- Deterministic indoor, street/city, forest and coastal set dressing selected from scene headings.
- Procedurally generated humanoid actors with a skeletal armature, clothing/hair/skin materials, eyes, nose and animated mouth.
- Idle, talking, walk/run, sit, point, turn, laugh, cry, angry and fight gesture templates.
- Text-driven approximate English/Telugu grapheme mouth-shape timing for generated procedural actors.
- Camera push/pull coverage, focal-length changes, depth of field and key/fill/rim lighting.
- Scene cues for moving cars/buses, rain and fire glow; uploaded still artwork can be placed as a distant background plate.
- Per-character assignment of private rigged models (GLB/glTF/FBX), including use of a matching embedded animation clip or conservative bone-name action retargeting.

Upload a self-contained rigged model from the **3D characters, rigs and performances** panel. GLB is the most convenient single-file choice because it can carry mesh, materials, textures, armature and animation clips in one asset. External resources referenced by a glTF file must also be available to Blender at import time; FBX texture paths likewise need their dependencies. Models are limited to 500 MB per asset. Without a model, the procedural humanoid is the fallback.

The mouth animation is estimated from screenplay graphemes over the shot duration; it is not acoustic/phoneme-aligned lip-sync. It cannot guarantee exact Telugu or English viseme timing against a mixed soundtrack. Uploaded models need a compatible humanoid rig for useful retargeting; arbitrary non-humanoid rigs may remain static or require authoring/retargeting work. The procedural actor is a stylized base mesh, not a photorealistic digital human. Final visual quality depends on model, textures, materials, lighting, and render settings.

The renderer uses Cycles CPU for compatibility with CPU-only workers. Cycles renders may take minutes per 5–10 second shot. For sustained use, run the Conventional worker on a larger CPU VM with sufficient RAM and scratch disk; the existing small E2-medium style VM is suitable only for limited smoke tests and is not a feature-film render farm. Tune STUDIOVOICE_BLENDER_THREADS, STUDIOVOICE_3D_SAMPLES, and STUDIOVOICE_3D_RESOLUTION_PERCENT to balance quality, time, and resource use.


## Dual production engines

When creating a movie, choose one of two independent engines:

- **Conventional Cinema** — deterministic 2D/2.5D asset rendering or Blender Cycles CPU 3D rendering, with scene/shot checkpoints and FFmpeg assembly.
- **AI Cinema Engine** — Wan 2.2 TI2V-5B generates 5/8/10-second 24 fps shots from screenplay context and approved character references. Each shot uses a stable seed and screenplay/character-bible prompt context. The AI worker can synthesize English/Telugu dialogue per shot from the project's saved Audio Studio voice assignments through the private Mithi TTS service; dialogue WAVs are stored as shot checkpoints and mixed at their timeline positions into the final movie's 5.1 and stereo tracks. Subtitles follow the shot/dialogue timing.

The two choices share the long-form project, storyboard, durable job/retry, media-library and final assembly systems. The selected engine is stored with the production job and routed to its own worker subscription; the Conventional worker ignores AI jobs and the AI worker ignores Conventional jobs.

**AI Cinema requirements and limits:** Wan 2.2 TI2V-5B requires a CUDA GPU and at least 24 GB VRAM according to its reference single-GPU path. Its model files require approximately 34.2 GB; use a persistent model disk with additional download/cache headroom. The worker preflights GPU memory and free model-disk space before model download. The container defaults the model and Hugging Face caches to `/work/models`, which must be a persistent mounted volume. Production shot inference is not run in the browser or on a normal CPU VM.

The AI dialogue path synthesizes and mixes speech, but this is **not visual lip-sync**. Generated Wan video does not currently guarantee that the mouth matches the spoken WAV. EchoMimicV3/another audio-driven animation backend and Telugu/Indic audio-encoder validation remain separate acceptance gates; the current upstream Flash audio encoder is not a validated Telugu solution. Do not mark Telugu lip-sync complete until actual Telugu WAV tests pass.

The repository CI tests source logic, job contracts, screenplay scale, and mocked/model-independent behavior. Real Wan output requires the private GPU worker, model access, persistent model storage, the private TTS endpoint and a separately authorized production test. Phase G / deployment is not performed by this branch.
