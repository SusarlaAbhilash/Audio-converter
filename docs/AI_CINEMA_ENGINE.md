# AI Cinema Engine

## Product behavior

The movie creation workspace presents two independent options:

1. **Conventional Cinema** (default): deterministic 2D/2.5D assets or Blender Cycles 3D.
2. **AI Cinema Engine**: Wan 2.2 TI2V-5B per-shot text/image-to-video generation with saved character references, audio dialogue, subtitles and the shared multi-scene movie assembler.

Accepted movie jobs are durable server-side jobs. The browser only submits and observes them; tab close, app switching, phone backgrounding and sign-out do not cancel a job. No browser lifecycle event requests cancellation. Only the authenticated project owner can request cancellation through the explicit Cancel action. The selected value continues to use the existing `engine=conventional|ai` API contract. The job records its engine and the two worker subscriptions route work independently. The Conventional worker ignores AI jobs; the GPU video worker handles AI production shots and AI assembly.

## AI movie workflow

1. User selects AI Cinema Engine in the production panel.
2. The API validates the screenplay, visual style, soundtrack references and saved language-specific voice assignments.
3. The screenplay is converted to an ordered scene/shot storyboard. Dialogue and narration text, speaker, delivery cue, scene/shot order and global timeline start are retained.
4. Each shot is queued as a durable Pub/Sub job. Firestore stores scene/shot state, lease, progress, retries and checkpoints.
5. The GPU worker builds a cinematic prompt from visual style, scene heading, shot direction, delivery, dialogue and relevant saved character-bible descriptions. It chooses the speaking character's approved reference image first, then a matched reference, then a project fallback.
6. The seed is derived from job ID, scene ID and shot ID. A retry therefore uses the same seed rather than generating a different random seed.
7. For dialogue and narration, the worker resolves the saved English/Telugu Audio Studio voice assignment and calls the authenticated private Mithi TTS service. The returned WAV is saved as a durable per-shot Cloud Storage checkpoint before visual generation. If the shot is retried, the stored WAV is reused.
8. Wan 2.2 generates the visual clip. The worker writes a retry checkpoint to the private temporary production prefix and advances the ordered shot pointer.
9. After every shot is complete, the shared assembler saves each rendered shot MP4 as a permanent Video Library item and each generated per-shot speech WAV as an Audio Library item with screenplay text, speaker and timing metadata. It creates one timed subtitle track per selected language, adds selected music/soundtrack and per-shot speech at their timeline positions, and creates the final MP4 with AC-3 5.1 and stereo 2.0 audio tracks.
10. The final media record and permanent source assets are committed to the user's project libraries before temporary shot and dialogue checkpoints are deleted.

## Supported generation contract

- Model: `Wan-AI/Wan2.2-TI2V-5B`.
- Tasks: text-to-video and image-to-video (a character reference can be supplied as the starting image).
- Shot durations: 5, 8 or 10 seconds.
- Frame rate: 24 fps; Wan's 4n+1 frame convention is used (121, 193 or 241 frames).
- Landscape: 1280×704; portrait: 704×1280.
- Visual styles: realistic, 3D animated and 2D illustrated prompt profiles.
- Audio: Mithi English/Telugu synthesized WAV per dialogue/narration shot, plus optional project soundtrack/cues.
- Final audio: AC-3 5.1 (48 kHz, 640 kbps) and AC-3 stereo 2.0 (48 kHz, 224 kbps).
- Subtitles: English and Telugu selected by default, plus optional selection of any of India's 22 scheduled languages. Each selected language gets its own translated, switchable MP4 `mov_text` track, timed to dialogue/narration cues.
- Recovery: shot lease, stable seed, saved WAV, video checkpoint, bounded retry and stale-job recovery.

## Sarvam subtitle translation credentials

The signed-in user adds the Sarvam Translate API key in **Video Studio → Multilingual Subtitles**. The API saves it in that user's private Firestore privateSettings document. The settings API returns only whether a key is configured; it never returns the stored value. The browser clears the password field after saving and does not place the key in project data, local storage or movie-job payloads.

The trusted production worker retrieves the key directly from Firestore during final assembly and passes it to the subtitle translator in memory. The existing STUDIOVOICE_SUBTITLE_TRANSLATION_API_KEY environment variable remains a backwards-compatible fallback for local/self-hosted runs; the account-level UI key takes precedence. Firestore must be enabled for account-level key storage, as it already is for durable movie production jobs.

## GPU and storage requirements

