"""HTTP client for the locally hosted Maya 2 Native inference server."""
from __future__ import annotations
import io
import os
import wave
from dataclasses import dataclass
import httpx


@dataclass
class MayaHTTP:
    base_url: str = os.environ.get("STUDIOVOICE_TTS_URL", "http://127.0.0.1:8080")
    timeout_seconds: float = float(os.environ.get("STUDIOVOICE_TTS_TIMEOUT", "600"))

    def health(self) -> dict:
        try:
            response = httpx.get(f"{self.base_url.rstrip('/')}/health", timeout=5)
            response.raise_for_status()
            return {"available": True, "details": response.json() if response.headers.get("content-type", "").startswith("application/json") else response.text}
        except Exception as exc:
            return {"available": False, "error": str(exc), "base_url": self.base_url}

    def synthesize(self, text: str, language: str, voice: str) -> bytes:
        if language not in {"en", "te"}:
            raise ValueError("Only English (en) and Telugu (te) are enabled in this StudioVoice build.")
        payload = {"model": "maya3", "input": text, "language": language, "voice": voice, "response_format": "wav", "normalize": True}
        try:
            response = httpx.post(f"{self.base_url.rstrip('/')}/v1/audio/speech", json=payload, timeout=self.timeout_seconds)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(f"Maya TTS server returned HTTP {exc.response.status_code}: {exc.response.text[:500]}") from exc
        except httpx.RequestError as exc:
            raise RuntimeError(f"Cannot reach local Maya TTS server at {self.base_url}. Start the model server first. Details: {exc}") from exc
        _validate_wav(response.content)
        return response.content


def _validate_wav(data: bytes) -> tuple[int, int, int]:
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            if wav.getnchannels() != 1:
                raise ValueError("TTS server must return mono WAV audio")
            if wav.getframerate() <= 0 or wav.getsampwidth() not in (2, 4):
                raise ValueError("TTS server returned an unsupported WAV format")
            if wav.getnframes() <= 0:
                raise ValueError("TTS server returned empty audio")
            return wav.getframerate(), wav.getsampwidth(), wav.getnchannels()
    except wave.Error as exc:
        raise ValueError("TTS server did not return a valid WAV file") from exc
