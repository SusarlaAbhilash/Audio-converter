import pytest

import json

from backend.app import user_storage

ORIGINAL_LIST_MEDIA = user_storage.list_media


class FakeBlob:
    def __init__(self, name):
        self.name = name
        self.data = None
        self.content_type = None
        self.size = None
        self.upload_url = None
        self.generation = 1

    def create_resumable_upload_session(self, **kwargs):
        self.session_args = kwargs
        self.upload_url = "https://storage.example/upload-session-token"
        return self.upload_url

    def upload_from_string(self, value, content_type=None, if_generation_match=None):
        if isinstance(value, str):
            self.data = value.encode("utf-8")
        else:
            self.data = value
        self.content_type = content_type
        self.size = len(self.data)

    def exists(self):
        return self.data is not None

    def download_as_text(self):
        return self.data.decode("utf-8")

    def reload(self):
        return None

    def delete(self, if_generation_match=None):
        self.data = None


class FakeBucket:
    name = "studiovoice-test-bucket"

    def __init__(self):
        self.blobs = {}

    def blob(self, name):
        return self.blobs.setdefault(name, FakeBlob(name))

    def list_blobs(self, prefix="", versions=False):
        return [blob for name, blob in self.blobs.items() if name.startswith(prefix) and blob.exists()]


def test_create_resumable_upload_session_binds_user_and_origin(monkeypatch):
    bucket = FakeBucket()
    monkeypatch.setattr(user_storage, "_bucket", lambda: bucket)
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {"project_id": pid, "name": "My Studio"})

    result = user_storage.create_resumable_upload_session(
        uid="firebase-user-01",
        project_id="project01",
        filename="scene.mp4",
        content_type="video/mp4",
        size=1024 * 1024 * 10,
        media_type="video",
        title="Scene video",
        origin="https://studio.example.com",
    )

    assert result["upload_url"] == "https://storage.example/upload-session-token"
    assert result["method"] == "PUT"
    pending_path = "studiovoice/users/firebase-user-01/projects/project01/media/upload_sessions/" + result["asset_id"] + ".json"
    pending = json.loads(bucket.blobs[pending_path].download_as_text())
    assert pending["user_id"] == "firebase-user-01"
    assert pending["object_name"].endswith("/media/" + result["asset_id"] + ".mp4")
    blob = bucket.blobs[pending["object_name"]] if pending["object_name"] in bucket.blobs else None
    assert blob is not None and blob.exists() is False


def test_complete_resumable_upload_creates_media_manifest(monkeypatch):
    bucket = FakeBucket()
    monkeypatch.setattr(user_storage, "_bucket", lambda: bucket)
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {"project_id": pid, "name": "My Studio"})
    monkeypatch.setattr(user_storage, "update_project", lambda uid, pid, updates: {"project_id": pid, **updates})

    session = user_storage.create_resumable_upload_session(
        uid="firebase-user-01",
        project_id="project01",
        filename="take.wav",
        content_type="audio/wav",
        size=15,
        media_type="audio",
        title="Take 1",
        script_text="KARTHIK\nThe signal is back.",
    )
    pending_path = "studiovoice/users/firebase-user-01/projects/project01/media/upload_sessions/" + session["asset_id"] + ".json"
    pending = json.loads(bucket.blobs[pending_path].download_as_text())
    media = bucket.blob(pending["object_name"])
    media.upload_from_string(b"RIFF-audio-data", content_type="audio/wav")

    record = user_storage.complete_resumable_upload("firebase-user-01", "project01", session["asset_id"])

    assert record["asset_id"] == session["asset_id"]
    assert record["user_id"] == "firebase-user-01"
    assert record["media_type"] == "audio"
    assert record["has_script"] is True
    manifest_path = "studiovoice/users/firebase-user-01/projects/project01/media/" + session["asset_id"] + ".json"
    assert json.loads(bucket.blobs[manifest_path].download_as_text())["filename"] == "take.wav"
    assert bucket.blobs[pending_path].exists() is False
    assert bucket.blobs[record["script_object"]].download_as_text() == "KARTHIK\nThe signal is back."


