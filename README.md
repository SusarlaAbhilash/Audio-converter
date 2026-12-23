# StudioVoice — GCP cinematic screenplay studio

StudioVoice turns English and Telugu screenplays into multi-character narration and is expanding into a cinematic character-and-scene creation studio. The target runtime is **Google Cloud Platform**: the user's laptop is a browser client; speech inference and image/video generation run on private GCP services.

The visual direction is fixed: **original fictional realistic human characters with a cinematic live-action appearance**. StudioVoice creates the designs from written character descriptions; uploading reference portraits is optional, not required.

## Current implemented capabilities

- FastAPI backend and browser UI.
- UTF-8 TXT/Markdown and DOCX screenplay import, including Telugu Unicode.
- Screenplay parsing for scene headings, uppercase and Telugu speaker cues, inline `NAME: dialogue`, V.O./O.S. cues, parentheticals and action narration.
- Ten Mithi v1 Edge synthetic voices; five male and five female; English and Telugu.
- Per-character voice assignments, voice previews, pronunciation dictionary and WAV rendering.
- **Character Lab:** submit original realistic character portrait jobs from a written brief; choose 2–4 candidate designs; check job progress; view candidate images; approve one as the character's canonical portrait.
- Durable character-design job metadata and private image assets in Cloud Storage, with Pub/Sub dispatch to a separate GPU worker.
- Bearer-token authentication between the API and a private Mithi speech worker.
- Dockerfiles for the API, CPU speech worker and CUDA GPU character worker.
- GCP foundation bootstrap for the private bucket, Pub/Sub topic/subscription and separate API/GPU service accounts.

The GCP Character Lab is implemented in code, but it requires the GCP infrastructure to be provisioned and the GPU worker container to be running. GitHub commits do not create cloud resources in your project.

## GCP cinematic direction

The selected model stack is:

