"""HTTP client for the StudioVoice Mithi v1 Edge speech service."""
from __future__ import annotations

import io
import os
import wave
from dataclasses import dataclass

import httpx

TTS_SAMPLE_RATE = 24_000
TTS_CHANNELS = 1
TTS_SAMPLE_WIDTH = 2


@dataclass
class LocalTTSHTTP:
    """Talk to the configured Mithi Edge service using a small PCM HTTP contract."""

    base_url: str = os.environ.get("STUDIOVOICE_TTS_URL", "http://127.0.0.1:8080")
    timeout_seconds: float = float(os.environ.get("STUDIOVOICE_TTS_TIMEOUT", "600"))
    auth_token: str = os.environ.get("STUDIOVOICE_TTS_TOKEN", "")

    def _headers(self) -> dict[str, str]:
        if not self.auth_token:
            return {}
        return {"Authorization": f"Bearer {self.auth_token}"}

    def health(self) -> dict:
        try:
            response = httpx.get(f"{self.base_url.rstrip('/')}/health", headers=self._headers(), timeout=5)
            response.raise_for_status()
            details = (
                response.json()
                if response.headers.get("content-type", "").startswith("application/json")
                else response.text
            )
            ready = bool(details.get("ready", True)) if isinstance(details, dict) else True
            return {"available": ready, "details": details}
        except Exception as exc:
            return {"available": False, "error": str(exc), "base_url": self.base_url}

    def synthesize(self, text: str, language: str, voice: str) -> bytes:
        if language not in {"en", "te"}:
            raise ValueError("Only English (en) and Telugu (te) are enabled in this StudioVoice build.")
        if not text or not text.strip():
            raise ValueError("Speech text cannot be empty.")
        if not voice or not voice.strip():
            raise ValueError("A local TTS voice must be selected.")

        payload = {
            "model": "mithi-edge",
            "input": text,
            "language": language,
            "voice": voice.casefold(),
            "response_format": "pcm",
            "normalize": True,
        }
        try:
            response = httpx.post(
                f"{self.base_url.rstrip('/')}/v1/audio/speech",
                json=payload,
                headers=self._headers(),
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            body = exc.response.text[:500]
            raise RuntimeError(
                f"Local TTS server returned HTTP {exc.response.status_code}: {body}"
            ) from exc
        except httpx.RequestError as exc:
            raise RuntimeError(
                f"Cannot reach the StudioVoice TTS service at {self.base_url}. "
                f"Check STUDIOVOICE_TTS_URL and the speech worker health. Details: {exc}"
            ) from exc

        return _pcm_to_wav(response.content)


def _pcm_to_wav(data: bytes) -> bytes:
    """Wrap mono signed 16-bit little-endian PCM in a conventional WAV container."""
    if not data:
        raise ValueError("Local TTS server returned empty PCM audio.")
    if len(data) % TTS_SAMPLE_WIDTH:
        raise ValueError("Local TTS server returned truncated 16-bit PCM audio.")

    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(TTS_CHANNELS)
        wav.setsampwidth(TTS_SAMPLE_WIDTH)
        wav.setframerate(TTS_SAMPLE_RATE)
        wav.writeframes(data)

    result = output.getvalue()
    _validate_wav(result)
    return result


def _validate_wav(data: bytes) -> tuple[int, int, int]:
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            if wav.getnchannels() != TTS_CHANNELS:
                raise ValueError("TTS server must return mono WAV audio")
            if wav.getframerate() <= 0 or wav.getsampwidth() not in (2, 4):
                raise ValueError("TTS server returned an unsupported WAV format")
            if wav.getnframes() <= 0:
                raise ValueError("TTS server returned empty audio")
            return wav.getframerate(), wav.getsampwidth(), wav.getnchannels()
    except wave.Error as exc:
        raise ValueError("TTS server did not return a valid WAV file") from exc


# Backward-compatible name for existing renderer integrations.
MayaHTTP = LocalTTSHTTP
