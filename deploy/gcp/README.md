# StudioVoice on Google Cloud

This is a deployment scaffold for the GCP-first StudioVoice architecture. It creates the Cloud Storage and Pub/Sub resources used by asynchronous character design. It does **not** create a VM or deploy a service automatically; GPU quotas, machine availability, model access and project billing must be confirmed in the target GCP project.

## Target services

| Service | Runtime | Responsibility |
|---|---|---|
| API + web UI | Cloud Run CPU service | Single-owner session login, screenplay parsing, project API, job submission and progress |
| Database | Firestore Native | Project, screenplay, character, media, scene/shot, job, lease, quota and ETA metadata |
| Speech worker | Private CPU VM/container | Mithi v1 Edge English/Telugu WAV generation |
| Conventional Cinema worker | Private CPU VM/container | Blender Cycles 3D actors/environments and imported rigs, plus retained 2D/2.5D shots; FFmpeg assembly |
| Character worker | Private GPU Compute Engine VM | FLUX.1 schnell original character artwork |
| AI Cinema worker | Private GPU Compute Engine VM | Wan 2.2 text/image-to-video shots and shared MP4 assembly |
| Binary media | Private Cloud Storage | Uploaded/generated audio, images, intermediate shot clips and final MP4 files |
| Queue | Pub/Sub | Durable asynchronous character, shot and assembly tasks |

The Character Lab, multi-shot screenplay storyboard, durable AI Cinema job/shot pipeline, Wan 2.2 generation worker and shared multi-scene MP4 assembly are implemented in source. Per-shot English/Telugu dialogue synthesis and final audio-timeline mixing are now implemented through the private Mithi TTS contract. An editable multi-track timeline editor, EchoMimic talking-character visual animation and validated Telugu lip-sync remain later milestones.

## 1. Set project variables

Use a globally unique bucket name, ideally with a random suffix. Choose a region close to the users and where the required GPU family is actually available.

```bash
export GCP_PROJECT_ID="your-project-id"
export GCP_REGION="asia-south1"
export STUDIOVOICE_GCS_BUCKET="studiovoice-media-unique-suffix"
export STUDIOVOICE_MEDIA_TOPIC="studiovoice-media-jobs"
export STUDIOVOICE_MEDIA_SUBSCRIPTION="studiovoice-media-worker"
export STUDIOVOICE_VIDEO_SUBSCRIPTION="studiovoice-video-worker"
export STUDIOVOICE_AUDIO_SUBSCRIPTION="studiovoice-audio-worker"

gcloud auth login
gcloud config set project "$GCP_PROJECT_ID"
bash deploy/gcp/bootstrap.sh
```

The bootstrap script enables required APIs, creates a private bucket with uniform access and public-access prevention, creates the Firestore Native database if one does not exist, creates a Pub/Sub topic plus separate character-design, AI-video, Conventional Cinema and Audio Studio subscriptions, and creates API, speech, GPU and conventional-worker service accounts. It grants Firestore, storage and Pub/Sub subscriber/publisher access to the identities that need them, Artifact Registry read access to worker VMs, and the API service account permission to sign short-lived media URLs.

## 2. Build the application and worker images

The bootstrap script creates the Artifact Registry repository and grants the speech/GPU VM identities permission to pull images. Authenticate Docker:

```bash
gcloud auth configure-docker "$GCP_REGION-docker.pkg.dev"
```

Build and push the API image:

```bash
export REGISTRY="$GCP_REGION-docker.pkg.dev/$GCP_PROJECT_ID/studiovoice"
gcloud builds submit --tag "$REGISTRY/api:latest" --file Dockerfile .
```

Build and push the CPU speech worker image (Mithi model files are downloaded during image build):

```bash
gcloud builds submit --tag "$REGISTRY/speech:latest" --file workers/speech/Dockerfile .
```

Build and push the GPU character worker image:

```bash
gcloud builds submit --tag "$REGISTRY/character-gpu:latest" --file workers/gpu/Dockerfile .
gcloud builds submit --tag "$REGISTRY/video-gpu:latest" --file workers/gpu/video.Dockerfile .
gcloud builds submit --tag "$REGISTRY/conventional:latest" --file workers/conventional/Dockerfile .
```

The GPU image uses the PyTorch 2.15.0 CUDA 13.2 runtime (suitable for the current G2/G4 driver guidance) plus the FLUX inference dependencies. The model weights are downloaded by Diffusers when the worker starts, and cached on the VM disk. Keep the Hugging Face token in Secret Manager if the selected model revision requires authenticated download; never commit it to Git.

