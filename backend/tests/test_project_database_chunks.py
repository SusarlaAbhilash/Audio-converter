from backend.app import project_database


class FakeDocument:
    def __init__(self, doc_id, collection):
        self.id = doc_id
        self.collection = collection
        self.data = None
        self.reference = self

    def set(self, data):
        self.data = data

    def to_dict(self):
        return self.data or {}

    def delete(self):
        self.collection.documents.pop(self.id, None)


class FakeCollection:
    def __init__(self):
        self.documents = {}

    def stream(self):
        return list(self.documents.values())

    def document(self, doc_id):
        if doc_id not in self.documents:
            self.documents[doc_id] = FakeDocument(doc_id, self)
        return self.documents[doc_id]


def test_long_text_round_trips_in_ordered_firestore_chunks():
    collection = FakeCollection()
    original = ("తెలుగు screenplay line — scene dialogue.\\n" * 5000) + ("END " * 1000)
    chunks = [original[i:i + 9000] for i in range(0, len(original), 9000)]
    project_database._replace_text_chunks(collection, chunks)
    assert project_database._read_text_chunks(collection) == original
    assert len(collection.documents) > 1
    assert all(len(doc.data["text"]) <= 9000 for doc in collection.stream())


def test_replacing_text_chunks_removes_old_tail_chunks():
    collection = FakeCollection()
    project_database._replace_text_chunks(collection, ["first", "second", "third"])
    project_database._replace_text_chunks(collection, ["updated"])
    assert project_database._read_text_chunks(collection) == "updated"
    assert len(collection.documents) == 1
