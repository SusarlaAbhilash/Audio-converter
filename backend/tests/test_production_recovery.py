from datetime import datetime, timedelta, timezone

from backend.app import project_database, production_service


class FakeSnapshot:
    def __init__(self, ref):
        self.ref = ref
        self.exists = ref.data is not None

    def to_dict(self):
        return dict(self.ref.data or {})


class FakeTransaction:
    def update(self, ref, values):
        ref.data.update(values)


class FakeRef:
    def __init__(self, data):
        self.data = dict(data)

    def get(self, transaction=None):
        return FakeSnapshot(self)


class FakeFirestore:
    def transaction(self):
        return FakeTransaction()

    @staticmethod
    def transactional(function):
        return function


def test_shot_claim_prevents_two_workers_from_rendering_same_shot(monkeypatch):
    ref = FakeRef({"status": "queued", "attempt_count": 0})
    monkeypatch.setattr(project_database, "client", lambda: FakeFirestore())
    monkeypatch.setattr(project_database, "job_ref", lambda job_id: FakeRef({"status": "processing", "cancel_requested": False}))
    monkeypatch.setattr(project_database, "_shot_ref", lambda *args: ref)

    first = project_database.claim_shot("job", "scene", "shot", "worker-a")
    second = project_database.claim_shot("job", "scene", "shot", "worker-b")

    assert first == "claimed"
    assert second == "busy"
    assert ref.data["lease_owner"] == "worker-a"
    assert ref.data["attempt_count"] == 1


def test_expired_shot_lease_can_be_reclaimed_after_worker_crash(monkeypatch):
    expired = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    ref = FakeRef({"status": "processing", "lease_owner": "dead-worker", "lease_expires_at": expired, "attempt_count": 1})
    monkeypatch.setattr(project_database, "client", lambda: FakeFirestore())
    monkeypatch.setattr(project_database, "job_ref", lambda job_id: FakeRef({"status": "processing", "cancel_requested": False}))
    monkeypatch.setattr(project_database, "_shot_ref", lambda *args: ref)

    result = project_database.claim_shot("job", "scene", "shot", "replacement-worker")

    assert result == "claimed"
    assert ref.data["lease_owner"] == "replacement-worker"
    assert ref.data["attempt_count"] == 2


def test_stale_production_recovery_only_requeues_old_jobs(monkeypatch):
    now = datetime.now(timezone.utc)
    stale = (now - timedelta(minutes=5)).isoformat()
    fresh = (now - timedelta(seconds=10)).isoformat()
    jobs = [
        {"job_id": "stale-job", "job_type": "movie_production", "engine": "conventional", "status": "processing", "heartbeat_at": stale},
        {"job_id": "fresh-job", "job_type": "movie_production", "engine": "conventional", "status": "processing", "heartbeat_at": fresh},
        {"job_id": "ai-job", "job_type": "movie_production", "engine": "ai", "status": "processing", "heartbeat_at": stale},
    ]
    recovered = []
    monkeypatch.setattr(project_database, "list_active_productions", lambda engine=None: jobs)
    monkeypatch.setattr(production_service, "advance_production", lambda job_id: recovered.append(job_id))

    count = production_service.recover_stale_productions("conventional", stale_after_seconds=90)

    assert count == 1
    assert recovered == ["stale-job"]