| Purpose | Model | State |
|---|---|---|
| Original realistic human character portraits | [FLUX.1 schnell](https://huggingface.co/black-forest-labs/FLUX.1-schnell) | Character worker implemented |
| Cinematic environment and scene video | [Wan 2.2 TI2V-5B](https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B) | Planned; video worker not implemented |
| Talking-character facial/body animation | [EchoMimicV3-Flash](https://github.com/antgroup/echomimic_v3) | Planned; Telugu audio validation still required |
| English and Telugu speech | [Mithi v1 Edge](https://huggingface.co/Oomni/mithi-v1-edge) | Existing WAV narration integration |

The model cards/repositories publish Apache-2.0 terms for these selected models. Review model and dependency licences again before redistribution or commercial production. Wan 2.2's documented single-GPU 720p pipeline calls for at least 24 GB VRAM; EchoMimicV3-Flash lists a 12 GB target. FLUX.1 schnell is the portrait model selected for the first GPU worker. These are reference configurations, not an assertion that every pipeline has already passed StudioVoice end-to-end testing.

**Telugu lip-sync is an explicit acceptance gate.** EchoMimic's public examples show English and Chinese audio encoders, so Telugu animation must be tested with actual Mithi Telugu WAVs. It will not be marked production-ready unless phoneme coverage, mouth timing and visual quality pass review.

## GCP architecture

- **API + browser UI:** CPU Cloud Run service.
- **Speech:** private CPU Mithi worker, reached through `STUDIOVOICE_TTS_URL`.
- **Character generation:** private GPU Compute Engine worker consuming Pub/Sub jobs.
- **Queue:** Pub/Sub.
- **Assets and durable job state:** private Cloud Storage bucket.
- **Authentication:** separate service accounts, IAM roles and a shared Secret Manager bearer token for the speech worker.

For the first production-style deployment, a G4 Compute Engine GPU with NVIDIA RTX PRO 6000 (96 GB) is preferred for headroom. G2 with NVIDIA L4 (24 GB) is a cost-conscious minimum and requires memory offload for the planned video stack. Google has listed G4 capacity options in Mumbai/Delhi zones and L4 options in India, but a region/zone listing does not guarantee current quota or capacity. Check the project before provisioning. GPU VMs are billed while running; they are not an always-free resource. See [Google Cloud GPU documentation](https://cloud.google.com/compute/docs/gpus) and [GPU regions/zones](https://cloud.google.com/compute/docs/regions-zones/gpu-regions-zones).

## Deploy the GCP foundation

Read [deploy/gcp/README.md](deploy/gcp/README.md) for full build and deployment instructions. Start with:

```bash
export GCP_PROJECT_ID="your-project-id"
export GCP_REGION="asia-south1"
export STUDIOVOICE_GCS_BUCKET="studiovoice-media-unique-suffix"
export STUDIOVOICE_MEDIA_TOPIC="studiovoice-media-jobs"
export STUDIOVOICE_MEDIA_SUBSCRIPTION="studiovoice-media-worker"

gcloud auth login
gcloud config set project "$GCP_PROJECT_ID"
bash deploy/gcp/bootstrap.sh
```

The bootstrap script creates:
- private Cloud Storage bucket with uniform access and public access prevention;
- Pub/Sub media topic and GPU-worker subscription;
- separate API and GPU-worker service accounts;
- required storage and messaging IAM bindings.

Then build and deploy the containers as described in [the GCP deployment guide](deploy/gcp/README.md):

- Root `Dockerfile` — FastAPI/browser API.
- `workers/speech/Dockerfile` — Mithi v1 Edge CPU speech worker.
- `workers/gpu/Dockerfile` — CUDA + FLUX.1 schnell character worker.

Do not expose speech/GPU worker ports or the media bucket publicly. Deploy the API behind an authenticated entry point. Provide its service account with Storage/Pub/Sub permissions and give the GPU service account the subscriber/storage permissions described in the guide.

## Character Lab API

- `POST /api/characters/design` — submit a character name, written appearance brief and candidate count.
- `GET /api/media-jobs/{job_id}` — retrieve durable job status and progress.
- `GET /api/media-jobs/{job_id}/assets/{asset_index}` — read a candidate image through the API from the private bucket.
- `POST /api/characters/design/{job_id}/approve` — save the selected portrait as the canonical character reference.

Required API environment:
- `GOOGLE_CLOUD_PROJECT`
- `STUDIOVOICE_GCS_BUCKET`
- `STUDIOVOICE_MEDIA_TOPIC`

GPU worker environment:
- `GOOGLE_CLOUD_PROJECT`
- `STUDIOVOICE_GCS_BUCKET`
- `STUDIOVOICE_MEDIA_SUBSCRIPTION`
- `HF_TOKEN` only when model repository access requires it.

Speech API environment:
- `STUDIOVOICE_TTS_URL` (private speech-worker URL)
- `STUDIOVOICE_TTS_TOKEN` (shared secret from Secret Manager)

## Speech and narration

Mithi v1 Edge provides ten named synthetic voices and supports English and Telugu. The API expects mono signed 16-bit 24 kHz PCM from the speech service and wraps it as WAV for the existing screenplay renderer. The service runs as a separate CPU worker on GCP; no NVIDIA GPU is required for Mithi inference.

The narration renderer does not translate scripts. Supply the English screenplay for English speech and the Telugu adaptation for Telugu speech. Telugu names, coastal Andhra diction, timing and emotional delivery must be reviewed with actual sample output before film use.

## Local development

Local Windows scripts are retained for development and regression testing only; they are not the target production architecture. For a local TTS test:
1. Run `install-local-tts.bat` once.
2. Run `start-local-tts.bat`.
3. Run `start.bat` in a second terminal.

## Tests

```bash
python -m pip install -r backend/requirements.txt
python -m pytest -q
python -m compileall -q backend tools workers
node --check frontend/app.js
bash -n deploy/gcp/bootstrap.sh
```

CI runs the automated suite on Python 3.11 and 3.12. It mocks model inference and GCP services; it does not test actual FLUX generation, Cloud IAM, GCP provisioning, audio listening quality or Telugu lip-sync. Those require acceptance tests in the target GCP project.

## Roadmap still to implement

- Wan 2.2 cinematic scene generation and storyboard-to-shot planning.
- EchoMimicV3 talking-character animation with verified English and Telugu audio alignment.
- Character wardrobe/expression/pose sheets and stronger identity consistency across shots.
- Scene/timeline editor, shot ordering, transitions, subtitles, ambience and Foley.
- FFmpeg scene composition and final H.264/AAC MP4 export.
- Project persistence, revisions, resumable render jobs and cancellation.

See [docs/GCP_VIDEO_CHARACTER_PIPELINE.md](docs/GCP_VIDEO_CHARACTER_PIPELINE.md) for the full architecture, model decisions and acceptance criteria.
