import io
import wave

import httpx
import pytest

from backend.app.speech.maya_http import MAYA_SAMPLE_RATE, MayaHTTP


def make_pcm(seconds: float = 0.1) -> bytes:
    # A deterministic, non-silent signed 16-bit little-endian test signal.
    sample_count = int(MAYA_SAMPLE_RATE * seconds)
    return b"".join((1000).to_bytes(2, "little", signed=True) for _ in range(sample_count))


def read_wav(data: bytes):
    with wave.open(io.BytesIO(data), "rb") as wav:
        params = wav.getparams()
        frames = wav.readframes(wav.getnframes())
    return params, frames


def test_maya_client_uses_documented_pcm_contract_and_wraps_valid_wav(monkeypatch):
    pcm = make_pcm()
    captured = {}

    def fake_post(url, json, timeout):
        captured.update({"url": url, "json": json, "timeout": timeout})
        return httpx.Response(200, content=pcm, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    client = MayaHTTP(base_url="http://127.0.0.1:8080", timeout_seconds=123)
    result = client.synthesize("The signal is back.", "en", "Siddhant")

    params, frames = read_wav(result)
    assert params.nchannels == 1
    assert params.sampwidth == 2
    assert params.framerate == MAYA_SAMPLE_RATE
    assert params.nframes == len(pcm) // 2
    assert frames == pcm
    assert captured["url"] == "http://127.0.0.1:8080/v1/audio/speech"
    assert captured["json"] == {
        "model": "maya3",
        "input": "The signal is back.",
        "language": "en",
        "voice": "Siddhant",
        "response_format": "pcm",
        "normalize": True,
    }
    assert captured["timeout"] == 123


def test_maya_client_supports_telugu_request(monkeypatch):
    captured = {}

    def fake_post(url, json, timeout):
        captured.update(json)
        return httpx.Response(200, content=make_pcm(), request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    MayaHTTP().synthesize("నమస్కారం.", "te", "Sreekar")
    assert captured["language"] == "te"
    assert captured["voice"] == "Sreekar"
    assert captured["response_format"] == "pcm"


def test_maya_client_rejects_unsupported_language_before_network_call(monkeypatch):
    def unexpected_post(*args, **kwargs):
        raise AssertionError("No network request should be made for an unsupported language")

    monkeypatch.setattr(httpx, "post", unexpected_post)
    with pytest.raises(ValueError, match="Only English"):
        MayaHTTP().synthesize("Hello", "fr", "Siddhant")


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"", "empty PCM"),
        (bytes([1]), "truncated 16-bit PCM"),
        (b"not pcm", "truncated 16-bit PCM"),
    ],
)
def test_maya_client_rejects_empty_or_truncated_pcm(monkeypatch, payload, message):
    def fake_post(url, json, timeout):
        return httpx.Response(200, content=payload, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    with pytest.raises(ValueError, match=message):
        MayaHTTP().synthesize("Hello", "en", "Siddhant")


def test_maya_client_reports_http_error_body(monkeypatch):
    def fake_post(url, json, timeout):
        return httpx.Response(503, text="model is still loading", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    with pytest.raises(RuntimeError, match="HTTP 503: model is still loading"):
        MayaHTTP().synthesize("Hello", "en", "Siddhant")


def test_maya_client_rejects_non_pcm_server_response(monkeypatch):
    def fake_post(url, json, timeout):
        return httpx.Response(
            200, content=b"not-pcm", request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    with pytest.raises(ValueError, match="truncated 16-bit PCM"):
        MayaHTTP().synthesize("Hello", "en", "Siddhant")


def test_maya_client_rejects_empty_text_before_network_call(monkeypatch):
    def unexpected_post(*args, **kwargs):
        raise AssertionError("No network request should be made for empty speech text")

    monkeypatch.setattr(httpx, "post", unexpected_post)
    with pytest.raises(ValueError, match="Speech text cannot be empty"):
        MayaHTTP().synthesize("   ", "en", "Siddhant")
