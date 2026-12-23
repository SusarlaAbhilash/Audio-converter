from fastapi.testclient import TestClient

import backend.app.workspace as workspace
from backend.app.main import app
from backend.app import user_storage

client = TestClient(app)


def test_video_generation_queues_wan_job_for_verified_user(monkeypatch):
    captured = {}

    monkeypatch.setattr(workspace.user_storage, "ensure_project", lambda uid, pid: {
        "project_id": pid, "user_id": uid
    })

    def fake_submit(**kwargs):
        captured.update(kwargs)
        return {
            "job_id": "f" * 32,
            "job_type": "video_generation",
            "status": "queued",
        }

    monkeypatch.setattr(workspace, "submit_video_generation", fake_submit)
    response = client.post("/api/video/generate", json={
        "project_id": "project_01",
        "prompt": "A marine radio engineer walks into a dark coastal control room as an amber warning light starts flashing. Slow cinematic push-in.",
        "visual_style": "3d",
        "asset_source": "generate",
        "duration_seconds": 8,
        "orientation": "landscape",
    })

    assert response.status_code == 202, response.text
    assert response.json()["job_id"] == "f" * 32
    assert captured["owner_uid"] == "studiovoice-test-user"
    assert captured["project_id"] == "project_01"
    assert captured["visual_style"] == "3d"
    assert captured["asset_source"] == "generate"
    assert captured["duration_seconds"] == 8


def test_video_generation_rejects_missing_upload_reference(monkeypatch):
    monkeypatch.setattr(workspace.user_storage, "ensure_project", lambda uid, pid: {"project_id": pid})
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("STUDIOVOICE_GCS_BUCKET", "studiovoice-test-bucket")
    response = client.post("/api/video/generate", json={
        "project_id": "default",
        "prompt": "A boat moves through heavy rain near a dark coastal lighthouse while the camera tracks beside it.",
        "visual_style": "realistic",
        "asset_source": "upload",
    })
    assert response.status_code == 503 or response.status_code == 422
    assert "reference" in response.json()["detail"].lower() or "reference" in response.json()["detail"].lower()


def test_uploaded_audio_and_attached_screenplay_are_stored_in_project():
    response = client.post(
        "/api/projects/default/media",
        data={
            "media_type": "audio",
            "title": "Scene 4 narration",
            "script_text": "KARTHIK\nThe signal is coming back.",
        },
        files={"file": ("scene-4.wav", b"RIFF-test-audio", "audio/wav")},
    )
    assert response.status_code == 201, response.text
    record = response.json()
    assert record["media_type"] == "audio"
    assert record["filename"] == "scene-4.wav"
    assert record["has_script"] is True

    listing = client.get("/api/projects/default/media?media_type=audio")
    assert listing.status_code == 200
    assert len(listing.json()["items"]) == 1
    assert listing.json()["items"][0]["asset_id"] == record["asset_id"]


def test_signed_playback_url_is_created_only_for_verified_owner(monkeypatch):
    captured = {}

    def fake_signed(uid, project_id, asset_id, download):
        captured.update({
            "uid": uid, "project_id": project_id, "asset_id": asset_id, "download": download
        })
        return {"url": "https://storage.example/signed", "expires_in": 600}

    monkeypatch.setattr(user_storage, "signed_media_url", fake_signed)
    response = client.get("/api/projects/project_01/media/" + "a" * 32 + "/signed-url?download=true")
    assert response.status_code == 200
    assert response.json()["expires_in"] == 600
    assert captured == {
        "uid": "studiovoice-test-user",
        "project_id": "project_01",
        "asset_id": "a" * 32,
        "download": True,
    }


def test_deleting_media_calls_server_side_delete(monkeypatch):
    captured = {}
    monkeypatch.setattr(user_storage, "delete_media", lambda uid, pid, asset_id: captured.update({
        "uid": uid, "project_id": pid, "asset_id": asset_id
    }) or {"deleted": True, "asset_id": asset_id})
    response = client.delete("/api/projects/project_01/media/" + "b" * 32)
    assert response.status_code == 200
    assert response.json()["deleted"] is True
    assert captured["uid"] == "studiovoice-test-user"



def test_private_3d_model_upload_session_accepts_glb_asset(monkeypatch):
    captured = {}

    def fake_session(uid, project_id, filename, content_type, size, media_type, title, script_text, origin):
        captured.update({
            "uid": uid,
            "project_id": project_id,
            "filename": filename,
            "content_type": content_type,
            "size": size,
            "media_type": media_type,
            "title": title,
        })
        return {"asset_id": "c" * 32, "upload_url": "https://storage.example/upload", "method": "PUT"}

    monkeypatch.setattr(user_storage, "create_resumable_upload_session", fake_session)
    response = client.post("/api/projects/project_3d/media/upload-session", json={
        "filename": "ravi-character.glb",
        "content_type": "model/gltf-binary",
        "size_bytes": 2_000_000,
        "media_type": "model",
        "title": "Ravi rigged character",
    })

    assert response.status_code == 201, response.text
    assert response.json()["asset_id"] == "c" * 32
    assert captured == {
        "uid": "studiovoice-test-user",
        "project_id": "project_3d",
        "filename": "ravi-character.glb",
        "content_type": "model/gltf-binary",
        "size": 2_000_000,
        "media_type": "model",
        "title": "Ravi rigged character",
    }
