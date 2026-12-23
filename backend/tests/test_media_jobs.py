import json

import pytest

from backend.app import media_jobs
from backend.app.media_jobs import MediaJobError


class FakeBlob:
    def __init__(self, name):
        self.name = name
        self.content = None
        self.content_type = None

    def upload_from_string(self, content, content_type=None, if_generation_match=None):
        self.content = content
        self.content_type = content_type

    def exists(self):
        return self.content is not None

    def download_as_text(self):
        return self.content

    def download_as_bytes(self):
        return self.content.encode("utf-8")


class FakeBucket:
    def __init__(self):
        self.blobs = {}

    def blob(self, name):
        return self.blobs.setdefault(name, FakeBlob(name))


class FakeStorage:
    def __init__(self):
        self._bucket = FakeBucket()

    def bucket(self, name):
        return self._bucket


class FakeFuture:
    def result(self, timeout=None):
        return "published"


class FakePublisher:
    def __init__(self):
        self.published = None

    def topic_path(self, project_id, topic):
        return f"projects/{project_id}/topics/{topic}"

    def publish(self, topic_path, data, **attributes):
        self.published = (topic_path, json.loads(data.decode("utf-8")), attributes)
        return FakeFuture()


def configure_gcp(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("STUDIOVOICE_GCS_BUCKET", "studiovoice-test-bucket")
    monkeypatch.setenv("STUDIOVOICE_MEDIA_TOPIC", "studiovoice-media-jobs")


def test_configuration_requires_private_bucket(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.delenv("STUDIOVOICE_GCS_BUCKET", raising=False)
    with pytest.raises(MediaJobError, match="STUDIOVOICE_GCS_BUCKET"):
        media_jobs._configuration()


def test_submit_character_design_persists_job_and_publishes_event(monkeypatch):
    configure_gcp(monkeypatch)
    storage = FakeStorage()
    publisher = FakePublisher()
    monkeypatch.setattr(media_jobs, "_storage_client", lambda: storage)
    monkeypatch.setattr(media_jobs, "_publisher", lambda: publisher)

    job = media_jobs.submit_character_design(
        name="Karthik",
        description="A marine radio engineer with short dark hair and a navy work shirt.",
        candidate_count=3,
        project_id="film_01",
    )

    assert job["status"] == "queued"
    assert job["job_type"] == "character_design"
    assert job["candidate_count"] == 3
    assert job["model"] == "black-forest-labs/FLUX.1-schnell"
    persisted = storage._bucket.blobs[f"studiovoice/jobs/{job['job_id']}.json"]
    assert json.loads(persisted.content)["character"]["name"] == "Karthik"
    topic_path, event, attributes = publisher.published
    assert topic_path == "projects/demo-project/topics/studiovoice-media-jobs"
    assert event["job_id"] == job["job_id"]
    assert event["candidate_count"] == 3
    assert attributes["job_id"] == job["job_id"]


def test_get_media_job_reads_durable_job(monkeypatch):
    configure_gcp(monkeypatch)
    storage = FakeStorage()
    job_id = "a" * 32
    document = {"job_id": job_id, "status": "queued"}
    blob = storage._bucket.blob(f"studiovoice/jobs/{job_id}.json")
    blob.upload_from_string(json.dumps(document), content_type="application/json")
    monkeypatch.setattr(media_jobs, "_storage_client", lambda: storage)

    assert media_jobs.get_media_job(job_id) == document


def test_get_media_job_rejects_invalid_id_before_cloud_access():
    with pytest.raises(MediaJobError, match="Invalid media job ID"):
        media_jobs.get_media_job("../private")


def test_approve_character_design_persists_canonical_reference(monkeypatch):
    configure_gcp(monkeypatch)
    storage = FakeStorage()
    job_id = "b" * 32
    character_id = "c" * 32
    document = {
        "job_id": job_id,
        "job_type": "character_design",
        "status": "completed",
        "project_id": "film_01",
        "model": "black-forest-labs/FLUX.1-schnell",
        "character": {"id": character_id, "name": "Nila", "description": "A marine scientist."},
        "assets": [{"uri": "gs://studiovoice-test-bucket/studiovoice/characters/film_01/nila/candidate-01.png"}],
    }
    job_blob = storage._bucket.blob(f"studiovoice/jobs/{job_id}.json")
    job_blob.upload_from_string(json.dumps(document), content_type="application/json")
    monkeypatch.setattr(media_jobs, "_storage_client", lambda: storage)

    approved = media_jobs.approve_character_design(job_id, 0)

    assert approved["character_id"] == character_id
    assert approved["canonical_image_uri"] == document["assets"][0]["uri"]
    saved = storage._bucket.blobs[
        f"studiovoice/characters/film_01/{character_id}/character.json"
    ]
    assert json.loads(saved.content)["name"] == "Nila"


def test_approve_character_design_rejects_unfinished_job(monkeypatch):
    monkeypatch.setattr(
        media_jobs,
        "get_media_job",
        lambda job_id: {"job_type": "character_design", "status": "processing"},
    )
    with pytest.raises(MediaJobError, match="completed"):
        media_jobs.approve_character_design("d" * 32, 0)
