# StudioVoice on Google Cloud

This is a deployment scaffold for the GCP-first StudioVoice architecture. It creates the Cloud Storage and Pub/Sub resources used by asynchronous character design. It does **not** create a VM or deploy a service automatically; GPU quotas, machine availability, model access and project billing must be confirmed in the target GCP project.

## Target services

| Service | Runtime | Responsibility |
|---|---|---|
| API + web UI | Cloud Run CPU service | Screenplay parsing, voice casting, project API, job submission and status |
| Speech worker | Private CPU VM/container | Mithi v1 Edge English/Telugu WAV generation |
| Character worker | Private GPU Compute Engine VM | FLUX.1 schnell original realistic character portraits |
| Video worker | Private GPU Compute Engine VM | Wan 2.2 text-to-video and image-to-video MP4 generation |
| Storage | Private Cloud Storage | Jobs, character bibles, image assets, scene clips, audio stems and final MP4s |
| Queue | Pub/Sub | Durable background media work |

The Character Lab and first Wan 2.2 video-generation worker are implemented in source. The timeline editor, multi-shot screenplay assembly, EchoMimic talking-character animation and Telugu lip-sync remain later milestones.

## 1. Set project variables

Use a globally unique bucket name, ideally with a random suffix. Choose a region close to the users and where the required GPU family is actually available.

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

The bootstrap script enables required APIs, creates a private bucket with uniform access and public-access prevention, creates a Pub/Sub topic plus separate character/video subscriptions, and creates API, speech and GPU service accounts. It grants the storage/Pub/Sub roles required by those services, Artifact Registry read access to worker VMs, and the API service account permission to sign short-lived media URLs.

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
```

Set the TTS worker's private address and token secret before deploying the API.

```bash
gcloud run deploy studiovoice-api \
  --image "$REGISTRY/api:latest" \
  --region "$GCP_REGION" \
  --service-account "studiovoice-api@$GCP_PROJECT_ID.iam.gserviceaccount.com" \
  --allow-unauthenticated \
  --set-env-vars "GOOGLE_CLOUD_PROJECT=$GCP_PROJECT_ID,FIREBASE_PROJECT_ID=$GCP_PROJECT_ID,STUDIOVOICE_GCS_BUCKET=$STUDIOVOICE_GCS_BUCKET,STUDIOVOICE_MEDIA_TOPIC=$STUDIOVOICE_MEDIA_TOPIC,STUDIOVOICE_TTS_URL=http://PRIVATE_SPEECH_WORKER_IP:8080,STUDIOVOICE_FIREBASE_API_KEY=$FIREBASE_WEB_API_KEY,STUDIOVOICE_FIREBASE_AUTH_DOMAIN=$FIREBASE_AUTH_DOMAIN,STUDIOVOICE_FIREBASE_APP_ID=$FIREBASE_WEB_APP_ID" \
  --set-secrets "STUDIOVOICE_TTS_TOKEN=studiovoice-tts-token:latest"
```

Cloud Run must allow the browser to load the sign-in page and public Firebase configuration. Protected project, media, audio-render and video-generation endpoints verify Firebase ID tokens in FastAPI; do not disable that application-level authentication. Configure Cloud Run egress/VPC connectivity so the API can reach the private speech worker. Do not expose the speech worker port to the public internet.

## 4. Run the private CPU speech worker

Run the speech image on a private CPU VM. Attach the `studiovoice-speech` service account created by bootstrap, and make the VM reachable from the Cloud Run VPC egress path using private IP only. On the VM, set `PRIVATE_IP` to its internal address and provide the speech token from Secret Manager through a protected startup script/environment file:

```bash
docker run -d --name studiovoice-speech --restart unless-stopped \
  -p "$PRIVATE_IP:8080:8080" \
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

## Firebase Authentication setup

Firebase Authentication is the login provider for the cross-device project library. In Firebase Console:

1. Add Firebase Authentication to the same Firebase project as this GCP deployment.
2. Under Authentication → Sign-in method, enable Google and Email/Password providers.
3. Add the Cloud Run domain (and any custom StudioVoice domain) to Authentication → Settings → Authorized domains.
4. Register a Firebase Web app and copy its apiKey, authDomain and appId values.
5. Set FIREBASE_PROJECT_ID to the Firebase project ID. The STUDIOVOICE_FIREBASE_* values in the Cloud Run deploy command are the Firebase web app configuration.

Example environment values before the deploy command:

```bash
export FIREBASE_WEB_API_KEY="your-firebase-web-api-key"
export FIREBASE_AUTH_DOMAIN="your-project.firebaseapp.com"
export FIREBASE_WEB_APP_ID="1:...:web:..."
```

The web API key and app ID are public Firebase application configuration, not server secrets. Firebase Admin verifies ID tokens using the Cloud Run service account's Application Default Credentials. Do not set STUDIOVOICE_AUTH_DISABLED=true in production. The same Google/email login on each device resolves to the same Firebase UID and therefore the same private GCS project prefix.

## Deploy the Wan 2.2 video worker

The first video-generation implementation uses Wan 2.2 TI2V-5B for text-to-video and image-to-video. It accepts 5, 8 or 10-second shots at 24 fps, in landscape or portrait framing. The reference pipeline requires at least 24 GB GPU memory; an NVIDIA L4 is the minimum target and a larger accelerator gives more headroom. Confirm GPU quota and zone availability before provisioning.

Attach the studiovoice-gpu service account to the GPU VM. Configure NVIDIA drivers and Container Toolkit. Mount a persistent disk at /models so the Wan checkpoint is cached between restarts. Then run:

```bash
docker run -d --name studiovoice-video-worker --restart unless-stopped \
  --gpus all --ipc=host \
  -v /mnt/disks/studiovoice-models:/models \
  -e GOOGLE_CLOUD_PROJECT="$GCP_PROJECT_ID" \
  -e STUDIOVOICE_GCS_BUCKET="$STUDIOVOICE_GCS_BUCKET" \
  -e STUDIOVOICE_VIDEO_SUBSCRIPTION="$STUDIOVOICE_VIDEO_SUBSCRIPTION" \
  -e HF_TOKEN="$HF_TOKEN" \
  "$REGISTRY/video-gpu:latest"
```

The worker consumes from the dedicated video subscription, writes progress to the durable job manifest and stores the completed MP4 under the signed-in user's project prefix. It has no public HTTP port. Do not run the character and video jobs on a smaller GPU concurrently if doing so would exhaust VRAM.

## Cross-device media and deletion

Project metadata, screenplay text, voice assignments, uploaded reference images, generated audio, generated video and uploaded media are stored in the private bucket beneath:

```
studiovoice/users/FIREBASE_UID/projects/PROJECT_ID/...
```

The Firebase UID is obtained from a verified ID token; the application does not trust a user-supplied UID. Audio and Video Library pages list media for the selected project. Playback/download links are short-lived signed Cloud Storage URLs issued only after an ownership check.

Large audio/video uploads use a GCS resumable session: FastAPI authenticates the user and creates a session for an object under that user's project path, then the browser PUTs the file directly to Cloud Storage. This avoids proxying a 500 MB audio or 2 GB video through the Cloud Run request, which has a 32 MiB HTTP/1 request size limit. The browser notifies FastAPI after the upload completes, and the server verifies object size/type before creating its media manifest. The session URI is a bearer upload credential, so keep it private and use HTTPS. The bucket CORS config is required for browser uploads.

Deleting a library item removes its media object, all object generations, attached screenplay sidecar and manifest. The bootstrap config disables object versioning and soft-delete retention to make app deletion permanent for new objects. If the bucket already contained soft-deleted objects before this setting was changed, their existing retention may still run to expiry.

## Current video scope

The Wan worker renders individual prompt-led or image-referenced clips. The full screenplay-to-storyboard planner, multi-shot timeline editor, transitions, EchoMimic talking-character animation, Telugu lip-sync and complete feature-length MP4 assembly are not yet implemented. Treat this version as scene/shot generation and review, not as a finished automated feature-film renderer.