## 3. Deploy the API

Create a high-entropy speech-worker token, store it in Secret Manager, and grant the API service account access to that one secret:

```bash
gcloud secrets create studiovoice-tts-token --replication-policy=automatic
read -rsp "Paste a new TTS bearer token: " STUDIOVOICE_TTS_TOKEN; echo
printf '%s' "$STUDIOVOICE_TTS_TOKEN" | gcloud secrets versions add studiovoice-tts-token --data-file=-
unset STUDIOVOICE_TTS_TOKEN
gcloud secrets add-iam-policy-binding studiovoice-tts-token \
  --member="serviceAccount:studiovoice-api@$GCP_PROJECT_ID.iam.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"
# The AI Cinema GPU worker also calls the private Mithi speech service.
gcloud secrets add-iam-policy-binding studiovoice-tts-token \
  --member="serviceAccount:studiovoice-gpu@$GCP_PROJECT_ID.iam.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"
```

Set the TTS worker's private address and token secret before deploying the API.

```bash
gcloud run deploy studiovoice-api \
  --image "$REGISTRY/api:latest" \
  --region "$GCP_REGION" \
  --service-account "studiovoice-api@$GCP_PROJECT_ID.iam.gserviceaccount.com" \
  --allow-unauthenticated \
  --update-env-vars "GOOGLE_CLOUD_PROJECT=$GCP_PROJECT_ID,STUDIOVOICE_DATABASE_BACKEND=firestore,STUDIOVOICE_GCS_BUCKET=$STUDIOVOICE_GCS_BUCKET,STUDIOVOICE_MEDIA_TOPIC=$STUDIOVOICE_MEDIA_TOPIC,STUDIOVOICE_TTS_URL=http://PRIVATE_SPEECH_WORKER_IP:8080,STUDIOVOICE_OWNER_EMAIL=YOUR_OWNER_EMAIL,STUDIOVOICE_OWNER_ID=studiovoice-owner,STUDIOVOICE_SESSION_TTL_SECONDS=604800" \
  --update-secrets "STUDIOVOICE_TTS_TOKEN=studiovoice-tts-token:latest,STUDIOVOICE_ADMIN_PASSWORD_HASH=studiovoice-admin-password-hash:latest,STUDIOVOICE_SESSION_SECRET=studiovoice-session-secret:latest"
```

Cloud Run must allow the browser to load the sign-in page. FastAPI protects all API routes except the public health/config and single-owner login/session bootstrap routes. The owner password hash and session-signing secret are injected from Secret Manager; do not put the plaintext password or session secret in environment values, source code, images or shell history. Configure Cloud Run egress/VPC connectivity so the API can reach the private speech worker. Do not expose the speech worker port to the public internet.

## 4. Run the private CPU speech worker

Run the speech image on a private CPU VM. Attach the `studiovoice-speech` service account created by bootstrap. This container runs both the private Mithi HTTP endpoint and the durable Audio Studio Pub/Sub consumer; the consumer keeps accepted WAV-render jobs running independently of any browser session and writes completed WAVs plus their screenplay text to the user's Audio Library. Make the VM reachable from the Cloud Run VPC egress path using private IP only. On the VM, set `PRIVATE_IP` to its internal address and provide the speech token from Secret Manager through a protected startup script/environment file:

```bash
docker run -d --name studiovoice-speech --restart unless-stopped \
  -p "$PRIVATE_IP:8080:8080" \
  -e GOOGLE_CLOUD_PROJECT="$GCP_PROJECT_ID" \
  -e STUDIOVOICE_GCS_BUCKET="$STUDIOVOICE_GCS_BUCKET" \
  -e STUDIOVOICE_DATABASE_BACKEND=firestore \
  -e STUDIOVOICE_AUDIO_SUBSCRIPTION="$STUDIOVOICE_AUDIO_SUBSCRIPTION" \
  -e STUDIOVOICE_TTS_HOST=0.0.0.0 \
  -e STUDIOVOICE_TTS_TOKEN="$STUDIOVOICE_TTS_TOKEN" \
  "$REGISTRY/speech:latest"
```

Create a private firewall rule allowing TCP 8080 only from the API's VPC connector/egress range. The speech container refuses non-loopback binding without a token and checks the bearer token for both health and synthesis requests.

## 5. Provision the GPU character worker

