"""HTTP client for the locally hosted Maya 2 Native inference server."""
from __future__ import annotations

import io
import os
import wave
from dataclasses import dataclass

import httpx

# Maya documents PCM output as signed 16-bit little-endian, mono, 24 kHz.
# The server's WAV mode is streamed and may use unknown RIFF size fields, so
# StudioVoice requests PCM and wraps the complete response in a standards-
# compliant WAV container after HTTP has buffered the response.
MAYA_SAMPLE_RATE = 24_000
MAYA_CHANNELS = 1
MAYA_SAMPLE_WIDTH = 2


@dataclass
class MayaHTTP:
    base_url: str = os.environ.get("STUDIOVOICE_TTS_URL", "http://127.0.0.1:8080")
    timeout_seconds: float = float(os.environ.get("STUDIOVOICE_TTS_TIMEOUT", "600"))

    def health(self) -> dict:
        try:
            response = httpx.get(f"{self.base_url.rstrip('/')}/health", timeout=5)
            response.raise_for_status()
            return {
                "available": True,
                "details": response.json()
                if response.headers.get("content-type", "").startswith("application/json")
                else response.text,
            }
        except Exception as exc:
            return {"available": False, "error": str(exc), "base_url": self.base_url}

    def synthesize(self, text: str, language: str, voice: str) -> bytes:
        if language not in {"en", "te"}:
            raise ValueError("Only English (en) and Telugu (te) are enabled in this StudioVoice build.")
        if not text or not text.strip():
            raise ValueError("Speech text cannot be empty.")
        if not voice or not voice.strip():
            raise ValueError("A Maya voice must be selected.")

        payload = {
            "model": "maya3",
            "input": text,
            "language": language,
            "voice": voice,
            "response_format": "pcm",
            "normalize": True,
        }
        try:
            response = httpx.post(
                f"{self.base_url.rstrip('/')}/v1/audio/speech",
                json=payload,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            body = exc.response.text[:500]
            raise RuntimeError(
                f"Maya TTS server returned HTTP {exc.response.status_code}: {body}"
            ) from exc
        except httpx.RequestError as exc:
            raise RuntimeError(
                f"Cannot reach local Maya TTS server at {self.base_url}. "
                f"Start the model server first. Details: {exc}"
            ) from exc

        return _pcm_to_wav(response.content)


def _pcm_to_wav(data: bytes) -> bytes:
    """Wrap Maya's raw mono s16le PCM response in a finite, valid WAV file."""
    if not data:
        raise ValueError("Maya TTS server returned empty PCM audio.")
    if len(data) % MAYA_SAMPLE_WIDTH:
        raise ValueError("Maya TTS server returned truncated 16-bit PCM audio.")

    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(MAYA_CHANNELS)
        wav.setsampwidth(MAYA_SAMPLE_WIDTH)
        wav.setframerate(MAYA_SAMPLE_RATE)
        wav.writeframes(data)

    result = output.getvalue()
    _validate_wav(result)
    return result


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
