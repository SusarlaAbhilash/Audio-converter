# StudioVoice — GCP Video & Character Pipeline

Status: repository implementation and architecture reference, reconciled against the code and deployment guide on 23 December 2026. Source code is authoritative for implemented behavior; this document distinguishes implemented code from GCP resources that still require deployment and real-cloud acceptance testing.

## Product direction

StudioVoice is moving from a local-only screenplay narration tool to a GCP-hosted film-previsualization studio. Speech synthesis, original character artwork, scene generation, talking-character animation, compositing, and final MP4 export will run on GCP infrastructure. The user's laptop is only a browser client; it does not run the AI models.

The product supports two production engines: **Conventional Cinema**, currently an asset-based 2D/2.5D animatic renderer, and **AI Cinema**, which uses generated character artwork and Wan 2.2 video shots. Visual-style choices include realistic human artwork, 3D animation artwork and 2D illustration. These artwork choices do not mean that rigged 3D actors or full-body animation rigs are already implemented. Characters are fictional originals by default.

## Target GCP topology

Separate the normal web workload from GPU-heavy media generation:

- **StudioVoice API / web app:** FastAPI and the existing browser frontend on a normal Compute Engine VM or Cloud Run service.
- **Speech worker:** Mithi v1 Edge served as a private GCP-side service. The current HTTP client already supports `STUDIOVOICE_TTS_URL`; production must use a private service address and authentication, not expose the speech port publicly.
- **GPU render worker:** a private Compute Engine GPU VM. It consumes queued render jobs and hosts the image/video model runtimes. The web API must not load diffusion models into its own process.
- **Job queue:** Pub/Sub or Cloud Tasks for asynchronous character/scene/video jobs. The API returns a job ID and exposes status/progress endpoints.
- **Metadata:** Firestore Native is the current repository's database of record when `STUDIOVOICE_DATABASE_BACKEND=firestore`; it stores projects, screenplay chunks, character records, media metadata, job state, scene/shot checkpoints, leases, progress and storage counters. PostgreSQL is not the current implementation.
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

This section reflects the implementation present in the repository at the time of this review. A source-code implementation is not proof that the corresponding GCP resources have been deployed or tested in the user's project.

### Implemented in the repository

- Firebase Web Authentication supports Google and email/password flows; FastAPI verifies Firebase ID tokens and uses the verified UID for ownership checks.
- Firestore Native stores project and screenplay metadata, chunked long text, character records, media manifests, storage usage, production jobs, scene/shot checkpoints, progress events and output references.
- Private Cloud Storage stores audio, images, generated video and final MP4 bytes. Authenticated APIs check ownership before issuing short-lived signed media URLs.
- Resumable browser-to-GCS uploads, media listing, playback/download and media deletion are implemented.
- Mithi narration and voice-preview WAVs are persisted to the signed-in user's Audio Library.
- Character Lab supports uploaded references and FLUX.1 schnell candidate design generation, approval and provenance metadata.
- The storyboard planner splits a screenplay into scenes and ordered shots. Production jobs and individual shot checkpoints are persisted in Firestore and published through Pub/Sub.
- Separate Conventional Cinema and AI Cinema workers exist. Conventional Cinema renders asset-based 2D/2.5D animatic shots; AI Cinema uses Wan 2.2 TI2V-5B for individual text-to-video/image-to-video shots.
- Shot leases, worker heartbeats, bounded retries, stale-job recovery and separate assembly leases are implemented in the worker/service code.
- The shared FFmpeg assembly worker assembles completed shot clips in screenplay order, can add subtitle text and can mux an optional selected Audio Library soundtrack. It saves the final MP4 to the user's Video Library and removes temporary shot clips after final media metadata has been committed.
- The browser displays job status, progress percentage, scene/shot counts, elapsed time, estimated remaining time and storyboard/shot status. Browser polling is observational; it does not own the render job.
- GCP bootstrap and Dockerfiles exist for the API, speech worker, character worker, AI video worker and Conventional Cinema worker.

### Known product limitations

