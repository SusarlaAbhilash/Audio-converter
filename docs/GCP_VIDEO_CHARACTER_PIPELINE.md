# StudioVoice — GCP Video & Character Pipeline

Status: architecture decision for the next implementation milestone. This document describes the intended system; it does not claim the video renderer or GCP deployment is already implemented.

## Product direction

StudioVoice is moving from a local-only screenplay narration tool to a GCP-hosted film-previsualization studio. Speech synthesis, original character artwork, scene generation, talking-character animation, compositing, and final MP4 export will run on GCP infrastructure. The user's laptop is only a browser client; it does not run the AI models.

Visual direction is fixed: **original, realistic human characters with cinematic film styling**. The application creates new fictional characters from screenplay descriptions. Uploading a real person's portrait is not required.

## Target GCP topology

Separate the normal web workload from GPU-heavy media generation:

- **StudioVoice API / web app:** FastAPI and the existing browser frontend on a normal Compute Engine VM or Cloud Run service.
- **Speech worker:** Mithi v1 Edge served as a private GCP-side service. The current HTTP client already supports `STUDIOVOICE_TTS_URL`; production must use a private service address and authentication, not expose the speech port publicly.
- **GPU render worker:** a private Compute Engine GPU VM. It consumes queued render jobs and hosts the image/video model runtimes. The web API must not load diffusion models into its own process.
- **Job queue:** Pub/Sub or Cloud Tasks for asynchronous character/scene/video jobs. The API returns a job ID and exposes status/progress endpoints.
- **Metadata:** PostgreSQL for projects, screenplays, scene plans, character bibles, voice assignments, job state and render manifests.
- **Media storage:** Google Cloud Storage for reference images, generated character sheets, scene stills, intermediate clips, audio stems and final MP4s.
- **Secrets:** Secret Manager for service credentials and any model-hub download token. GPU worker and speech worker communicate over private networking / authenticated internal endpoints.

A single all-in-one VM can be used for an early prototype, but the API and GPU worker boundaries should remain separate so the GPU can be started for rendering and stopped when idle. GPU instances incur compute charges while running; the project must not assume GPU capacity is part of an always-free tier.

## GCP GPU target

Preferred first production target: **G4 / NVIDIA RTX PRO 6000 (96 GB GPU memory)** in an India zone where the machine type is currently listed, subject to project quota and live capacity. Google currently lists G4 in Mumbai zone `asia-south1-c` and Delhi zones `asia-south2-a` / `asia-south2-c`. Confirm actual provisioning and quota in the user's project before deployment.

Cost-conscious fallback: **G2 / NVIDIA L4 (24 GB)**. The official G2 table lists 24 GB per L4. Wan 2.2 TI2V-5B's reference single-GPU command specifies at least 24 GB VRAM, so an L4 is a tight minimum rather than the preferred headroom configuration. It should run model stages sequentially with memory offload; concurrent model loading is not the default.

References:
- https://cloud.google.com/compute/docs/gpus
- https://cloud.google.com/compute/docs/regions-zones/gpu-regions-zones

## Model stack

### 1. Original realistic character design — FLUX.1 [schnell]

Model: `black-forest-labs/FLUX.1-schnell`

Purpose:
- Generate original fictional human characters from screenplay descriptions and a structured character bible.
- Generate a canonical close-up portrait, full-body look, neutral expression sheet, and approved wardrobe variations.
- Save the chosen seed, prompt, negative prompt, reference asset IDs, and model version for reproducibility.
- Use canonical reference images when preparing later shots to reduce character identity drift.

Licence: Apache-2.0 according to the official model card. The Hugging Face model page currently requires sign-in / acceptance before downloading, so the GCP setup must support a token stored in Secret Manager. This is a model download requirement, not a hosted inference API.

Reference: https://huggingface.co/black-forest-labs/FLUX.1-schnell

### 2. Cinematic scene and shot motion — Wan 2.2 TI2V-5B

Model: `Wan-AI/Wan2.2-TI2V-5B`

Purpose:
- Generate short scene clips from a prompt or an approved scene reference image.
- Support text-to-video and image-to-video for 720p / 24 fps shots.
- Generate environment plates and visual transitions, while retaining a reference image as the starting point for shots that include a designed character.
- Render shots independently, then assemble them in screenplay order.

The upstream instructions state that the 5B single-GPU 720p pipeline can run with at least 24 GB VRAM using model offload and CPU text-encoder options. The model is listed as Apache-2.0.

Reference: https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B

### 3. Speaking-character animation — EchoMimicV3-Flash

Model: `antgroup/echomimic_v3` and its published Flash weights.

Purpose:
- Animate an approved original character portrait using the rendered dialogue audio.
- Generate facial expression, head motion and upper-body gesture where supported by the selected inference mode.
- Render one dialogue shot per character turn, then join it with the rest of the cinematic scene.

The upstream project lists Apache-2.0 and reports a 12 GB VRAM target for its Flash generation, with output support up to 768 × 768. The repository's public examples list English Wav2Vec2 and a Chinese audio encoder. **Telugu lip-sync is therefore a mandatory test gate**: use the Mithi Telugu audio samples and validate mouth timing, phoneme coverage, and visual quality before marking Telugu as supported. If the shipped audio encoder is inadequate, add a compatible Indic/Telugu audio-feature adapter or use a separate Telugu-safe lip-sync backend. Do not silently fall back to crude audio-amplitude mouth flaps.

Reference: https://github.com/antgroup/echomimic_v3

## Character creation workflow

