# StudioVoice — GCP screenplay, Conventional Cinema and AI Cinema

StudioVoice is a browser-based film-previsualization and narration workspace. Production jobs run on GCP; the browser is only the client. The product has two production engines:

1. **Conventional Cinema** — no generative image/video AI. Its CPU worker supports Blender-rendered procedural 3D characters and environments as well as image-based 2D/2.5D animatic shots, then assembles them into an MP4.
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

Generated screenplay WAVs are automatically saved to the Audio Library with the screenplay text used for the render. The movie production panel can select an Audio Library WAV as its soundtrack. Spoken dialogue is not automatically synthesized and aligned per shot by the movie pipeline yet; select a rendered/uploaded WAV to add speech/audio to the final MP4.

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

The Conventional Cinema 3D mode now creates deterministic procedural humanoid meshes with an armature and reusable body rig. The 2D/2.5D modes continue to use artwork references.

## Long-form movie pipeline

1. The API saves the screenplay and creates a durable Firestore production job.
2. The storyboard planner separates the screenplay into scenes and individual shots, retaining speaker names, dialogue text and scene order.
3. Each shot is stored as a Firestore checkpoint and queued independently through Pub/Sub.
4. The selected worker renders one shot and saves its intermediate MP4 to a temporary Cloud Storage prefix.
5. Firestore records shot status, completed counts, percentage, current stage, elapsed time, ETA and worker heartbeat.
6. After all shots finish, a shared FFmpeg assembler concatenates the clips, embeds dialogue subtitles and optionally muxes the selected Audio Library soundtrack WAV.
7. The final MP4 is saved as a normal user-owned Video Library item. Intermediate shot clips are removed after the completed job and final asset are committed.

The browser only observes job status; it does not own the work. Logging out, closing the browser or switching devices does not cancel a production. GCP workers continue while running. If a worker VM stops, processing pauses until it is started again; Pub/Sub retains messages for the configured seven-day period. Shot-level Firestore leases prevent duplicate concurrent rendering, and stale-job recovery can requeue abandoned checkpoints after a worker restart.

The ETA starts with a configurable per-shot estimate and improves using completed-shot timings. It is an estimate, not a guaranteed finish time. The default storyboard limit is 1,200 shots and can be raised after reviewing storage, time and cost.

## Conventional Cinema — no generative AI

- Runs on a private CPU VM and does not load FLUX, Wan or other generative video models.
- **3D mode:** headless Blender creates original procedural humanoid meshes, a hierarchical armature, rigidly weighted body parts, stable character styling from saved character IDs/descriptions, and keyframed idle, walk and dialogue-gesture performances. Facial mouth shapes animate to a coarse text-derived cadence.
- **3D environments:** scene headings/narration select procedural interior, office/control-room, street, coast, forest, night and rain treatments. Uploaded scene artwork can be placed as a 3D backdrop. Cinematic cameras, depth of field, key/fill/rim lighting and H.264 shot rendering are included.
- **2D/2.5D modes:** uploaded character/scene artwork, deterministic pan/zoom, image treatment, speaker labels/dialogue cards and FFmpeg encoding remain available.
- Screenplay scene speaker lists and saved character profiles are persisted with production jobs. Dialogue close-ups use the matching speaker; establishing/action shots can stage the scene cast.
- Saves shot checkpoints to temporary GCS storage and uses the shared final assembler.

**Quality boundary:** this is a procedural stylized 3D renderer, not a photorealistic AAA character system. Characters are generated from Blender geometry and do not yet use full production sculpted meshes, motion-capture retargeting, cloth/hair simulation or physically simulated crowds. Dialogue mouth movement is text-timed approximation, not phoneme-accurate audio lip-sync. Validate on the target CPU VM before using long-form/high-resolution jobs.

## AI Cinema

- FLUX.1 schnell worker for original character artwork.
- Wan 2.2 TI2V-5B worker for text-to-video and image-to-video storyboard shots.
- 5/8/10-second shots, 24 fps, landscape or portrait.
- Per-shot prompts, seeds and output checkpoints are retained in the production records.
- Shared subtitle/audio muxing and final MP4 assembly.

Wan's documented single-GPU TI2V-5B path needs roughly 24 GB VRAM; an NVIDIA L4 is one possible minimum. GPU VRAM is different from VM disk storage. The Wan checkpoint snapshot is about 34 GB, so it cannot be stored on a 24 GB boot disk. Use a separate persistent model disk (the deployment guide recommends 100–150 GB), plus separate scratch space for final assembly. A 24 GB disk does not provide 24 GB VRAM. Confirm GCP GPU quota/capacity and model access before enabling AI Cinema. GPU instances incur charges while running.

## Important feature boundaries

- The movie pipeline creates storyboard shots and assembles them into one MP4. It is a scene/shot production and review system, not a guaranteed cinema-release renderer.
- Conventional Cinema 3D mode creates procedural rigged stylized actors; it is not photorealistic AAA animation and does not provide motion-capture retargeting or phoneme-accurate lip-sync.
- AI Cinema depends on the private Wan GPU worker and sufficient GPU VRAM/model storage.
- Dialogue text is captioned from the screenplay. For spoken movie dialogue, render/upload a soundtrack WAV in Audio Studio and select it in production. Per-line audio alignment/lip-sync inside each shot is not yet implemented.
- EchoMimic talking-character facial/body animation and validated Telugu phoneme-level lip-sync remain future milestones. Telugu narration is supported; Telugu talking-character lip-sync is not yet claimed supported.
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
- workers/conventional/Dockerfile: CPU Conventional Cinema worker with headless Blender, FFmpeg and Pillow.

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
