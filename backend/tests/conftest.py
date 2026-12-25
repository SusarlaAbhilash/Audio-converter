"""Shared test identity and in-memory media adapter for API tests."""
from __future__ import annotations

import uuid

import pytest

from backend.app.main import app
from backend.app.auth import get_current_user
from backend.app import auth
from backend.app import user_storage

TEST_USER = {
    "uid": "studiovoice-test-user",
    "email": "test@example.invalid",
    "name": "StudioVoice Test User",
    "auth_provider": "test",
}

app.dependency_overrides[get_current_user] = lambda: TEST_USER


@pytest.fixture(autouse=True)
def isolate_user_storage(monkeypatch):
    objects = {}
    manifests = {}

    def fake_upload(uid, project_id, file_obj, filename, content_type, size, media_type,
                    title="", script_text="", metadata=None):
        asset_id = uuid.uuid4().hex
        data = file_obj.read()
        record = {
            "asset_id": asset_id,
            "project_id": project_id,
            "user_id": uid,
            "media_type": media_type,
            "filename": filename,
            "title": title or filename,
            "content_type": content_type,
            "size_bytes": len(data),
            "created_at": "2026-12-23T00:00:00+00:00",
            "metadata": metadata or {},
            "has_script": bool(script_text),
        }
        objects[(uid, project_id, asset_id)] = data
        manifests[(uid, project_id, asset_id)] = record
        return record

    def fake_update_project(uid, project_id, updates):
        return {"project_id": project_id, "user_id": uid, **updates}

    def fake_find_media(uid, asset_id):
        for (stored_uid, project_id, stored_id), record in manifests.items():
            if stored_uid == uid and stored_id == asset_id:
                return project_id, record
        raise user_storage.UserStorageError("Media item was not found.")

    def fake_stream_media(uid, project_id, asset_id):
        key = (uid, project_id, asset_id)
        if key not in objects:
            raise user_storage.UserStorageError("Media item was not found.")
        return iter([objects[key]]), manifests[key]

    monkeypatch.setattr(user_storage, "upload_media", fake_upload)
    monkeypatch.setattr(user_storage, "update_project", fake_update_project)
    monkeypatch.setattr(user_storage, "find_media", fake_find_media)
    monkeypatch.setattr(user_storage, "stream_media", fake_stream_media)
    monkeypatch.setattr(user_storage, "list_media", lambda uid, pid, media_type=None: [
        record for (stored_uid, stored_pid, _), record in manifests.items()
        if stored_uid == uid and stored_pid == pid and (media_type is None or record["media_type"] == media_type)
    ])


@pytest.fixture(autouse=True)
def authenticate_test_api_requests(monkeypatch):
    """Provide a synthetic owner session to legacy API tests without weakening production auth."""
    session = {"user": TEST_USER, "csrf_hash": "test-only-csrf-hash"}
    monkeypatch.setattr(auth, "_load_session", lambda request: session)
    monkeypatch.setattr(auth, "_csrf_valid", lambda request, current_session: True)
