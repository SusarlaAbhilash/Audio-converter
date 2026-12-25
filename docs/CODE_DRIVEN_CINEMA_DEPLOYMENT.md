# Code-Driven Cinema Engine — deployment and acceptance checklist

This feature adds an optional **Gemini AI Director** to the existing Conventional Cinema 3D path. It does not replace the existing job queue, headless Blender renderer, speech/TTS worker, spatial audio mixer, subtitle muxer or final FFmpeg assembler.

## Deploy both application components

Deploy the branch `feature/code-driven-cinema-engine` as a coordinated API + Conventional worker release.

1. Build and deploy the API image from the repository's existing API Dockerfile so the new authenticated Gemini-key settings endpoints, `director_mode` request field and UI assets are present.
2. Build and deploy `workers/conventional/Dockerfile` so the worker contains `backend/app/cinema_director.py` and the updated Blender scene compiler.
3. Keep the existing Firestore database backend enabled. The API and Conventional worker service accounts need the Firestore access already required by StudioVoice jobs and private settings. The worker also needs outbound HTTPS access to `generativelanguage.googleapis.com`.
4. Keep the existing private Cloud Storage, Pub/Sub topic/subscription and renderer setup. This feature does not create GCP resources or require a GPU.
5. Optional environment variable on API and worker: `STUDIOVOICE_DIRECTOR_MODEL=gemini-3.8-flash`. The code default is the same. Use a currently available model supported by the Google Gemini Developer API if your account's model access differs.

Do not deploy only the API or only the worker. The browser submits the new `director_mode` field, the API persists it, and the Conventional worker executes the AI-directed rendering path.

## Configure the AI Director

1. Obtain a Google Gemini Developer API key for a project with access to the selected model.
2. Sign in to StudioVoice.
3. In the settings panel, enter the key under **Gemini AI Director API key** and save it. The browser clears the input after the save and does not retain the credential in page state.
4. The key is stored in the signed-in owner's private Firestore settings document. Settings GET returns only whether a key is configured and the selected model; the key is not returned to the browser or copied into production job records.
5. Click **Test connection**. The authenticated API retrieves the saved key server-side and sends a one-shot structured shot-planning request through the same Gemini path used by production. The response reports only connection status, provider and model. It does not return the key.
6. Select **Conventional Cinema → 3D → AI Director · Gemini reasoning** only after the connection test succeeds.

Select **Rule-based direction** to render with the existing non-AI direction path without making Gemini calls.

## First acceptance test

Use a short screenplay with two scenes, two or three shots per scene, and dialogue in the language already configured in Audio Studio. Begin with:

- 720p, 24 FPS, 16:9, H.264.
- Stereo AAC for the first playback check, or Dual AC-3 after confirming the output device supports it.
- A short total duration (roughly 30–60 seconds).
- At least one saved character description; use an owner-uploaded, compatible rigged GLB/glTF/FBX model where character realism matters.

Confirm all of the following before testing a longer production:

- AI Director planning stage appears, then the job proceeds to rendering.
- Each scene's shot documents contain a validated `director` plan and `director_generated_at`.
- Retries reuse persisted shot plans rather than making unnecessary repeat model calls.
- Camera shot size, angle, movement and lens affect the Blender camera.
- Lighting mood affects key/fill/rim and world lighting.
- Supported practical props are visible when specified.
- Existing dialogue TTS, uploaded audio cues, music/ambience, subtitle tracks and final audio/video assembly still work.
- The completed movie can be played and downloaded from the existing Video Library.

## Current boundaries — read before production

- The model generates **structured creative instructions**, not executable Python. The compiler accepts only bounded, allow-listed fields; it never executes model-generated code.
- The first director/compiler integration changes shot planning, camera work, lighting, a small set of procedural props and continuity notes.
- The current procedural actor is stylized, not a photorealistic digital human. High realism requires suitable reusable rigged 3D characters, facial rigs, hair, clothing, textures, props, environments and animation assets.
- Existing procedural mouth movement remains approximate grapheme-timed animation, not phoneme-aligned lip-sync. Verify dialogue sync in the acceptance test.
- The director currently plans scene shots in groups of up to eight. This reduces requests but Gemini quota, latency and API cost still depend on scene count, number of shots and model usage.
- A ten-minute 24 FPS movie contains 14,400 frames. CPU-only rendering is supported, but render time may be substantial. Benchmark a short sequence at the desired quality before a longer or higher-resolution production.
- This branch adds no local GPU dependency and does not provision or start GCP compute resources.