- Conventional Cinema is an image-based 2D/2.5D animatic renderer. It is not a conventional live-action generator and does not provide rigged photorealistic actors or authored full-body performances.
- AI Cinema generates short individual shots (5, 8 or 10 seconds at 24 fps) and assembles them; it is a controllable previsualization/scene-generation workflow, not a guaranteed cinema-release renderer.
- AI Cinema can now synthesize English/Telugu dialogue per screenplay shot using saved Audio Studio voice assignments and the private Mithi TTS contract. WAVs are saved as per-shot checkpoints and mixed at their timeline offsets in final assembly. This is audio synchronization/mixing, not visual mouth synchronization.
- EchoMimic speaking-character facial/body animation and validated Telugu/Indic phoneme-level lip-sync are not yet implemented as production-ready workflows. Telugu speech generation must not be confused with Telugu visual lip-sync support.
- The frontend provides production selection and progress/shot review, but a full non-destructive multi-track timeline editor and detailed manual shot-replacement workflow remain future work.
- Stronger wardrobe/pose/expression continuity and cinematic transitions, Foley, ambience and multi-track music controls remain future improvements.

### GCP deployment and verification boundary

- `deploy/gcp/bootstrap.sh` provisions supporting cloud resources (private Cloud Storage bucket, Firestore Native database when absent, Pub/Sub topic/subscriptions, Artifact Registry, service accounts and IAM grants). It does not automatically provision every VM or deploy all services.
- The API, speech worker, CPU Conventional Cinema worker and GPU workers must be built and deployed in the user's GCP project with Firebase configuration, IAM, networking, Pub/Sub subscriptions, model access, GPU quota/capacity and billing configured.
- The repository's 24 GB VM boot disk must not be treated as the Wan model disk or permanent media storage. The Wan checkpoint is larger than that boot disk; use a separate persistent model disk and bounded scratch storage. VM disk capacity is distinct from GPU VRAM.
- GitHub Actions tests Python compilation, backend tests with cloud/model dependencies mocked, frontend JavaScript syntax and deployment shell syntax. They do not execute real FLUX/Wan inference, provision the user's GCP resources or verify real cross-device access, VM restart recovery, object deletion or GPU output quality.
- AI Cinema now validates CUDA availability and minimum GPU memory before starting the worker, verifies that the persistent model volume has sufficient free space before Wan weights are downloaded, uses stable per-shot seeds, adds saved character-bible context to shot prompts, synthesizes per-shot English/Telugu dialogue where voice assignments are valid, and places dialogue WAVs into the final audio timeline. CI establishes code-level contracts only. Real Wan inference, TTS connectivity, GPU memory/disk use, Telugu speech quality, dialogue/video sync and generated-shot continuity still require a separately authorized private-GPU acceptance run.



## Conventional Cinema — spatial audio delivery

The shared movie assembler builds a six-channel 48 kHz PCM surround master and a two-channel 48 kHz PCM stereo fold-down from user-owned Audio Library cues. It then muxes two switchable AC-3 tracks into MP4: 5.1 at 640 kbps (default), and stereo 2.0 at 224 kbps. A final FFprobe acceptance check rejects the output unless exactly two AC-3 tracks with six/two channels, 48 kHz and the configured bitrates are present.

Sound cues can be mono point sources with a fixed or moving horizontal azimuth, diffuse ambience routed to both surround channels, or stereo beds preserved in front left/right. API requests contain media asset IDs only; the service resolves those IDs against the authenticated user's current project and stores trusted GCS object references in the production job. The worker never accepts a client-supplied arbitrary file path or GCS URI.

The renderer uses FFmpeg and NumPy on the Conventional Cinema CPU worker. It does not need FLUX, Wan or GPU resources. Dialogue, Foley, music and environmental recordings must be supplied as appropriately licensed Audio Library files. The renderer positions/mixes these sources; it does not synthesize real-world recordings.

Standard 5.1 has no height channel. The rain preset creates a diffuse horizontal surround bed, not true overhead sound. True overhead placement needs an Atmos/height-channel format (for example 5.1.2) or a binaural rendering path. The dual AC-3 MP4 is not Dolby-certified, and the stereo AC-3 bitrate is 224 kbps because 244 kbps is not a supported standard encoder rate.

