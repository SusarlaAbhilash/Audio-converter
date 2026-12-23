from fastapi.testclient import TestClient

import backend.app.main as main_module
from backend.app.main import app
from backend.app.media_jobs import MediaJobError

client = TestClient(app)


def test_character_design_endpoint_queues_gcp_job(monkeypatch):
    captured = {}

    def fake_submit(**kwargs):
        captured.update(kwargs)
        return {
            "job_id": "a" * 32,
            "job_type": "character_design",
            "status": "queued",
            "character": {"id": "b" * 32, "name": kwargs["name"]},
        }

    monkeypatch.setattr(main_module, "submit_character_design", fake_submit)
    response = client.post("/api/characters/design", json={
        "name": "Karthik",
        "description": "A coastal Andhra marine radio engineer in a worn navy work shirt.",
        "candidate_count": 3,
        "project_id": "last_signal",
        "owner_uid": "studiovoice-test-user",
        "visual_style": "realistic",
    })

    assert response.status_code == 202
    assert response.json()["job_id"] == "a" * 32
    assert response.json()["status_url"] == f"/api/media-jobs/{'a' * 32}"
    assert captured == {
        "name": "Karthik",
        "description": "A coastal Andhra marine radio engineer in a worn navy work shirt.",
        "candidate_count": 3,
        "project_id": "last_signal",
    }


def test_character_design_endpoint_reports_missing_gcp_configuration(monkeypatch):
    def fail_submit(**kwargs):
        raise MediaJobError("Set STUDIOVOICE_GCS_BUCKET to a private Cloud Storage bucket.")

    monkeypatch.setattr(main_module, "submit_character_design", fail_submit)
    response = client.post("/api/characters/design", json={
        "name": "Nila",
        "description": "A marine scientist with long black hair and an olive field jacket.",
    })

    assert response.status_code == 503
    assert "STUDIOVOICE_GCS_BUCKET" in response.json()["detail"]


def test_character_design_request_rejects_unsafe_project_path():
    response = client.post("/api/characters/design", json={
        "name": "Nila",
        "description": "A marine scientist with long black hair and an olive field jacket.",
        "project_id": "../outside",
    })
    assert response.status_code == 422