Wan 2.2 TI2V-5B is a GPU workload. The worker fails before downloading model weights if CUDA is unavailable or the configured minimum VRAM is not met. The default minimum is 24 decimal GB; this is compared against CUDA's reported bytes using decimal GB so an advertised 24 GB accelerator is not incorrectly rejected as having less than 24 GiB.

The model repository is approximately 34.2 GB. Before its first download, the worker checks that at least 42 GB is free by default. The model and Hugging Face cache default to `/work/models`; mount a persistent volume at `/work`. This avoids filling the container layer or small boot disk and preserves the large checkpoint between worker restarts. Override `WAN_MODEL_DIR`, `HF_HOME` or `STUDIOVOICE_WAN_MIN_MODEL_DISK_GB` only when the deployment's persistent disk layout has been verified.

The repository currently has no AI GPU VM provisioned. Code/CI changes do not create infrastructure. Do not start a GPU instance or download model weights until GPU quota/capacity, billing, persistent disk and a separately authorized deployment/test window are confirmed.

## Required private service configuration

For an AI production containing dialogue or narration, the GPU worker needs:

- `STUDIOVOICE_TTS_URL`: private URL for the Mithi speech worker.
- `STUDIOVOICE_TTS_TOKEN`: bearer token for that private endpoint.
- The production job's `voice_assignments` copied from the project's Audio Studio assignments.

The API rejects an AI production before queuing if a required English/Telugu voice is missing or invalid. The GPU worker also fails clearly if the private TTS URL/token is unavailable. Do not make the speech service public.

Audio Studio's full-screenplay WAV render also uses a durable Firestore/Pub/Sub task on the private speech worker. It is independent of the browser request and supports progress, retries, worker-heartbeat recovery and explicit owner cancellation. Its completed WAV and attached screenplay text are saved in the Audio Library.

The branch does not deploy Cloud Run, change Astra Nginx/TTS, or create a GPU VM. Those are deployment tasks and remain held separately.

## What is and is not complete

Implemented in source:
- Two-choice movie engine selector, with Conventional Cinema as the default.
- AI job/shot pipeline using Wan 2.2, character references, scene/character prompt context and stable shot seeds.
- English/Telugu speech assignment validation and per-shot Mithi WAV synthesis.
- Durable Audio Studio queue job handling with manual cancellation, progress, retries and worker-heartbeat recovery.
- Permanent Video Library shot MP4s, Audio Library AI dialogue WAVs and Audio Studio screenplay WAVs with attached script text.
- Global timeline offsets, subtitle cues, 5.1/stereo dialogue mixing and shared final multi-scene MP4 assembly.
- GPU VRAM and persistent model-disk preflight checks.
- Unit tests for seeds, language selection, voice resolution, reference selection, prompt context and a 92-scene/30-character storyboard scale fixture.

Still requires acceptance testing:
- Actual Wan inference on a supported private GPU; CI intentionally does not download 34.2 GB model weights or run paid GPU inference.
- TTS service connectivity/auth and real English/Telugu audio quality after private configuration.
- Long-form visual identity/wardrobe continuity across 30 characters and 92 scenes.
- Final movie playback, dialogue levels, subtitle timing and transition quality on generated AI clips.
- Recovery under real GPU interruption and disk-pressure conditions.

Not claimed as complete:
- **Visual lip-sync**. The current AI workflow mixes generated speech into the movie timeline, but Wan TI2V-5B does not guarantee that generated mouths match the speech WAV.
- EchoMimic/audio-driven face and body animation with validated Telugu/Indic audio features. This needs a separately integrated and tested model path; Telugu TTS support is not the same as Telugu visual lip-sync.
- A full non-destructive multi-track editing timeline, manual frame-level shot replacement and professional digital-human asset library.

## Verification commands

```bash
python -m pip install -r backend/requirements.txt
python -m pytest -q
python -m compileall -q backend tools workers
node --check frontend/app.js
node --check frontend/auth.js
bash -n start-model.sh deploy/gcp/bootstrap.sh
```

The automated suite validates code contracts. It is not evidence of a completed Wan GPU render. Production readiness requires the real private GPU/TTS acceptance tests described above.


### Private TTS firewall path for the GPU worker

The asynchronous Wan worker, not only the Cloud Run API, performs per-shot TTS synthesis. When deployment is later authorized, TCP 8481 on the Astra TTS listener must allow both the Cloud Run Direct VPC egress CIDR and the dedicated AI GPU worker's exact source IP/CIDR or a narrowly scoped supported source identity/tag. Keep the explicit deny for all other callers. Do not expand the allow rule to the entire internal VPC. This is a documented deployment requirement only; this branch does not modify the firewall.
