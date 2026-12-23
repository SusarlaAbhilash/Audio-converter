from backend.app import project_database


class Snapshot:
    def __init__(self, ref):
        self.exists = ref.data is not None
        self._ref = ref

    def to_dict(self):
        return dict(self._ref.data or {})


class ChildDocument:
    def __init__(self, data):
        self.data = dict(data)
        self.reference = self

    def delete(self):
        self.data = None


class ChildCollection:
    def __init__(self, documents=None):
        self.documents = list(documents or [])

    def stream(self, transaction=None):
        return [document for document in self.documents if document.data is not None]


class Ref:
    def __init__(self, data=None):
        self.data = dict(data) if data is not None else None
        self.children = {}

    def get(self, transaction=None):
        return Snapshot(self)

    def collection(self, name):
        return self.children.setdefault(name, ChildCollection())


class Transaction:
    def update(self, ref, values):
        if ref.data is None:
            raise AssertionError("Cannot update a missing document")
        ref.data.update(values)

    def set(self, ref, values, merge=False):
        if merge and ref.data is not None:
            ref.data.update(values)
        else:
            ref.data = dict(values)

    def delete(self, ref):
        ref.data = None


class FakeFirestore:
    def transaction(self):
        return Transaction()

    @staticmethod
    def transactional(function):
        return function


def install_fake_firestore(monkeypatch, *, media_size=40):
    project = Ref({"storage_bytes": 100, "project_id": "project-1"})
    user = Ref({"storage_bytes": 240, "user_id": "user-1"})
    media = Ref({
        "asset_id": "asset-1",
        "size_bytes": media_size,
        "media_type": "video",
    })
    chunks = ChildCollection([ChildDocument({"chunk_index": 0, "text": "script"})])
    media.children["scriptChunks"] = chunks

    monkeypatch.setattr(project_database, "client", lambda: FakeFirestore())
    monkeypatch.setattr(project_database, "project_ref", lambda uid, project_id: project)
    monkeypatch.setattr(project_database, "_user", lambda uid: user)
    monkeypatch.setattr(project_database, "media_ref", lambda uid, project_id, asset_id: media)
    return project, user, media, chunks


def test_delete_media_releases_project_and_user_quota_atomically(monkeypatch):
    project, user, media, chunks = install_fake_firestore(monkeypatch)

    result = project_database.delete_media_and_release_usage(
        "user-1", "project-1", "asset-1"
    )

    assert result == {"deleted": True, "quota_bytes_released": 40}
    assert project.data["storage_bytes"] == 60
    assert user.data["storage_bytes"] == 200
    assert media.data is None
    assert chunks.stream() == []


def test_repeated_media_delete_does_not_release_quota_twice(monkeypatch):
    project, user, media, _ = install_fake_firestore(monkeypatch)

    first = project_database.delete_media_and_release_usage(
        "user-1", "project-1", "asset-1"
    )
    second = project_database.delete_media_and_release_usage(
        "user-1", "project-1", "asset-1"
    )

    assert first["deleted"] is True
    assert second == {"deleted": False, "quota_bytes_released": 0}
    assert project.data["storage_bytes"] == 60
    assert user.data["storage_bytes"] == 200
    assert media.data is None


def test_missing_media_does_not_change_storage_counters(monkeypatch):
    project, user, media, _ = install_fake_firestore(monkeypatch)
    media.data = None

    result = project_database.delete_media_and_release_usage(
        "user-1", "project-1", "asset-1"
    )

    assert result == {"deleted": False, "quota_bytes_released": 0}
    assert project.data["storage_bytes"] == 100
    assert user.data["storage_bytes"] == 240
