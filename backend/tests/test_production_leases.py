from datetime import datetime, timedelta, timezone

from backend.app import project_database


class Snapshot:
    def __init__(self, ref):
        self.exists = ref.data is not None
        self._ref = ref

    def to_dict(self):
        return dict(self._ref.data or {})


class Ref:
    def __init__(self, data=None):
        self.data = dict(data or {})
        self.children = {}

    def get(self, transaction=None):
        return Snapshot(self)

    def update(self, values):
        if self.data is None:
            self.data = {}
        self.data.update(values)

    def collection(self, name):
        return self.children.setdefault(name, Collection())


class Collection:
    def __init__(self):
        self.refs = {}

    def document(self, doc_id):
        return self.refs.setdefault(doc_id, Ref())


class Transaction:
    def update(self, ref, values):
        ref.update(values)


class Firestore:
    def transaction(self):
        return Transaction()

    @staticmethod
    def transactional(function):
        return function


def test_complete_shot_checkpoint_updates_counters_once(monkeypatch):
    now = datetime.now(timezone.utc).isoformat()
    job = Ref({
        "job_id": "job-checkpoint",
        "status": "processing",
        "created_at": now,
        "started_at": now,
        "shots_total": 2,
        "shots_completed": 0,
        "scenes_total": 1,
        "scenes_completed": 0,
        "remaining_seconds": 90,
    })
    scene = job.collection("scenes").document("scene-0001")
    scene.update({
        "scene_id": "scene-0001",
        "shot_count": 2,
        "shots_completed": 0,
        "next_shot_index": 1,
        "status": "processing",
    })
    shot = Ref({
        "shot_id": "scene-0001-shot-0001",
        "shot_index": 1,
        "status": "processing",
        "lease_owner": "worker-one",
    })

    monkeypatch.setattr(project_database, "client", lambda: Firestore())
    monkeypatch.setattr(project_database, "job_ref", lambda job_id: job)
    monkeypatch.setattr(project_database, "_shot_ref", lambda *args: shot)
    monkeypatch.setattr(project_database, "_append_job_event", lambda *args: None)

    result = project_database.complete_shot_checkpoint(
        "job-checkpoint", "scene-0001", "scene-0001-shot-0001",
        "gs://bucket/temp/shot.mp4", 34.5, 1024, worker_id="worker-one",
    )
    assert result["newly_completed"] is True
    assert result["job"]["shots_completed"] == 1
    assert job.data["shots_completed"] == 1
    assert scene.data["shots_completed"] == 1
    assert scene.data["next_shot_index"] == 2
    assert shot.data["status"] == "completed"

    duplicate = project_database.complete_shot_checkpoint(
        "job-checkpoint", "scene-0001", "scene-0001-shot-0001",
        "gs://bucket/temp/duplicate.mp4", 50, 2048, worker_id="worker-one",
    )
    assert duplicate["newly_completed"] is False
    assert job.data["shots_completed"] == 1
    assert scene.data["next_shot_index"] == 2
    assert shot.data["output_uri"] == "gs://bucket/temp/shot.mp4"


def test_old_worker_cannot_commit_after_lease_was_taken_over(monkeypatch):
    now = datetime.now(timezone.utc).isoformat()
    job = Ref({
        "job_id": "job-lease-owner",
        "status": "processing",
        "created_at": now,
        "started_at": now,
        "shots_total": 1,
        "shots_completed": 0,
        "scenes_total": 1,
        "scenes_completed": 0,
    })
    scene = job.collection("scenes").document("scene-0001")
    scene.update({
        "shot_count": 1, "shots_completed": 0, "next_shot_index": 1,
    })
    shot = Ref({"status": "processing", "shot_index": 1, "lease_owner": "worker-new"})

    monkeypatch.setattr(project_database, "client", lambda: Firestore())
    monkeypatch.setattr(project_database, "job_ref", lambda job_id: job)
    monkeypatch.setattr(project_database, "_shot_ref", lambda *args: shot)
    monkeypatch.setattr(project_database, "_append_job_event", lambda *args: None)

    result = project_database.complete_shot_checkpoint(
        "job-lease-owner", "scene-0001", "scene-0001-shot-0001",
        "gs://bucket/stale.mp4", 20, 512, worker_id="worker-old",
    )

    assert result["lease_lost"] is True
    assert shot.data["status"] == "processing"
    assert shot.data["lease_owner"] == "worker-new"
    assert job.data["shots_completed"] == 0


def test_assembly_lease_blocks_duplicate_and_allows_expired_takeover(monkeypatch):
    job = Ref({"job_id": "job-assembly", "status": "processing"})
    monkeypatch.setattr(project_database, "client", lambda: Firestore())
    monkeypatch.setattr(project_database, "job_ref", lambda job_id: job)

    assert project_database.claim_assembly("job-assembly", "worker-one") == "claimed"
    assert project_database.claim_assembly("job-assembly", "worker-two") == "busy"
    assert project_database.renew_assembly_lease("job-assembly", "worker-one") is True
    assert project_database.renew_assembly_lease("job-assembly", "worker-two") is False

    job.data["assembly_lease_expires_at"] = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
    ).isoformat()
    assert project_database.claim_assembly("job-assembly", "worker-two") == "claimed"
    assert job.data["assembly_owner"] == "worker-two"
