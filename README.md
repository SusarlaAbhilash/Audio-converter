# StudioVoice — GCP screenplay, video and audio studio

StudioVoice is a browser-based creative workspace for screenplay narration and AI-generated cinematic scenes. The production runtime is Google Cloud Platform: your laptop and phone are browser clients. Projects, scripts, reference images, audio files, generated videos and job records are stored server-side in a private Cloud Storage bucket.

## What is implemented

### User accounts and cross-device projects
- Firebase Authentication with Google sign-in and email/password sign-in.
- Backend verification of Firebase ID tokens; the server derives the user ID from the verified token.
- Cloud-backed project list, create, open, update and delete operations.
- Screenplay text and per-character English/Telugu voice assignments auto-save to the active project.
- Project and media records are scoped beneath the signed-in Firebase UID in Cloud Storage. Signing in with the same account on another device opens the same projects and files.

### Separate Video and Audio areas
- Video Studio and Audio Studio are separate tabs.
- Video Library and Audio Library show assets from the current project.
- Audio uploads can include the corresponding screenplay/dialogue text as a stored attachment.
- Generated narration WAVs are saved automatically to the Audio Library with the exact screenplay text used for that render.
- Uploaded and generated MP4s are saved to the Video Library.
- Large browser uploads use authenticated GCS resumable sessions; video/audio bytes go directly from the browser to Cloud Storage instead of passing through the Cloud Run API.
- Media playback/download uses short-lived signed Cloud Storage URLs issued only after ownership verification.
- Users can delete audio/video files from the library. The API deletes the object, attached script sidecar (if any) and manifest from the project bucket prefix. If Cloud Storage soft-delete retention is enabled, an administrator may retain recoverable data until its retention expiry.

### Character design
All six combinations are available in the UI:

| Character style | Reference image source |
|---|---|
| Realistic human characters | Upload a reference image or generate original character designs |
| 3D animated characters | Upload a reference image or generate original character designs |
| 2D illustrated characters | Upload a reference image or generate original character designs |

- Upload an image and save it as a project character reference.
- Or generate 2–4 original character candidates with FLUX.1 schnell, review them and approve one canonical design.
- The approved design, prompt, seed, model and character metadata are stored with the project.
- Character references can be selected as image-to-video starting frames.

### First video-generation path
- Wan 2.2 TI2V-5B worker on a private GCP GPU VM.
- Text-to-video from a scene prompt.
- Image-to-video from an uploaded or approved character reference.
- 5, 8 or 10-second individual shots, 24 fps, landscape or portrait framing.
- Pub/Sub job queue and durable progress/failure records in Cloud Storage.
- Completed MP4s are stored under the owning user's project prefix and appear in Video Library.

### Existing audio workflow
- FastAPI backend and browser UI.
- TXT/Markdown/DOCX screenplay import with Telugu Unicode.
- Screenplay parser for scene headings, uppercase and Telugu speaker cues, inline `NAME: dialogue`, V.O./O.S., parentheticals and action narration.
- Ten Mithi v1 Edge voices (five male, five female) for English and Telugu.
- Per-character voice assignment and voice previews.
- Pronunciation dictionary and stitched WAV narration.
- Generated audio and optional script attachment persist in the signed-in user's Cloud Storage project.

## Current video scope and remaining work

The Wan worker renders individual scene shots from prompts or reference images. The following are not yet implemented:
- Full screenplay-to-storyboard planning and shot breakdown.
- Multi-shot scene/timeline editor, shot ordering, camera controls and continuity tools.
- EchoMimicV3 talking-character facial/body animation.
- Verified Telugu phoneme/lip-sync path. Telugu narration works, but Telugu talking-character animation is not claimed ready.
- Transitions, subtitles, ambience, Foley and music tracks.
- FFmpeg assembly of multiple generated shots into a final H.264/AAC screenplay-length MP4.
- Production-grade project revision history and render cancellation/recovery UI.

Do not treat this first Wan implementation as a fully automated feature-film renderer. It is an individual-shot generation and review workflow.

## GCP architecture

- **API/UI:** FastAPI on Cloud Run.
- **Authentication:** Firebase Authentication in the browser and Firebase Admin ID-token verification in FastAPI.
- **Speech:** private CPU Mithi v1 Edge service reached through `STUDIOVOICE_TTS_URL`.
- **Character design:** private GPU Compute Engine worker using FLUX.1 schnell.
- **Video generation:** private GPU Compute Engine worker using Wan 2.2 TI2V-5B.
- **Queues:** Pub/Sub media topic with separate character and video worker subscriptions.
- **Storage:** private Cloud Storage for projects, jobs, scripts, references, audio and MP4 assets.
- **IAM:** separate API, speech and GPU worker service accounts; application-level ownership checks on all user project and media endpoints.