Code-level verification covers mono/stereo cue decoding, rear/left/right panning, left-to-right movement, six/two-channel PCM masters and an MP4 with the two expected AC-3 tracks. Real-cloud deployment and listening acceptance on a calibrated 5.1 speaker system remain required before claiming production-quality surround sound.


## Conventional Cinema 3D character-animation worker

The Conventional Cinema production API now accepts a character_model_assets map. Each entry binds a saved 3D project character name to a project-owned model media ID. Uploads use the existing authenticated resumable Cloud Storage endpoint, accept GLB/glTF/FBX only, and are limited to 500 MiB. The API resolves each media ID for the authenticated UID/project and stores trusted GCS URIs in the durable job; the worker never accepts arbitrary client paths.

For visual_style=3d, the Conventional worker uses:
- Blender background mode and Cycles CPU to render a 24 fps shot image sequence.
- Procedural rigged human base actors when no model is assigned.
- User-uploaded rigged GLB/glTF/FBX models, matching embedded actions or conservative humanoid bone-name retargeting.
- Rule-based acting templates (idle/talk/walk/run/sit/point/turn/laugh/cry/anger/fight).
- Grapheme-timed mouth poses for generated procedural actors, based on English/Telugu text.
- Generated scene sets, camera push/pull and depth-of-field, key/fill/rim lights, selected vehicle/rain/fire cues, and optional user background plates.
- FFmpeg H.264 shot encoding and the existing durable checkpoint/final assembly flow.

The worker image now installs Blender in addition to FFmpeg. Cycles CPU is selected for CPU-only compatibility; the renderer does not assume a GPU. CPU rendering is materially slower than a properly provisioned GPU render farm, so the small general-purpose VM is only appropriate for short validation jobs. A larger CPU VM with adequate RAM and scratch disk is recommended for sustained use.

Current quality gates: the procedural actor is stylized, not a photorealistic digital human. Its mouth poses are estimated from English/Telugu graphemes spread over each line's shot duration; this is not phoneme-aligned to the generated speech waveform. Imported model action playback and bone-name retargeting depend on the source rig and clip quality. Full facial blend-shape performance, accurate acoustic lip-sync, authored choreography, physical contact, cloth/hair dynamics, crowd simulation and a professional asset/lighting library are not claimed as implemented. CI now also runs a low-resolution three-frame Blender Cycles CPU smoke render. A complete 5–10-second shot, imported-model render and GCP resource sizing must still be acceptance-tested on the deployed worker.


## AI Cinema Engine — source implementation update

The movie-creation panel now presents two explicit choices: Conventional Cinema and AI Cinema Engine. Conventional Cinema remains the default. The selected engine maps to the existing `engine=conventional|ai` API contract; it is persisted on the job and routed to separate Pub/Sub worker handling.

For AI Cinema, the worker now:
- uses a stable per-job/scene/shot seed so retries use the same seed;
- builds Wan prompts with scene heading, shot direction, performance cues, screenplay dialogue and up to four relevant saved character-bible profiles;
- chooses the approved speaker image first, then a matching character reference, then the scene/project fallback image;
- checks CUDA and the configured minimum VRAM in decimal GB (24 GB minimum) before downloading model files;
- checks persistent model-volume free space (42 GB by default) before downloading the approximately 34.2 GB Wan checkpoint;
- stores the model and Hugging Face cache under `/work/models` by default, which must be a persistent mounted volume;
- resolves English/Telugu Mithi voice IDs from the project's Audio Studio assignments and synthesizes each dialogue/narration shot through the private TTS URL;
- stores generated dialogue WAVs as durable shot artifacts and mixes them at their screenplay timeline offsets during final assembly;
- uses dialogue/narration timing for subtitle cues.

These features do not provide visual lip-sync: generated Wan footage may not show mouth movement matching the spoken WAV. EchoMimic V3 / an alternative audio-driven animation backend and real Telugu speech-to-face validation remain future, separately tested functionality. AI video inference itself is not executed by CI; it requires the private GPU runtime, model files, TTS connectivity and authorized acceptance testing.
