# StudioVoice — Local English + Telugu screenplay narration

StudioVoice is a free, local-first screenplay-to-audio application. It parses a screenplay, assigns consistent synthetic voices to characters, generates English or Telugu speech on your own computer, and stitches the result into a WAV file.

The default speech engine is **Mithi v1 Edge**, a compact open model that explicitly supports CPU inference on laptops. It supports English and Telugu, has ten selectable voices (five male and five female), uses 39 MB of compressed weights (about 46 MB with tokenizer files), and is released under Apache-2.0. No cloud speech API, subscription, remote GPU or NVIDIA GPU is required. The first installation needs an internet connection to download software and model files; after that, speech generation runs locally.

## GCP cinematic video direction

The next product milestone is a GCP-hosted workflow with original realistic human character design, cinematic scene generation, talking-character animation and MP4 export. The laptop is only a browser client; AI generation is intended to run on private GCP workers.

The target model stack is FLUX.1 [schnell] for original character artwork, Wan 2.2 TI2V-5B for cinematic scene clips, and EchoMimicV3-Flash for speech-driven character animation. English and Telugu audio must each pass an actual lip-sync acceptance test before the corresponding language is marked ready.

**Important:** the current code still implements screenplay parsing, voice assignment and WAV rendering. The GCP deployment, AI character generation, scene video generation, talking-character animation and MP4 export are not implemented yet. See [the GCP video and character pipeline design](docs/GCP_VIDEO_CHARACTER_PIPELINE.md) for the target architecture, GPU topology, model references, licences and acceptance criteria.

## Features

- FastAPI backend and browser UI.
- UTF-8 TXT/Markdown and DOCX screenplay import, preserving Telugu Unicode.
- Parser for uppercase Latin cues, Telugu-script cues, inline `NAME: dialogue`, scene headings, V.O./O.S. cues, parentheticals and action narration.
- Manual character gender selection; the app does not guess gender from names.
- Ten Mithi Edge synthetic voices, with five male and five female choices.
- Each voice supports both English and Telugu; characters retain their selected voice mapping throughout the screenplay.
- Voice preview, separate voice assignment for English and Telugu, and WAV playback/download.
- Optional action narration, configurable pauses and chunked long-dialogue rendering.
- Local SQLite pronunciation overrides and optional Wiktionary/Wiktextract import tool.
- No hosted TTS account or usage charges.

## Hardware and speech model

### Local CPU model

The integrated model is **[Oomni/Mithi v1 Edge](https://huggingface.co/Oomni/mithi-v1-edge)**. The model card describes a 47.6-million-parameter model with 39 MB of quantized weights, 24 kHz mono output, ten voices and CPU inference support for laptops and devices without a GPU. Apache-2.0 licensing applies to Mithi; keep the upstream credits and review component/package licenses when redistributing.

The model is deliberately configured to use **CPU only**. Your NVIDIA GeForce MX250 is not used for speech inference, so its 2 GB of VRAM is not a blocker. CPU speed depends on your processor and available system RAM; a short scene is the first performance test. Mithi's stated limitations include flatter emotional intonation than larger models, occasional pronunciation errors for rare names and loanwords, sentence-by-sentence long-text handling, and no published human listening evaluation. Do not assume it is film-ready until you listen to your own Telugu and English outputs.

Model reference: https://huggingface.co/Oomni/mithi-v1-edge

## One-time installation on Windows

Use Python 3.11 or 3.12. Keep this repository folder on a drive with several GB of free space for Python packages and the model runtime.

1. Double-click `install-local-tts.bat`.
2. The installer creates the `.venv`, installs CPU-only PyTorch and Mithi's dependencies, downloads the English normalisation data and downloads the Mithi Edge model files into `models/mithi-v1-edge`.
3. Wait for the message that the local CPU speech engine installation completed.

The model weights are not committed to Git. They are downloaded once to your computer and ignored by Git.

## Start StudioVoice

Every time you want to generate audio:

1. Double-click **`start-local-tts.bat`**. Keep its terminal open. It loads Mithi on CPU and listens only on `127.0.0.1:8080`.
2. Double-click **`start.bat`** in a second terminal. This starts StudioVoice at `http://127.0.0.1:8000`.
3. Open the browser UI and wait for the status to say **Local speech engine ready**.
4. Import or paste your English screenplay, parse it, select each character's gender and assign voices.
5. Generate English WAV. Change the output language to Telugu, assign Telugu voices, and use your Telugu adaptation to generate Telugu WAV.

The speech server is restricted to localhost. Do not change it to listen on public interfaces or expose it to your network.

## Recommended voice assignments

| Character type | Suggested voice |
|---|---|
| Male lead | Siddhant |
| Second male character | Anirban |
| Third male character | Nakul |
| Female lead | Vaidehi |
| Second female character | Ahana |
| Narrator | Vasant or Malini, depending on chosen gender |

These are distinct voice IDs, not guarantees of particular acting styles. Listen to the voice previews and choose the cast before rendering a long script.

## Test the local engine

After both terminals are running, execute:

```powershell
.venv\Scripts\python.exe tools\smoke_test_local_tts.py
```

The test generates a short two-character scene in both languages through the actual StudioVoice API, downloads the two completed WAV files, and checks the format, duration and non-empty samples. It stores the audio under `generated/acceptance/`.

Listen to:
- `studiovoice-english-character-scene.wav`
- `studiovoice-telugu-character-scene.wav`

Then try the test screenplay pack and finally a short scene from your own screenplay. Check Telugu diction, names, punctuation, pacing, voice distinction and whether every dialogue line is present.

## Troubleshooting

- **"Cannot reach local StudioVoice TTS server":** Start `start-local-tts.bat` first and keep its terminal open. Confirm `http://127.0.0.1:8080/health` returns JSON with `"ready": true`.
- **Model files missing:** Run `install-local-tts.bat` again.
- **Out of memory / slow generation:** Close memory-heavy apps, use CPU-only mode (already the default), and render a short scene first. Mithi is small, but PyTorch and its text-processing dependencies use additional RAM.
- **Voice not found:** Choose one of the ten voices listed in the UI.
- **Name pronunciation is wrong:** Add a pronunciation override in the dictionary and rerender the scene.

## API

- `GET /api/health` — StudioVoice and local engine readiness.
- `POST /api/import-script` — import TXT, Markdown or DOCX.
- `POST /api/parse` — parse screenplay text.
- `GET /api/voices?language=en|te&gender=male|female` — list local voices.
- `POST /api/voices/preview` — create a short voice sample.
- `POST /api/render` — render and stitch the screenplay into WAV.
- `GET /api/audio/{job_id}` — retrieve generated WAV.
- `GET /api/lexicon`, `POST /api/lexicon`, `DELETE /api/lexicon` — manage local pronunciation overrides.

## Automated testing

Run from the repository root:

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m compileall -q backend tools
node --check frontend/app.js
```

The CI suite mocks actual model inference; it verifies parser logic, voice assignment, API behavior, PCM/WAV conversion and error handling. The separate local acceptance script performs real inference on your computer. Automated tests cannot assess whether a voice sounds natural or whether coastal Andhra pronunciation is correct.

## What this app does not do

- It does not translate English to Telugu or Telugu to English. Supply the screenplay in the language you want synthesized.
- It does not create custom voice clones or train a new speech model.
- It currently exports WAV, not MP3.
- Synthetic voices are not actors. The compact CPU model trades some expressive nuance for low hardware requirements.

## Licenses and privacy

Mithi Edge is published under Apache-2.0. The runtime dependencies retain their own licenses; review these before commercial redistribution. Keep scripts and generated audio private. Voice cloning is not part of this application.
