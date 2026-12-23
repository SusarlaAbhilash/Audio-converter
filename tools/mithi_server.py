#!/usr/bin/env python3
"""Local CPU-only HTTP bridge for Oomni Mithi v1 Edge.

The bridge intentionally exposes the small /health and /v1/audio/speech contract
used by StudioVoice. It binds to localhost by default and does not call a hosted
inference API. Model files must already exist locally.
"""
from __future__ import annotations

import argparse
import importlib.util
import hmac
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

MODEL_ID = "Oomni/mithi-v1-edge"
SAMPLE_RATE = 24_000
MAX_TEXT_CHARS = 3_800
VOICES = {
    "satvik": "male",
    "anirban": "male",
    "nakul": "male",
    "vasant": "male",
    "siddhant": "male",
    "charvi": "female",
    "ahana": "female",
    "vaidehi": "female",
    "malini": "female",
    "jahnavi": "female",
}


def wav_file_to_pcm16(wav_path: Path) -> bytes:
    """Read a model-produced WAV and return mono s16le PCM at 24 kHz."""
    import numpy as np
    import wave

    try:
        with wave.open(str(wav_path), "rb") as wav:
            channels = wav.getnchannels()
            sample_width = wav.getsampwidth()
            sample_rate = wav.getframerate()
            frames = wav.readframes(wav.getnframes())
    except (OSError, wave.Error) as exc:
        raise RuntimeError(f"Mithi produced an unreadable WAV file: {exc}") from exc

    if sample_rate != SAMPLE_RATE:
        raise RuntimeError(f"Mithi returned {sample_rate} Hz audio; expected {SAMPLE_RATE} Hz.")
    if channels < 1 or not frames:
        raise RuntimeError("Mithi returned an empty audio file.")
    if sample_width == 2:
        samples = np.frombuffer(frames, dtype="<i2")
    elif sample_width == 4:
        samples = (np.frombuffer(frames, dtype="<i4") >> 16).astype(np.int16)
    else:
        raise RuntimeError(f"Mithi returned unsupported {sample_width * 8}-bit WAV samples.")
    if samples.size % channels:
        raise RuntimeError("Mithi returned a WAV with inconsistent channel data.")
    samples = samples.reshape(-1, channels)
    if channels == 1:
        mono = samples[:, 0]
    else:
        mono = np.rint(samples.astype(np.float32).mean(axis=1)).clip(-32768, 32767).astype(np.int16)
    return mono.astype("<i2", copy=False).tobytes()


class MithiRuntime:
    def __init__(self, model_dir: Path, threads: int = 4):
        self.model_dir = model_dir.resolve()
        self.threads = max(1, int(threads))
        self._model: Any = None
        self._lock = threading.Lock()

    def load(self) -> None:
        required = [self.model_dir / "run.py", self.model_dir / "config.json"]
        missing = [str(path) for path in required if not path.is_file()]
        if missing:
            raise FileNotFoundError(
                "Mithi model files are missing. Run install-local-tts.bat first. Missing: "
                + ", ".join(missing)
            )

        import torch

        torch.set_num_threads(self.threads)
        os.environ.setdefault("OMP_NUM_THREADS", str(self.threads))
        # The upstream quick start loads the standalone run.py from its model folder.
        os.chdir(self.model_dir)
        sys.path.insert(0, str(self.model_dir))
        spec = importlib.util.spec_from_file_location(
            "studiovoice_mithi_edge_run", self.model_dir / "run.py"
        )
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Could not load Mithi inference code from {self.model_dir / 'run.py'}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        model_class = getattr(module, "Mithi", None)
        if model_class is None:
            raise RuntimeError("The downloaded Mithi run.py does not expose the documented Mithi class.")
        self._model = model_class(device="cpu")

    def synthesize(self, text: str, language: str, voice: str) -> bytes:
        if language not in {"en", "te"}:
            raise ValueError("Only English and Telugu synthesis are enabled.")
        if not text or not text.strip():
            raise ValueError("Speech text cannot be empty.")
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError(f"Text exceeds the {MAX_TEXT_CHARS}-character per-request limit.")
        voice_id = voice.casefold()
        if voice_id not in VOICES:
            raise ValueError(f"Unknown Mithi Edge voice '{voice}'.")

        # Mithi's runtime/model state is shared; serialize inference to keep CPU
        # memory and thread use predictable on small consumer laptops.
        with self._lock:
            if self._model is None:
                raise RuntimeError("Mithi model has not finished loading.")
            audio = self._model.synthesize(text, lang=language, voice=voice_id)
            with tempfile.TemporaryDirectory(prefix="studiovoice-") as directory:
                output_path = Path(directory) / "speech.wav"
                self._model.save(audio, str(output_path))
                if not output_path.is_file():
                    raise RuntimeError("Mithi did not create the requested WAV output.")
                return wav_file_to_pcm16(output_path)


