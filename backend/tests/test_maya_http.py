import io
import wave
import numpy as np
import httpx
import pytest

from backend.app.speech.maya_http import MayaHTTP


def make_wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(np.zeros(2400, dtype=np.int16).tobytes())
    return buffer.getvalue()


def test_maya_client_uses_documented_http_speech_contract(monkeypatch):
    expected_wav = make_wav()
    captured = {}

    def fake_post(url, json, timeout):
        captured.update({"url": url, "json": json, "timeout": timeout})
        return httpx.Response(200, content=expected_wav, request=httpx.Request('POST', url))

    monkeypatch.setattr(httpx, "post", fake_post)
    client = MayaHTTP(base_url="http://127.0.0.1:8080", timeout_seconds=123)
    result = client.synthesize("The signal is back.", "en", "Siddhant")

    assert result == expected_wav
    assert captured["url"] == "http://127.0.0.1:8080/v1/audio/speech"
    assert captured["json"] == {
        "model": "maya3",
        "input": "The signal is back.",
        "language": "en",
        "voice": "Siddhant",
        "response_format": "wav",
        "normalize": True,
    }
    assert captured["timeout"] == 123


def test_maya_client_rejects_unsupported_language_before_network_call(monkeypatch):
    def unexpected_post(*args, **kwargs):
        raise AssertionError("No network request should be made for an unsupported language")

    monkeypatch.setattr(httpx, "post", unexpected_post)
    client = MayaHTTP()
    with pytest.raises(ValueError, match="Only English"):
        client.synthesize("Hello", "fr", "Siddhant")


def test_maya_client_rejects_non_wav_server_response(monkeypatch):
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *args, **kwargs: httpx.Response(200, content=b"not-a-wav", request=httpx.Request("POST", "http://127.0.0.1:8080/v1/audio/speech")),
    )
    client = MayaHTTP()
    with pytest.raises(ValueError, match="valid WAV"):
        client.synthesize("Hello", "en", "Siddhant")