The bootstrap creates the GPU worker service account but does not automatically provision an expensive accelerator. Current official Compute Engine documentation lists:
- G2 with NVIDIA L4 (24 GB VRAM), a cost-conscious minimum for the planned video pipeline.
- G4 with NVIDIA RTX PRO 6000 (96 GB VRAM), the preferred headroom for FLUX and later video models.

Google's GPU region/zone matrix has listed G4 availability in India (including Mumbai `asia-south1-c` and Delhi zones) and L4 options in India. **A listed zone does not guarantee live capacity or quota.** Check quota and current capacity in your project before creating the VM. GPU instances are billed while running; they are not an always-free resource.

The worker container requires:
- NVIDIA driver and NVIDIA Container Toolkit configured on the VM.
- Attached GPU worker service account (also granted Artifact Registry reader by bootstrap).
- `GOOGLE_CLOUD_PROJECT` and `STUDIOVOICE_GCS_BUCKET`.
- `STUDIOVOICE_MEDIA_SUBSCRIPTION` set to the subscription created above.
- `HF_TOKEN` only if access to the chosen model weights requires it.

Example container invocation after the VM's NVIDIA runtime is configured:

```bash
docker run -d --name studiovoice-character-worker --restart unless-stopped \
  --gpus all --ipc=host -v studiovoice-hf-cache:/models/huggingface \
  -e GOOGLE_CLOUD_PROJECT="$GCP_PROJECT_ID" \
  -e STUDIOVOICE_GCS_BUCKET="$STUDIOVOICE_GCS_BUCKET" \
  -e STUDIOVOICE_DATABASE_BACKEND=firestore \
  -e STUDIOVOICE_MEDIA_SUBSCRIPTION="$STUDIOVOICE_MEDIA_SUBSCRIPTION" \
  -e HF_TOKEN="$HF_TOKEN" \
  "$REGISTRY/character-gpu:latest"
```

Use Secret Manager or the VM's attached identity rather than storing a long-lived token in shell history. When idle, stop the GPU VM or automate start/stop around queued work; do not leave a large GPU running unnecessarily.

## 6. Required model validation

- Generate at least four candidate portraits for a sample screenplay character and approve one.
- Verify the approved character JSON and canonical portrait are in the private bucket.
- Run the same character through future scene reference generation and inspect identity consistency.
- Validate Mithi English and Telugu speech separately.
- Telugu talking-character animation remains gated until EchoMimicV3-Flash (or a compatible Indic adapter) is tested against real Mithi Telugu audio.
- Keep GPU logs, model version, generation seed, peak VRAM and render timing for each test.

## Important notes

- No GCP resources are created by GitHub commits; run the bootstrap/deployment commands in the user's own GCP project.
- The Cloud Storage bucket and Pub/Sub job contract are required for the Character Lab button to work. Without those environment variables and IAM grants, the API returns a configuration error rather than pretending a job was queued.
- The character worker and speech worker are private services. Do not use `--allow-unauthenticated`, public bucket ACLs, or public firewall rules for either worker.
- This repository implements WAV narration, original character portrait generation, and individual Wan 2.2 text/image-to-video shot generation. The full screenplay-to-storyboard planner, multi-shot timeline editor, EchoMimic talking-character animation, Telugu lip-sync and final multi-scene MP4 assembly remain future milestones.

## Single-owner authentication setup

StudioVoice does not use single-owner authentication. The browser signs in with one owner email and password. FastAPI issues an HTTP-only, Secure, SameSite=Lax session cookie; session records are stored in Firestore so logout revokes the session across instances. Unsafe API requests must include the matching CSRF cookie value in the `X-CSRF-Token` header.

Generate the owner password hash on a trusted machine. The helper prompts without echoing the password and prints only a scrypt hash:

```bash
python tools/generate_admin_password_hash.py
```

Create the two secrets if they do not already exist, add secret versions, and grant the Cloud Run API service account access to only these secrets:

```bash
gcloud secrets create studiovoice-admin-password-hash --replication-policy=automatic
python tools/generate_admin_password_hash.py | gcloud secrets versions add studiovoice-admin-password-hash --data-file=-
gcloud secrets create studiovoice-session-secret --replication-policy=automatic
openssl rand -hex 32 | gcloud secrets versions add studiovoice-session-secret --data-file=-

API_SA="studiovoice-api@$GCP_PROJECT_ID.iam.gserviceaccount.com"
for SECRET in studiovoice-admin-password-hash studiovoice-session-secret; do
  gcloud secrets add-iam-policy-binding "$SECRET" \
    --member="serviceAccount:$API_SA" \
    --role="roles/secretmanager.secretAccessor"
done
```