def test_complete_resumable_upload_rejects_a_different_user(monkeypatch):
    bucket = FakeBucket()
    monkeypatch.setattr(user_storage, "_bucket", lambda: bucket)
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {"project_id": pid, "name": "My Studio"})

    session = user_storage.create_resumable_upload_session(
        uid="owner-uid",
        project_id="project01",
        filename="movie.mp4",
        content_type="video/mp4",
        size=20,
        media_type="video",
    )
    with pytest.raises(user_storage.UserStorageError, match="not found"):
        user_storage.complete_resumable_upload("other-uid", "project01", session["asset_id"])


def test_media_library_ignores_pending_upload_manifests(monkeypatch):
    bucket = FakeBucket()
    monkeypatch.setattr(user_storage, "_bucket", lambda: bucket)
    monkeypatch.setattr(user_storage, "list_media", ORIGINAL_LIST_MEDIA)
    bucket.blob("studiovoice/users/user1/projects/project1/media/upload_sessions/pending.json").upload_from_string(
        json.dumps({"user_id": "user1", "media_type": "video"}),
        content_type="application/json",
    )
    bucket.blob("studiovoice/users/user1/projects/project1/media/asset1.json").upload_from_string(
        json.dumps({"user_id": "user1", "media_type": "audio", "created_at": "2026"}),
        content_type="application/json",
    )

    result = user_storage.list_media("user1", "project1")

    assert len(result) == 1
    assert result[0]["media_type"] == "audio"



def test_create_resumable_upload_session_accepts_private_glb_models(monkeypatch):
    bucket = FakeBucket()
    monkeypatch.setattr(user_storage, "_bucket", lambda: bucket)
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {"project_id": pid, "name": "My Studio"})

    result = user_storage.create_resumable_upload_session(
        uid="firebase-user-01",
        project_id="project01",
        filename="original-character.glb",
        content_type="model/gltf-binary",
        size=25 * 1024 * 1024,
        media_type="model",
        title="Original 3D character",
        origin="https://studio.example.com",
    )

    assert result["method"] == "PUT"
    pending_path = (
        "studiovoice/users/firebase-user-01/projects/project01/media/upload_sessions/"
        + result["asset_id"] + ".json"
    )
    pending = json.loads(bucket.blobs[pending_path].download_as_text())
    assert pending["media_type"] == "model"
    assert pending["filename"] == "original-character.glb"
    assert pending["object_name"].endswith(".glb")
    assert pending["size_bytes"] == 25 * 1024 * 1024



@pytest.mark.parametrize(
    "filename,content_type",
    [
        ("character.glb", "model/gltf-binary"),
        ("character.gltf", "model/gltf+json"),
        ("character.fbx", "application/x-fbx"),
    ],
)
def test_create_resumable_upload_session_accepts_rigged_model_formats(
    monkeypatch, filename, content_type
):
    bucket = FakeBucket()
    monkeypatch.setattr(user_storage, "_bucket", lambda: bucket)
    monkeypatch.setattr(
        user_storage, "ensure_project",
        lambda uid, pid: {"project_id": pid, "name": "My Studio"},
    )

    result = user_storage.create_resumable_upload_session(
        uid="firebase-user-01",
        project_id="project01",
        filename=filename,
        content_type=content_type,
        size=1024 * 1024,
        media_type="model",
        title=filename,
    )

    pending_path = (
        "studiovoice/users/firebase-user-01/projects/project01/media/upload_sessions/"
        + result["asset_id"] + ".json"
    )
    pending = json.loads(bucket.blobs[pending_path].download_as_text())
    assert pending["media_type"] == "model"
    assert pending["filename"] == filename
    assert pending["content_type"] == content_type
    assert pending["object_name"].endswith("." + filename.rsplit(".", 1)[-1])