1. Parse screenplay dialogue and scene descriptions.
2. Build a draft character bible for every speaker: role, approximate age range, facial structure, hair, build, wardrobe, personality, emotional range and continuity notes. The user can edit the bible before artwork generation.
3. Generate several original design candidates for each character.
4. Let the user approve one canonical appearance. Store the selected image, seed, prompt, model version and a stable character ID.
5. Create a face close-up, full-body view, neutral portrait and approved costume variants from the canonical look.
6. Keep character identity separate from scene-specific lighting, costume and expression so a scene can change without accidentally redesigning the character.

No celebrity or real-person likeness is generated by default. Characters are fictional originals unless the user explicitly supplies an authorized reference.

## Cinematic video workflow

1. Convert each screenplay scene into a storyboard: shot size, camera angle, lens feel, camera movement, lighting, time of day, environment, action and dialogue coverage.
2. Generate or select scene backgrounds and approved character reference frames.
3. Generate short image-to-video or text-to-video shots using Wan 2.2.
4. For dialogue close-ups, animate the approved character portrait with the actual English or Telugu WAV using EchoMimicV3 or the validated language-specific adapter.
5. Assemble shots with FFmpeg: timing, continuity, transitions, subtitles, dialogue audio, ambience, Foley and optional music.
6. Export a review MP4 and preserve separate audio/video stems so the user can revise a scene without rerendering the entire screenplay.

Target output: 16:9 MP4, H.264 video and AAC audio, with 24 fps timeline. Source AI shots may be generated at 720p/768p and upscaled/composited for the final 1080p master. Do not promise a cinema-release master from a single generative pass; this is a controllable previsualization / scene-creation workflow with iterative shot review.

## Job and data contracts to implement

- `CharacterBible`: stable character ID, editable traits, voice assignment IDs, canonical image IDs, approved costume and prompt versions.
- `CharacterDesignJob`: project ID, character ID, prompt version, candidate count, seed policy, status, progress, output image IDs and error details.
- `ScenePlan`: scene ID, location/time, shot list, shot order, dialogue segment IDs, required character IDs, camera notes and approved reference asset IDs.
- `VideoRenderJob`: project ID, scene IDs, language, target resolution, frame rate, status, progress, model versions, output IDs and render manifest.
- All render endpoints must be asynchronous. Use stable job IDs, idempotent job submission, retry limits, cancellation and clear failure states.
- Validate uploads, enforce per-file and per-project quotas, use signed GCS URLs for browser transfers, and keep the bucket private.

## Acceptance gates

- Character identity remains recognizably consistent across close-up, full-body, and multiple scene shots.
- Original character design has no copied celebrity identity or unintended real-person likeness.
- English dialogue animation is checked against the exact Mithi-generated English WAV.
- Telugu dialogue animation is checked against the exact Mithi-generated Telugu WAV; language support is not declared until this passes.
- Scene shots follow screenplay order and preserve approved character wardrobe/appearance.
- Final MP4 audio is synchronized, subtitles match the correct language/script, and export can be resumed after a failed render job.
- GPU worker is private, authenticated, observable, and can be stopped when no jobs are running.
- Test and record model name/version, GPU type, resolution, clip duration, generation time and peak VRAM for every acceptance sample.

## Current implementation status

### Implemented in the repository

- Firebase Web Authentication (Google and email/password client flows) plus Firebase Admin ID-token verification in FastAPI.
- User-scoped Cloud Storage paths derived from the verified Firebase UID and project ID.
- Project create/list/open/update/delete; screenplay text and per-character voice assignments persist with the project.
- Audio/video/image/document upload, media listing, attached screenplay text, short-lived playback/download URL issuance and server-side deletion.
- Generated Mithi WAV narration and voice previews are saved to the signed-in user's Audio Library.
- The Character Lab provides realistic, 3D and 2D choices, plus upload-reference and AI-generated character-source choices.
- FLUX.1 schnell candidate generation with prompt/seed provenance and approval of a canonical character reference in the user's project.
- Wan 2.2 TI2V-5B GPU worker for text-to-video and image-to-video, 5/8/10 second 24 fps clips in landscape or portrait.
- Completed Wan MP4s are saved as normal user-owned Video Library items.
- Separate Audio Studio, Video Studio, Audio Library and Video Library browser views.
- Short-lived signed Cloud Storage URLs are issued only after checking the signed-in user's ownership of the media.
- Dockerfiles exist for the API, private Mithi CPU speech worker, FLUX GPU character worker and Wan GPU video worker.
- GCP bootstrap creates a private bucket, Pub/Sub topic plus separate character/video subscriptions, Artifact Registry, service accounts and required IAM grants.

### Still to implement

- Screenplay-to-storyboard planning and automated shot breakdown.
- Multi-shot timeline editor, camera movement/shot controls and scene continuity tooling.
- EchoMimicV3 speaking-character facial/body animation worker.
- Tested Telugu/Indic audio-feature adapter and validated Telugu phoneme-level lip-sync.
- Wardrobe/expression/pose sheets and stronger identity continuity across multiple generated shots.
- Transitions, subtitles, ambience, Foley and music tracks.
- FFmpeg assembly of multiple shots into a screenplay-length H.264/AAC MP4.
- Production-level job cancellation/retry UI, render resumability and operational monitoring.

### Verification boundary

GitHub CI covers Python compilation, mocked backend tests, frontend JavaScript syntax and deployment shell syntax. It does **not** execute FLUX/Wan inference, download model checkpoints, create GCP resources, validate the user's IAM/network configuration, or confirm generated visual/audio quality. The code and deployment scaffolding are present, but the user's GCP project must be updated with these commits, Firebase providers/configuration, the video subscription and the video worker image before the new functions are live.

Wan video generation is implemented as an individual-shot worker and needs an end-to-end acceptance run on the provisioned GPU. This is not yet a complete screenplay-to-final-film renderer. Telugu talking-character animation remains a future validation milestone.