Set `STUDIOVOICE_OWNER_EMAIL` to the one email address allowed to sign in. Set `STUDIOVOICE_OWNER_ID` to a stable owner namespace (default: `studiovoice-owner`). Do not change it after projects or media have been created. If earlier data already exists beneath `studiovoice/users/{legacy_uid}/` or `studiovoiceUsers/{legacy_uid}`, use that exact legacy UID as `STUDIOVOICE_OWNER_ID` to keep it accessible; do not create a new namespace until the old data has been inspected.

Use Cloud Run `--update-secrets` for `STUDIOVOICE_ADMIN_PASSWORD_HASH` and `STUDIOVOICE_SESSION_SECRET`, and `--update-env-vars` for the owner email, stable owner ID and session TTL. Keep the existing TTS secret mapping. The API service account must retain Firestore access (`roles/datastore.user`) for owner sessions and StudioVoice data. No Firebase project, Firebase Web App, Firebase Auth provider or Firebase API key is required.

For local HTTP development only, set `STUDIOVOICE_COOKIE_SECURE=false`; leave the default secure-cookie behavior enabled on the HTTPS Cloud Run service.

## Deploy the Wan 2.2 video worker

The first video-generation implementation uses Wan 2.2 TI2V-5B for text-to-video and image-to-video. It accepts 5, 8 or 10-second shots at 24 fps, in landscape or portrait framing. The reference pipeline requires at least 24 GB GPU memory; an NVIDIA L4 is the minimum target and a larger accelerator gives more headroom. Confirm GPU quota and zone availability before provisioning.

Attach the studiovoice-gpu service account to the GPU VM. Configure NVIDIA drivers and Container Toolkit. Mount a dedicated persistent model/work disk at /work so the Wan checkpoint and Hugging Face cache are preserved between restarts. Then run:

```bash
docker run -d --name studiovoice-video-worker --restart unless-stopped \
  --gpus all --ipc=host \
  -v /mnt/disks/studiovoice-ai-models:/work \
  -e GOOGLE_CLOUD_PROJECT="$GCP_PROJECT_ID" \
  -e STUDIOVOICE_GCS_BUCKET="$STUDIOVOICE_GCS_BUCKET" \
  -e STUDIOVOICE_DATABASE_BACKEND=firestore \
  -e STUDIOVOICE_VIDEO_SUBSCRIPTION="$STUDIOVOICE_VIDEO_SUBSCRIPTION" \
  -e STUDIOVOICE_TTS_URL="http://PRIVATE_SPEECH_WORKER_IP:8080" \
  -e STUDIOVOICE_TTS_TOKEN="$(gcloud secrets versions access latest --secret=studiovoice-tts-token)" \
  -e HF_TOKEN="$HF_TOKEN" \
  "$REGISTRY/video-gpu:latest"
```

The worker consumes from the dedicated video subscription, writes progress/scene/shot state to Firestore and stores shot checkpoints/final MP4s in Cloud Storage. It has no public HTTP port. Do not run character and video jobs concurrently on one 24 GB GPU if that would exhaust VRAM. The separate persistent model disk prevents the Wan weights from filling the 24 GB boot disk.

## Cross-device media and deletion

Project metadata, screenplay text, voice assignments, uploaded reference images, generated audio, generated video and uploaded media are stored in the private bucket beneath:

```
studiovoice/users/STUDIOVOICE_OWNER_ID/projects/PROJECT_ID/...
```

The owner ID is read only from server configuration; the application never trusts a browser-supplied owner ID. Audio and Video Library pages list media for the selected project. Playback/download links are short-lived signed Cloud Storage URLs issued only after an ownership check.

Large audio/video uploads use a GCS resumable session: FastAPI authenticates the user and creates a session for an object under that user's project path, then the browser PUTs the file directly to Cloud Storage. This avoids proxying a 500 MB audio or 2 GB video through the Cloud Run request, which has a 32 MiB HTTP/1 request size limit. The browser notifies FastAPI after the upload completes, and the server verifies object size/type before creating its media manifest. The session URI is a bearer upload credential, so keep it private and use HTTPS. The bucket CORS config is required for browser uploads.

