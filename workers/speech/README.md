# StudioVoice private speech worker

Build from the repository root using `workers/speech/Dockerfile`. The image installs Mithi v1 Edge on CPU and downloads the model weights into the image during build.

Run only on a private network. Set a long random `STUDIOVOICE_TTS_TOKEN` secret before starting the container; the server requires this token for both `/health` and `/v1/audio/speech` when configured. Set `STUDIOVOICE_TTS_HOST=0.0.0.0` in the container to listen on its private interface. The server refuses non-loopback binding if the token is missing.

Configure the StudioVoice API with:
- `STUDIOVOICE_TTS_URL=http://PRIVATE_WORKER_IP:8080`
- `STUDIOVOICE_TTS_TOKEN` from Secret Manager

The TTS HTTP contract returns mono signed 16-bit 24 kHz PCM. The StudioVoice API wraps it in WAV for the existing narration renderer.