def make_handler(runtime: MithiRuntime):
    expected_token = os.environ.get("STUDIOVOICE_TTS_TOKEN", "")
\n    class Handler(BaseHTTPRequestHandler):
        server_version = "StudioVoiceLocalTTS/1.0"

        def _authorized(self) -> bool:
            if not expected_token:
                return True
            supplied = self.headers.get("Authorization", "")
            expected = f"Bearer {expected_token}"
            return hmac.compare_digest(supplied, expected)

        def _send(self, status: int, data: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if not self._authorized():
                self._send(401, b'{"detail":"Unauthorized"}', "application/json")
                return
            if self.path.rstrip("/") != "/health":
                self._send(404, b'{"detail":"Not found"}', "application/json")
                return
            body = json.dumps({
                "ready": runtime._model is not None,
                "engine": "Mithi v1 Edge",
                "model": MODEL_ID,
                "device": "cpu",
                "sample_rate": SAMPLE_RATE,
                "languages": ["en", "te"],
                "voice_count": len(VOICES),
            }).encode("utf-8")
            self._send(200, body, "application/json")

        def do_POST(self) -> None:
            if not self._authorized():
                self._send(401, b'{"detail":"Unauthorized"}', "application/json")
                return
            if self.path.rstrip("/") != "/v1/audio/speech":
                self._send(404, b'{"detail":"Not found"}', "application/json")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 2_000_000:
                    raise ValueError("Request body is empty or too large.")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                text = payload.get("input", "")
                language = payload.get("language", "")
                voice = payload.get("voice", "")
                if payload.get("response_format", "pcm") != "pcm":
                    raise ValueError("Only raw PCM responses are supported by the local bridge.")
                pcm = runtime.synthesize(str(text), str(language), str(voice))
                self._send(200, pcm, "application/octet-stream")
            except (ValueError, json.JSONDecodeError) as exc:
                body = json.dumps({"detail": str(exc)}).encode("utf-8")
                self._send(422, body, "application/json")
            except Exception as exc:
                body = json.dumps({"detail": f"Local Mithi inference failed: {exc}"}).encode("utf-8")
                self._send(500, body, "application/json")

        def log_message(self, fmt: str, *args: Any) -> None:
            print("[StudioVoice TTS] " + fmt % args)

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, default=Path("models/mithi-v1-edge"))
    parser.add_argument("--host", default=os.environ.get("STUDIOVOICE_TTS_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()

    if args.host not in {"127.0.0.1", "localhost"} and not os.environ.get("STUDIOVOICE_TTS_TOKEN"):
        parser.error("Non-loopback TTS binding requires STUDIOVOICE_TTS_TOKEN authentication.")
    runtime = MithiRuntime(args.model_dir, threads=args.threads)
    print(f"Loading {MODEL_ID} on CPU with {runtime.threads} threads...")
    try:
        runtime.load()
    except Exception as exc:
        print(f"Could not load the local speech model: {exc}", file=sys.stderr)
        return 1

    server = ThreadingHTTPServer((args.host, args.port), make_handler(runtime))
    print(f"StudioVoice TTS service is ready at http://{args.host}:{args.port}")
    print("Device: CPU | Languages: English, Telugu | Voices: 10 | Bearer auth: " + ("enabled" if os.environ.get("STUDIOVOICE_TTS_TOKEN") else "disabled"))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping StudioVoice local TTS...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