Deleting a library item removes its media object, all object generations, attached screenplay sidecar and manifest. The bootstrap config disables object versioning and soft-delete retention to make app deletion permanent for new objects. If the bucket already contained soft-deleted objects before this setting was changed, their existing retention may still run to expiry.

## Long-form movie production: Firestore, CPU Conventional Cinema and AI Cinema

Movie production and Audio Studio WAV rendering are durable server-side workflows. The browser only submits a task and displays Firestore job state; it does not own, render or cancel accepted work. Switching tabs, closing Chrome, backgrounding a phone, switching apps or signing out does not cancel a task. Only the authenticated project owner can cancel from the explicit Cancel control. Pub/Sub retains messages for seven days, Firestore stores durable job state and leases, and worker recovery requeues abandoned work. A later login with the configured single-owner credentials retrieves the same project, task history and Library media. Workers continue while their VM/container remains running; if a VM is stopped, the job remains saved but processing pauses until that worker starts again.

### Database and file storage

Enable the Firestore-backed data layer on the API and on every production worker:

```bash
STUDIOVOICE_DATABASE_BACKEND=firestore
```

Firestore is the database of record for:
- user-owned projects, names, screenplay text and character voice assignments;
- character metadata, style, reference asset IDs and canonical character URI;
- audio/video/image media manifests, file sizes, storage counters and attached screenplay/dialogue text;
- production job state, scene/shot storyboard, progress events, retry state, timestamps and ETA;
- Audio Studio render requests, voice assignments, progress, retry and explicit-cancellation state;
- final movies, permanent shot clips, generated dialogue WAVs and Audio Studio WAV media asset IDs with project ownership.

Long screenplay and attached script text are split into ordered Firestore chunks to stay below the per-document size limit. Actual WAV, MP4 and image bytes are not stored inside Firestore documents. They remain in the private Cloud Storage bucket, with references recorded in Firestore.

After deploying the new API, migrate existing GCS JSON project manifests for the configured StudioVoice owner before relying on Firestore as the only metadata backend:

```bash
export STUDIOVOICE_DATABASE_BACKEND=firestore
export GOOGLE_CLOUD_PROJECT="$GCP_PROJECT_ID"
export STUDIOVOICE_GCS_BUCKET="your-private-bucket"
python tools/migrate_gcs_to_firestore.py --uid "$STUDIOVOICE_OWNER_ID"
```

Run this once for the chosen owner ID if that GCS namespace already contains project manifests. Existing binary files stay at their current Cloud Storage object names; the migration imports their metadata and any attached screenplay text. It does not migrate files that existed only on a local computer. Do not run it against a new owner namespace unless that prefix actually contains legacy project manifests.

### Queue and independent background workers

The bootstrap creates four worker subscriptions on the shared media topic:
- `studiovoice-media-worker` for character design;
- `studiovoice-video-worker` for AI Cinema / Wan 2.2;
- `studiovoice-conventional-worker` for Conventional Cinema;
- `studiovoice-audio-worker` for Audio Studio screenplay WAV synthesis, consumed by the private speech worker.

Build the CPU Conventional Cinema worker:

```bash
gcloud builds submit --tag "$REGISTRY/conventional:latest" --file workers/conventional/Dockerfile .
```

Attach the `studiovoice-conventional` service account to a private CPU VM. The worker needs no NVIDIA GPU:

```bash
mkdir -p /mnt/disks/studiovoice-work/tmp
docker run -d --name studiovoice-conventional --restart unless-stopped \
  -v /mnt/disks/studiovoice-work:/work \
  -e GOOGLE_CLOUD_PROJECT="$GCP_PROJECT_ID" \
  -e STUDIOVOICE_GCS_BUCKET="$STUDIOVOICE_GCS_BUCKET" \
  -e STUDIOVOICE_DATABASE_BACKEND=firestore \
  -e STUDIOVOICE_CONVENTIONAL_SUBSCRIPTION="$STUDIOVOICE_CONVENTIONAL_SUBSCRIPTION" \
  -e TMPDIR=/work/tmp \
  "$REGISTRY/conventional:latest"
```

The conventional renderer creates deterministic image-based 2D/2.5D animatic shots from uploaded character/scene artwork and FFmpeg camera movement. It does not call FLUX, Wan or another generative image/video model. It is not yet a rigged photorealistic 3D performance renderer: actual walking, facial performance and full 3D movement need rigged 3D models and authored animation clips. The UI requires uploaded character/background images for good continuity.

Build the Wan video worker if you have enabled AI Cinema:

```bash
gcloud builds submit --tag "$REGISTRY/video-gpu:latest" --file workers/gpu/video.Dockerfile .
```

### Disk space versus GPU VRAM

These are different resources:
- **24 GB boot disk:** storage for the VM operating system and basic services. It is not enough for the Wan model checkpoint and long-form video assembly scratch.
- **Wan model disk:** attach a separate persistent disk; use at least 100–150 GB for the published checkpoint, Hugging Face cache, model metadata and working room. Mount it at `/models`.
- **Assembly scratch disk:** provide a separate writable work mount (for example `/work`) for FFmpeg batches and final assembly. Long scripts can generate many clips; monitor this disk and keep free space.
- **GPU VRAM:** the selected Wan 2.2 TI2V-5B reference path requires approximately 24 GB GPU memory. An NVIDIA L4 is one possible minimum configuration; it is not the only possible GPU. A 24 GB disk does not give the VM 24 GB VRAM.

The Wan checkpoint snapshot is about 34 GB in the referenced published file listing, so do not place it on the 24 GB boot disk. The model and Hugging Face cache must be on the attached persistent model disk. The AI worker also requires an NVIDIA GPU with sufficient VRAM; if your GCP server has no such GPU, leave AI Cinema disabled and use Conventional Cinema.

Attach the `studiovoice-gpu` service account, configure NVIDIA drivers and Container Toolkit, mount the model disk at `/models`, and mount an assembly/scratch disk at `/work`. Then run:

```bash
mkdir -p /mnt/disks/studiovoice-models /mnt/disks/studiovoice-work/tmp
docker run -d --name studiovoice-video-worker --restart unless-stopped \
  --gpus all --ipc=host \
  -v /mnt/disks/studiovoice-ai-models:/work \
  -v /mnt/disks/studiovoice-work:/work \
  -e GOOGLE_CLOUD_PROJECT="$GCP_PROJECT_ID" \
  -e STUDIOVOICE_GCS_BUCKET="$STUDIOVOICE_GCS_BUCKET" \
  -e STUDIOVOICE_DATABASE_BACKEND=firestore \
  -e STUDIOVOICE_VIDEO_SUBSCRIPTION="$STUDIOVOICE_VIDEO_SUBSCRIPTION" \
  -e WAN_MODEL_DIR=/models/Wan2.2-TI2V-5B \
  -e HF_HOME=/models/huggingface \
  -e TMPDIR=/work/tmp \
  -e HF_TOKEN="$HF_TOKEN" \
  "$REGISTRY/video-gpu:latest"
```

Also set `STUDIOVOICE_DATABASE_BACKEND=firestore` on the Cloud Run API. The API service account and both production worker service accounts need the Firestore and storage/Pub/Sub IAM permissions created by `bootstrap.sh`. The conventional worker has no public HTTP port; neither worker should be exposed to the internet.

### What happens when a large screenplay is submitted

1. The API saves the screenplay to the project and creates a Firestore production job.
2. The storyboard planner splits the screenplay into scene records and individual shot records, retaining dialogue speaker names and text.
3. The first shot is published to Pub/Sub. The selected engine's worker renders one shot at a time and saves each completed MP4 checkpoint to the temporary Cloud Storage production prefix.
4. After each shot, Firestore records the shot status, completed counts, progress percentage, elapsed time, average observed render time and remaining-time estimate. Worker heartbeats update elapsed/remaining time while a shot is being rendered.
5. During final assembly, each rendered shot MP4 is copied into the user's Video Library. Each AI-generated dialogue WAV is copied into the Audio Library with its screenplay text and timing. The final assembly task concatenates the clips, embeds the selected multilingual subtitle tracks, mixes dialogue and optional Audio Library sound cues into 5.1/stereo and saves the finished MP4 to the user's Video Library.
6. Only temporary internal checkpoints are cleaned, after the final MP4, permanent per-shot Library assets and completed job state have been committed. Permanent Library items remain until the owner explicitly deletes them.

Jobs are not tied to a browser session. Changing Chrome tabs, closing the tab, closing the app or switching mobile apps does not cancel a job. Only the user's explicit Cancel action can request cancellation. If the VM/worker is stopped, processing pauses and the queued/checkpointed job remains saved; it can resume after the worker starts again. Pub/Sub retains queued messages for seven days. Keep the speech worker running for Audio Studio WAV jobs, the Conventional worker running for Conventional Cinema and the GPU worker running for AI Cinema. CI validates the code contract, but real-GCP worker restart/recovery acceptance tests are still required.

