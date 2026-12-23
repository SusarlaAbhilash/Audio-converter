import io
import wave

import httpx
import pytest

from backend.app.speech.maya_http import LocalTTSHTTP, TTS_SAMPLE_RATE


def make_pcm(seconds: float = 0.1) -> bytes:
    sample_count = int(TTS_SAMPLE_RATE * seconds)
    return b"".join((1000).to_bytes(2, "little", signed=True) for _ in range(sample_count))


def read_wav(data: bytes):
    with wave.open(io.BytesIO(data), "rb") as wav:
        params = wav.getparams()
        frames = wav.readframes(wav.getnframes())
    return params, frames


def test_local_client_uses_pcm_contract_and_wraps_valid_wav(monkeypatch):
    pcm = make_pcm()
    captured = {}

    def fake_post(url, json, timeout, headers=None):
        captured.update({"url": url, "json": json, "timeout": timeout, "headers": headers})
        return httpx.Response(200, content=pcm, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    client = LocalTTSHTTP(base_url="http://127.0.0.1:8080", timeout_seconds=123, auth_token="test-secret")
    result = client.synthesize("The signal is back.", "en", "Siddhant")

    params, frames = read_wav(result)
    assert params.nchannels == 1
    assert params.sampwidth == 2
    assert params.framerate == TTS_SAMPLE_RATE
    assert params.nframes == len(pcm) // 2
    assert frames == pcm
    assert captured["url"] == "http://127.0.0.1:8080/v1/audio/speech"
    assert captured["json"] == {
        "model": "mithi-edge",
        "input": "The signal is back.",
        "language": "en",
        "voice": "siddhant",
        "response_format": "pcm",
        "normalize": True,
    }
    assert captured["timeout"] == 123
    assert captured["headers"] == {"Authorization": "Bearer test-secret"}


def test_local_client_supports_telugu_request(monkeypatch):
    captured = {}

    def fake_post(url, json, timeout, headers=None):
        captured.update(json)
        return httpx.Response(200, content=make_pcm(), request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    LocalTTSHTTP().synthesize("నమస్కారం.", "te", "Vaidehi")
    assert captured["language"] == "te"
    assert captured["voice"] == "vaidehi"
    assert captured["response_format"] == "pcm"


def test_local_client_rejects_unsupported_language_before_network_call(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unexpected")))
    with pytest.raises(ValueError, match="Only English"):
        LocalTTSHTTP().synthesize("Hello", "fr", "Siddhant")


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"", "empty PCM"),
        (bytes([1]), "truncated 16-bit PCM"),
        (b"not pcm", "truncated 16-bit PCM"),
    ],
)
def test_local_client_rejects_empty_or_truncated_pcm(monkeypatch, payload, message):
    def fake_post(url, json, timeout, headers=None):
        return httpx.Response(200, content=payload, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    with pytest.raises(ValueError, match=message):
        LocalTTSHTTP().synthesize("Hello", "en", "Siddhant")


def test_local_client_reports_http_error_body(monkeypatch):
    def fake_post(url, json, timeout, headers=None):
        return httpx.Response(503, text="model is still loading", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    with pytest.raises(RuntimeError, match="HTTP 503: model is still loading"):
        LocalTTSHTTP().synthesize("Hello", "en", "Siddhant")


def test_local_client_rejects_empty_text_before_network_call(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unexpected")))
    with pytest.raises(ValueError, match="Speech text cannot be empty"):
        LocalTTSHTTP().synthesize("   ", "en", "Siddhant")