Wan's documented single-GPU TI2V-5B path requires at least 24 GB VRAM, making an NVIDIA L4 (24 GB) the minimum target. A larger G4 RTX PRO 6000 offers more memory headroom. Check current quota and machine availability in your project. GPU VMs are billed while they run and are not an always-free resource. Refer to [Google Compute Engine GPU documentation](https://cloud.google.com/compute/docs/gpus) and the [Wan 2.2 model card](https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B).

## Deploy / update in your GCP project

The project includes a bootstrap script and complete guide:

- [GCP deployment guide](deploy/gcp/README.md)
- [GCP video and character architecture](docs/GCP_VIDEO_CHARACTER_PIPELINE.md)

The bootstrap script creates:
- Private Cloud Storage bucket with uniform access and public access prevention.
- Pub/Sub topic, character-worker subscription and video-worker subscription.
- Artifact Registry repository.
- API, speech and GPU service accounts.
- Required Storage/Pub/Sub/Artifact Registry IAM roles and API self-signing permission for short-lived media URLs.

Run from the repository root:

```bash
export GCP_PROJECT_ID="your-project-id"
export GCP_REGION="asia-south1"
export STUDIOVOICE_GCS_BUCKET="studiovoice-media-unique-suffix"
export STUDIOVOICE_MEDIA_TOPIC="studiovoice-media-jobs"
export STUDIOVOICE_MEDIA_SUBSCRIPTION="studiovoice-media-worker"
export STUDIOVOICE_VIDEO_SUBSCRIPTION="studiovoice-video-worker"

gcloud auth login
gcloud config set project "$GCP_PROJECT_ID"
bash deploy/gcp/bootstrap.sh
```

Then follow the deployment guide to configure Firebase providers/web app settings, build containers, deploy the API and speech worker, and run the character/video GPU workers. GitHub commits do not create or modify resources in your GCP project.

### Containers

- Root `Dockerfile`: API and browser UI.
- `workers/speech/Dockerfile`: Mithi v1 Edge CPU speech worker.
- `workers/gpu/Dockerfile`: FLUX.1 schnell character worker.
- `workers/gpu/video.Dockerfile`: Wan 2.2 video worker.

Firebase Authentication must be configured in Firebase Console:
- Enable Google and Email/Password sign-in providers.
- Add the Cloud Run/custom domain to Firebase authorized domains.
- Set `FIREBASE_PROJECT_ID`, `STUDIOVOICE_FIREBASE_API_KEY`, `STUDIOVOICE_FIREBASE_AUTH_DOMAIN`, and `STUDIOVOICE_FIREBASE_APP_ID` on the API service.
- Do not set `STUDIOVOICE_AUTH_DISABLED=true` in production.

Do not expose worker ports or make the Cloud Storage bucket public. The Cloud Run web app must be browser-accessible for login; user data APIs require a valid Firebase ID token.

## Key API routes

| Route | Purpose |
|---|---|
| `GET /api/config` | Public Firebase web config |
| `GET /api/projects` | List the signed-in user's projects |
| `POST /api/projects` | Create a project |
| `GET/PUT/DELETE /api/projects/{project_id}` | Read/update/delete a project |
| `POST /api/projects/{project_id}/media/upload-session` | Create a user-scoped Cloud Storage resumable upload |
| `POST /api/projects/{project_id}/media/{asset_id}/complete-upload` | Verify and register completed direct uploads |
| `POST /api/projects/{project_id}/media` | Small multipart media upload |
| `GET /api/projects/{project_id}/media` | List project assets by media type |
| `DELETE /api/projects/{project_id}/media/{asset_id}` | Delete the asset and its sidecar text |
| `POST /api/projects/{project_id}/characters/reference` | Upload and save a character reference |
| `POST /api/characters/design` | Queue original character candidates |
| `POST /api/video/generate` | Queue Wan 2.2 video generation |
| `GET /api/media-jobs/{job_id}` | Check character/video job progress |
| `POST /api/render` | Generate and persist a screenplay narration WAV |

## Tests

```bash
python -m pip install -r backend/requirements.txt
python -m pytest -q
python -m compileall -q backend tools workers
node --check frontend/app.js
bash -n deploy/gcp/bootstrap.sh
```

CI runs the automated suite on Python 3.11 and 3.12. Cloud services and model inference are mocked in ordinary CI; actual GCP IAM/networking, GPU inference speed, visual quality, and lip-sync must be validated in the target GCP project.

## Local development

Windows local TTS scripts are retained for development and regression testing. GCP is the intended runtime for the deployed project; the browser does not need to run the AI models locally.