Progress/ETA is an estimate, not a guaranteed completion time. Initial ETA uses configured per-shot estimates, then is recalculated from completed shot timings and updated by a worker heartbeat. A very long screenplay can expand into many clips; the default storyboard guard is 1,200 shots (`STUDIOVOICE_MAX_SHOTS`) and can be raised after storage, time and cost review.

### Storage limits and cleanup

Firestore stores metadata and text; Cloud Storage stores persistent media binaries. The default account quota is 18 GiB across projects and the default per-project quota is 12 GiB. These can be changed with `STUDIOVOICE_USER_QUOTA_BYTES` and `STUDIOVOICE_PROJECT_QUOTA_BYTES`. The default maximum final movie size is 8 GiB (`STUDIOVOICE_MAX_OUTPUT_BYTES`). Deleted library items have their GCS objects and Firestore metadata removed; their size is subtracted from the usage counters.

Permanent shot MP4s are saved as separate Video Library assets. AI dialogue/narration WAVs and Audio Studio screenplay WAVs are saved as Audio Library assets with attached screenplay text and project metadata. Those permanent objects are not part of worker cleanup and remain available on other signed-in devices until the owner deletes them. Only internal retry/assembly checkpoints beneath `studiovoice-tmp/productions/` are deleted after their permanent Library copies and final output are durable. The lifecycle file `deploy/gcp/temp-lifecycle.json` deletes orphaned temporary checkpoints older than seven days. Applying a lifecycle file replaces the bucket's existing lifecycle rules, so inspect/export existing rules before running:

```bash
gcloud storage buckets update "gs://$STUDIOVOICE_GCS_BUCKET" --lifecycle-file=deploy/gcp/temp-lifecycle.json
```

Keep permanent user media under the account quotas, and do not enable object versioning/soft-delete retention if immediate physical reclamation after user deletion is required. New GCS buckets are configured by the bootstrap script for no object versioning and no soft-delete retention; existing bucket policy/retention settings should be checked before applying it.

### Current implementation boundaries

- Conventional Cinema is a no-generative-AI image-based 2D/2.5D animatic renderer. It is not a ready-made full 3D rig/actor performance system.
- AI Cinema uses Wan 2.2 for individual storyboard shots; FLUX character generation can be used for project character design. AI Cinema requires the GPU worker and separate model disk.
- Both paths share scene/shot storyboards, durable job progress, ETA, final MP4 assembly and cloud libraries.
- Dialogue text is placed into subtitles. To include spoken dialogue in the final movie, first render or upload a soundtrack WAV in Audio Studio and select it in the production panel. The current pipeline does not yet synthesize and time-align every screenplay line into per-shot audio automatically.
- This implementation has passed source-level CI tests with GCP mocked. Actual GCP IAM, queue delivery, Wan inference, FFmpeg production assembly, device-to-device access and restart recovery must be acceptance-tested in your project before relying on it for a full feature film.


### Dual-track 5.1 spatial audio export

The shared final assembler now uses FFmpeg/NumPy on the CPU-only Conventional Cinema worker to mix Audio Library dialogue, Foley, music and ambience cues into two PCM masters, then muxes two AC-3 tracks into the final MP4:

| Track | Channels | Sample rate | Bitrate | Default |
|---|---:|---:|---:|---|
| AC-3 5.1 surround | 6 | 48 kHz | 640 kbps | Yes |
| AC-3 stereo 2.0 | 2 | 48 kHz | 224 kbps | No |

The requested 244 kbps is not a supported standard AC-3 encoder bitrate; the build uses 224 kbps instead. The worker runs FFprobe on the finished MP4 and fails assembly if the two AC-3 streams, channel counts, sample rate or bitrates do not match the expected profile.

The production panel can add up to 80 Audio Library cues. A cue records its asset ID (resolved and ownership-checked by the API), start time, optional duration, gain, LFE send and spatial preset. Available presets include front centre, rear surround, surround-left, surround-right, left-to-right movement, right-to-left movement, diffuse rain/ambience and stereo music bed. Mono point-source cues use equal-power panning; stereo beds retain their left/right content. The main soundtrack can be positioned when it is mono; stereo files retain their stereo image.

**No extra audio model or GPU is required.** FFmpeg is already installed by workers/conventional/Dockerfile; NumPy is already in backend/requirements.txt. Use real, appropriately licensed source audio uploaded to the user's Audio Library. The mixer does not create Foley/music/rain recordings. For character dialogue and scene effects to occupy different speaker positions, provide separate dialogue/voice/SFX stems as separate Audio Library assets; a single pre-mixed stereo movie soundtrack cannot be separated into independent sources by this mixer.

