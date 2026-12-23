# StudioVoice — Self-hosted English + Telugu screenplay narration

StudioVoice turns screenplay text into a stitched WAV narration track using a **local Maya 2 Native speech server**. Every discovered character can have a separate male/female synthetic voice, with independent English and Telugu assignments. The same character-to-voice mapping is reused for every dialogue block in the script.

## What is implemented

- FastAPI backend and responsive browser UI.
- Screenplay import from UTF-8 TXT/Markdown and DOCX, preserving Telugu Unicode.
- Screenplay parser for uppercase Latin cues, Telugu-script cues, inline `NAME: dialogue`, scene headings, voice-over cues, parentheticals and action narration.
- Manual gender selection (the app does not guess a character's gender from a name).
- 20 documented Maya 2 Native built-in voice profiles with gender filtering, language coverage labels and per-voice audio previews; voice selection is independent for English and Telugu.
- Per-character voice assignment and dialogue routing, with distinct native-trained default voices suggested to avoid giving every character the same voice.
- Voice audition buttons with optional custom sample text, so every character voice can be tested before a full render.
- English/Telugu output selection, optional action narration, configurable pauses and WAV stitching.
- Local pronunciation override dictionary stored in SQLite.
- Optional Wiktionary/Wiktextract JSONL importer for English and Telugu dictionary metadata.
- Automated parser, voice inventory, lexicon and audio-render tests.
- Windows UI/backend launcher plus Linux/WSL model-server launcher.

## Architecture

- `frontend/`: dependency-free HTML/CSS/JavaScript UI.
- `backend/`: FastAPI, screenplay parser, local lexicon, render pipeline, and Maya HTTP client.
- `start-model.sh`: installs the official Maya 2 Native inference engine and starts it locally on port 8080.
- `data/lexicon/`: small CC0 starter entries. User overrides and imported data live in `data/studiovoice.sqlite3` at runtime.
- Model weights are downloaded by Hugging Face on first run and are intentionally not committed to this repository.

## System requirements

### StudioVoice UI/API

- Windows 10/11, Linux or macOS.
- Python 3.11 (3.10–3.12 supported for the model runtime).
- About 1 GB free disk for the app and Python dependencies; model storage is additional.

### Local speech engine

The current integrated target is **Maya 2 Native** (`maya-research/maya2-native`). Its published quickstart targets Linux, Python 3.10–3.12 and NVIDIA CUDA 12.8. Its 2.5B model uses about 5 GB of BF16 weights and documented single-seat loading peaks around 9.2 GB plus CUDA context; a 12 GB or larger NVIDIA GPU is recommended. It supports English and Telugu, has 20 built-in synthetic voices and can register permitted reference voices. See the model documentation before selecting hardware:

- Model card: https://huggingface.co/maya-research/maya2-native
- Inference code: https://github.com/MayaResearch/maya2-native
- License: Apache-2.0 for model and inference code; upstream component licenses/attributions still apply.

**Important:** the UI/backend can run on a Windows laptop while the speech model runs under Ubuntu/WSL2 or on a separate Linux GPU server. The backend connects to the local model server over HTTP. No hosted TTS API or HeyGen account is used. A CPU-only machine is not a supported runtime assumption for this model.

## Run the UI and API on Windows

1. Extract this repository.
2. Install Python 3.11 or 3.12.
3. Double-click `start.bat`.
4. Open http://127.0.0.1:8000.
5. Import a `.txt`, `.md` or `.docx` screenplay (or paste text), then parse it. Choose each character's gender and assign English/Telugu voices.
6. Select the target language and click **Generate WAV** after the model server is ready.

To use a remote/private model server, set `STUDIOVOICE_TTS_URL` before starting the backend, for example:

```powershell
$env:STUDIOVOICE_TTS_URL = "http://127.0.0.1:8080"
.\start.bat
```

## Install and run Maya 2 Native under Ubuntu / WSL2

Use an NVIDIA GPU with a compatible CUDA 12.8 driver. Start Ubuntu, navigate to the project folder and run:

```bash
chmod +x start-model.sh
./start-model.sh
```

The first launch downloads the model, codec and speaker-encoder assets from their upstream repositories. It may take several gigabytes of disk space and some time. The script uses one model seat to reduce GPU memory requirements. Wait until `curl http://127.0.0.1:8080/health` returns HTTP 200.

For WSL2, `127.0.0.1:8080` is usually reachable from Windows when WSL localhost forwarding is enabled. If the model runs on another machine, set `STUDIOVOICE_TTS_URL` to that server's reachable URL. Maya's reference server does not provide authentication by default: keep it bound to localhost or protect it with a firewall, VPN and authenticated reverse proxy before exposing it to a network. Do not make an unauthenticated TTS endpoint public.

## API

- `GET /api/health` — app and model-server status.
- `POST /api/import-script` — import TXT, Markdown or DOCX screenplay files.
- `POST /api/parse` — parse screenplay text.
- `GET /api/voices?language=en|te&gender=male|female&allow_cross_language=true` — list built-in voices and optionally include cross-lingual choices.
- `POST /api/voices/preview` — generate a short WAV sample for a selected voice.
- `POST /api/render` — generate and stitch the screenplay into WAV.
- `GET /api/audio/{job_id}` — stream generated WAV.
- `GET /api/lexicon?language=en|te` — list local pronunciation overrides.
- `POST /api/lexicon` — add/update a pronunciation override.
- `DELETE /api/lexicon?term=...&language=en|te` — remove an override.

Example render body:

```json
{
  "script": "KARTHIK\\nThe signal is coming back.\\n\\nNILA\\nDon't touch that panel.",
  "language": "te",
  "assignments": {
    "KARTHIK": {"gender":"male", "voices":{"en":"Siddhant", "te":"Siddhant"}},
    "NILA": {"gender":"female", "voices":{"en":"Vaidehi", "te":"Vaidehi"}},
    "NARRATOR": {"gender":"male", "voices":{"en":"Anirban", "te":"Anirban"}}
  },
  "pause_ms": 450,
  "include_narration": true
}
```

Voices labelled `trained` have at least one hour of model training audio in that language; `cross-lingual` voices can still speak that language but may carry a different accent or pronunciation. Use the preview control to listen before choosing. The language selection controls synthesis language, **not translation**. Use your English screenplay for English output and the Telugu adaptation for Telugu output. The app currently renders one selected language per output track. Character assignments can store voices for both languages so the same cast can be rendered twice.

## Vocabulary and pronunciation

The app is not trying to store the entire internet. There is no complete, rights-cleared, finite list of English/Telugu vocabulary online. `DATA_SOURCES.md` explains the strategy: small CC0 starter list, local custom entries, and an optional Wiktionary-derived import workflow with attribution/share-alike metadata. Use the dictionary editor for character names and film-specific terminology. IPA imported from dictionary dumps is reference metadata only; Maya's documented text endpoint accepts ordinary text, not a guaranteed IPA phoneme field.

## Testing

Run from the repository root:

```bash
python -m pip install -r backend/requirements.txt
python -m pytest -q
python -m compileall -q backend
```

The test suite mocks speech server responses, verifies the Maya OpenAI-compatible request contract, checks native and cross-lingual voice labeling, and validates the audio stitching pipeline. A successful automated build does not by itself prove voice naturalness. A real audio-generation acceptance test must be performed on a supported GPU after the model downloads; listen to Telugu dialogue, English dialogue, character separation, pacing and pronunciation.

## Safety and rights

Built-in voice names refer to synthetic personas. Custom voice cloning must use recordings from speakers who have explicitly consented. Do not use it to impersonate people deceptively. Keep private scripts, uploaded voice samples and generated audio access-controlled. Review all upstream model and dataset licenses before commercial redistribution.
