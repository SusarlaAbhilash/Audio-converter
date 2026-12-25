from __future__ import annotations

from backend.app import renderer_control


def test_renderer_status_when_unconfigured(monkeypatch):
    monkeypatch.delenv("STUDIOVOICE_RENDERER_INSTANCE", raising=False)
    monkeypatch.delenv("STUDIOVOICE_RENDERER_ZONE", raising=False)

    result = renderer_control.get_renderer_status()

    assert result["configured"] is False
    assert result["status"] == "UNAVAILABLE"


def test_renderer_start_and_stop_calls_compute_api(monkeypatch):
    monkeypatch.setenv("STUDIOVOICE_RENDERER_PROJECT", "signal-trade-2026")
    monkeypatch.setenv("STUDIOVOICE_RENDERER_ZONE", "asia-south1-a")
    monkeypatch.setenv("STUDIOVOICE_RENDERER_INSTANCE", "studiovoice-renderer")
    monkeypatch.setattr(renderer_control, "_access_token", lambda: "tok-123")

    calls = []

    class FakeResp:
        def __init__(self, status_code=200, payload=None):
            self.status_code = status_code
            self._payload = payload or {}

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None):
            calls.append(("POST", url))
            return FakeResp(200, {})

        def get(self, url, headers=None):
            calls.append(("GET", url))
            return FakeResp(200, {"status": "STAGING", "machineType": "zones/asia-south1-a/machineTypes/e2-standard-4"})

    monkeypatch.setattr(renderer_control.httpx, "Client", FakeClient)

    result = renderer_control.control_renderer("start")

    assert result["configured"] is True
    assert result["status"] == "STAGING"
    assert result["machine_type"] == "e2-standard-4"
    assert result["requested_action"] == "start"
    assert calls[0][0] == "POST"
    assert calls[0][1].endswith("/instances/studiovoice-renderer/start")
    assert calls[1][0] == "GET"