**Important channel limit:** 5.1 has no height speakers. The rain/ambience preset distributes sound through the front and surround bed but does not render true overhead audio. True overhead effects require a separate Atmos/height-capable format (such as 5.1.2) or a binaural headphone mix. The MP4 contains AC-3 tracks; this is not a Dolby certification claim.

To inspect a completed MP4 from a terminal:

```bash
ffprobe -v error -select_streams a \
  -show_entries stream=index,codec_name,channels,channel_layout,sample_rate,bit_rate:stream_tags=title \
  -of json "StudioVoice-sample.mp4"
```

The expected order is AC-3 5.1(side), six channels, 48 kHz, 640000 bps; then AC-3 stereo, two channels, 48 kHz, 224000 bps.

After deploying the updated Conventional Cinema image, create a short sample production with (1) a mono dialogue file routed to rear surround, (2) a mono bus/vehicle effect with left-to-right movement, and (3) a real rain ambience file set to the diffuse surround preset. Download the MP4 and inspect/select each track in a player that exposes audio-track selection. Test on a correctly configured 5.1 speaker system; stereo headphones or laptop speakers cannot verify physical surround placement.


## Conventional Cinema 3D deployment

The Conventional worker image now includes Blender. Rebuild it whenever the 3D engine, Blender scene script or worker integration changes:

gcloud builds submit --tag "$REGISTRY/conventional:latest" --file workers/conventional/Dockerfile .

Deploy this image to the existing private Conventional worker VM/container. Preserve its existing service account, Firestore and GCS configuration, Pub/Sub subscription, work-volume mounts, restart policy and networking. Do not recreate subscriptions or bootstrap resources just to update the image.

The 3D renderer uses Blender Cycles on CPU, so it does not need an NVIDIA runtime. It is much more CPU-intensive than the legacy image-based 2D/2.5D renderer. For sustained rendering, plan a larger VM (starting point: 8 vCPU / 32 GiB RAM) and a writable scratch volume sized for frame sequences. Validate with one 5-second sample shot before raising the queue concurrency. The current small E2-medium class VM is not recommended for long-form 3D productions.

Optional environment settings:
- STUDIOVOICE_BLENDER_THREADS: Blender render thread count; defaults to detected CPU count.
- STUDIOVOICE_3D_SAMPLES: Cycles samples per pixel; default 12.
- STUDIOVOICE_3D_RESOLUTION_PERCENT: render resolution percentage; default 100.

In StudioVoice choose Conventional Cinema -> 3D animated characters. Characters without assigned models use the procedural rigged actor. To use a custom character, create/save a 3D character in Character Lab, upload a compatible rigged .glb, .gltf or .fbx model in the 3D panel, and select it for that character. Prefer self-contained GLB assets. A model import/animation smoke test is required after deployment.

The Blender worker currently provides stylized procedural actors, rule-based action templates, estimated grapheme-based mouth poses, generated sets, camera/light rigs and selected effects. It is not yet a photorealistic digital-human pipeline and does not provide audio-aligned phoneme lip-sync or full physical choreography. Treat the first deployed result as an integration/visual acceptance sample, not as evidence of feature-film quality.


### AI Cinema dialogue and private-worker networking

For AI movie jobs with dialogue or narration, the Wan GPU worker also calls the private Mithi TTS endpoint for each shot. Configure the worker with \`STUDIOVOICE_TTS_URL\` and \`STUDIOVOICE_TTS_TOKEN\` from the private Secret Manager contract. Never expose the speech endpoint publicly.

The existing Astra TTS firewall plan allows the Cloud Run Direct VPC egress CIDR to TCP 8481. Because AI dialogue synthesis is executed by the asynchronous GPU worker (not by the Cloud Run request handler), Phase G must also add a narrowly scoped allow for the dedicated AI GPU worker source IP/CIDR or a supported source service-account/tag rule. Preserve the explicit deny for every other source. Do not widen the rule to the whole internal VPC.

Mount a dedicated persistent model/work disk at \`/work\` on the AI GPU VM. The AI Docker image stores \`WAN_MODEL_DIR\` and \`HF_HOME\` under \`/work/models\`; the current Conventional renderer's attached work disk must not be assumed to be simultaneously attachable to another VM.
