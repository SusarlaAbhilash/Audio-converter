import threading
from http.server import ThreadingHTTPServer

import httpx

from tools.mithi_server import make_handler


class FakeRuntime:
    _model = object()


def test_private_speech_service_requires_bearer_token_for_health(monkeypatch):
    monkeypatch.setenv("STUDIOVOICE_TTS_TOKEN", "secret-token")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(FakeRuntime()))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        unauthorized = httpx.get(f"{base_url}/health", timeout=3)
        authorized = httpx.get(
            f"{base_url}/health",
            headers={"Authorization": "Bearer secret-token"},
            timeout=3,
        )
        assert unauthorized.status_code == 401
        assert authorized.status_code == 200
        assert authorized.json()["ready"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
