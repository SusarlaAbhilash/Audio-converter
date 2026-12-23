"""Firestore database of record for StudioVoice projects, jobs, scenes and assets.

Binary media remains in private Cloud Storage; all queryable metadata and workflow
state is persisted in Firestore. Set STUDIOVOICE_DATABASE_BACKEND=firestore in GCP.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

_COLLECTION = "studiovoiceUsers"
_JOBS = "studiovoiceJobs"


class DatabaseError(RuntimeError):
    pass


def enabled() -> bool:
    return os.environ.get("STUDIOVOICE_DATABASE_BACKEND", "gcs").lower() == "firestore"


def client():
    try:
        from google.cloud import firestore
        project = os.environ.get("FIREBASE_PROJECT_ID") or os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT_ID")
        return firestore.Client(project=project)
    except Exception as exc:
        raise DatabaseError(f"Firestore database is unavailable: {exc}") from exc


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _uid(uid: str) -> str:
    value = str(uid or "")
    if not value or len(value) > 128 or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in value):
        raise DatabaseError("Invalid Firebase user ID.")
    return value


def _id(value: str, label: str = "ID") -> str:
    value = str(value or "")
    if not value or len(value) > 128 or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in value):
        raise DatabaseError(f"Invalid {label}.")
    return value


def _user(uid: str):
    return client().collection(_COLLECTION).document(_uid(uid))


def project_ref(uid: str, project_id: str):
    return _user(uid).collection("projects").document(_id(project_id, "project ID"))


def create_project(document: dict[str, Any]) -> None:
    project_ref(document["user_id"], document["project_id"]).create(document)


def get_project(uid: str, project_id: str) -> dict[str, Any] | None:
    snapshot = project_ref(uid, project_id).get()
    return snapshot.to_dict() if snapshot.exists else None


def list_projects(uid: str) -> list[dict[str, Any]]:
    docs = _user(uid).collection("projects").stream()
    values = [doc.to_dict() for doc in docs]
    return sorted(values, key=lambda item: item.get("updated_at", ""), reverse=True)


def update_project(uid: str, project_id: str, values: dict[str, Any]) -> dict[str, Any]:
    ref = project_ref(uid, project_id)
    ref.update({**values, "updated_at": now()})
    snapshot = ref.get()
    return snapshot.to_dict() or {}


def delete_project(uid: str, project_id: str) -> None:
    ref = project_ref(uid, project_id)
    snapshot = ref.get()
    if not snapshot.exists:
        raise DatabaseError("Project was not found.")
    # Delete nested documents explicitly; Firestore does not cascade deletes.
    for collection_name in ("media", "characters", "uploadSessions", "renderJobs"):
        for doc in ref.collection(collection_name).stream():
            doc.reference.delete()
    ref.delete()


def media_ref(uid: str, project_id: str, asset_id: str):
    return project_ref(uid, project_id).collection("media").document(_id(asset_id, "media ID"))


def create_media(uid: str, project_id: str, record: dict[str, Any]) -> None:
    media_ref(uid, project_id, record["asset_id"]).create(record)


def get_media(uid: str, project_id: str, asset_id: str) -> dict[str, Any] | None:
    snap = media_ref(uid, project_id, asset_id).get()
    return snap.to_dict() if snap.exists else None


def list_media(uid: str, project_id: str, media_type: str | None = None) -> list[dict[str, Any]]:
    query = project_ref(uid, project_id).collection("media")
    if media_type:
        query = query.where("media_type", "==", media_type)
    result = [doc.to_dict() for doc in query.stream()]
    return sorted(result, key=lambda item: item.get("created_at", ""), reverse=True)


def delete_media(uid: str, project_id: str, asset_id: str) -> None:
    media_ref(uid, project_id, asset_id).delete()


def save_character(uid: str, project_id: str, character: dict[str, Any]) -> None:
    ref = project_ref(uid, project_id).collection("characters").document(_id(character["character_id"], "character ID"))
    ref.set({**character, "updated_at": now()})


def get_character(uid: str, project_id: str, character_id: str) -> dict[str, Any] | None:
    snap = project_ref(uid, project_id).collection("characters").document(_id(character_id, "character ID")).get()
    return snap.to_dict() if snap.exists else None


def list_characters(uid: str, project_id: str) -> list[dict[str, Any]]:
    values = [doc.to_dict() for doc in project_ref(uid, project_id).collection("characters").stream()]
    return sorted(values, key=lambda item: item.get("created_at", ""))


def delete_character(uid: str, project_id: str, character_id: str) -> None:
    project_ref(uid, project_id).collection("characters").document(_id(character_id, "character ID")).delete()


def upload_session_ref(uid: str, project_id: str, asset_id: str):
    return project_ref(uid, project_id).collection("uploadSessions").document(_id(asset_id, "upload ID"))


def save_upload_session(uid: str, project_id: str, asset_id: str, document: dict[str, Any]) -> None:
    upload_session_ref(uid, project_id, asset_id).create(document)


def get_upload_session(uid: str, project_id: str, asset_id: str) -> dict[str, Any] | None:
    snap = upload_session_ref(uid, project_id, asset_id).get()
    return snap.to_dict() if snap.exists else None


def delete_upload_session(uid: str, project_id: str, asset_id: str) -> None:
    upload_session_ref(uid, project_id, asset_id).delete()


def job_ref(job_id: str):
    return client().collection(_JOBS).document(_id(job_id, "job ID"))


def create_job(document: dict[str, Any]) -> None:
    job_ref(document["job_id"]).create(document)


def get_job(job_id: str, owner_uid: str | None = None) -> dict[str, Any] | None:
    snap = job_ref(job_id).get()
    if not snap.exists:
        return None
    document = snap.to_dict() or {}
    if owner_uid is not None and document.get("owner_uid") != owner_uid:
        return None
    return document


def update_job(job_id: str, values: dict[str, Any], owner_uid: str | None = None) -> dict[str, Any]:
    ref = job_ref(job_id)
    snap = ref.get()
    if not snap.exists:
        raise DatabaseError("Job was not found.")
    current = snap.to_dict() or {}
    if owner_uid is not None and current.get("owner_uid") != owner_uid:
        raise DatabaseError("Job was not found.")
    allowed = {
        "status", "progress", "assets", "error", "started_at", "completed_at",
        "model", "seed", "render", "current_stage", "stage_detail",
        "estimated_total_seconds", "elapsed_seconds", "remaining_seconds",
        "scenes_total", "scenes_completed", "shots_total", "shots_completed",
        "heartbeat_at", "attempt", "cancel_requested", "output_asset_id",
        "engine", "storyboard", "last_error", "queue_published_at",
    }
    unknown = set(values) - allowed
    if unknown:
        raise DatabaseError("Unsupported job update fields: " + ", ".join(sorted(unknown)))
    merged = {**values, "updated_at": now()}
    ref.update(merged)
    result = ref.get().to_dict() or {}
    _append_job_event(job_id, {
        "type": "progress",
        "status": result.get("status"),
        "progress": result.get("progress", 0),
        "stage": result.get("current_stage", ""),
        "message": result.get("stage_detail", ""),
        "created_at": now(),
    })
    return result


def _append_job_event(job_id: str, event: dict[str, Any]) -> None:
    job_ref(job_id).collection("events").document().create(event)


def list_job_events(job_id: str, owner_uid: str) -> list[dict[str, Any]]:
    job = get_job(job_id, owner_uid)
    if not job:
        return []
    return [doc.to_dict() for doc in job_ref(job_id).collection("events").order_by("created_at").stream()]


def create_scene(job_id: str, scene: dict[str, Any]) -> None:
    job_ref(job_id).collection("scenes").document(_id(scene["scene_id"], "scene ID")).create(scene)


def update_scene(job_id: str, scene_id: str, values: dict[str, Any]) -> dict[str, Any]:
    ref = job_ref(job_id).collection("scenes").document(_id(scene_id, "scene ID"))
    ref.update({**values, "updated_at": now()})
    return ref.get().to_dict() or {}


def list_scenes(job_id: str) -> list[dict[str, Any]]:
    docs = job_ref(job_id).collection("scenes").order_by("scene_index").stream()
    return [doc.to_dict() for doc in docs]


def create_shot(job_id: str, scene_id: str, shot: dict[str, Any]) -> None:
    job_ref(job_id).collection("scenes").document(scene_id).collection("shots").document(
        _id(shot["shot_id"], "shot ID")
    ).create(shot)


def update_shot(job_id: str, scene_id: str, shot_id: str, values: dict[str, Any]) -> dict[str, Any]:
    ref = job_ref(job_id).collection("scenes").document(scene_id).collection("shots").document(shot_id)
    ref.update({**values, "updated_at": now()})
    return ref.get().to_dict() or {}


def list_shots(job_id: str, scene_id: str) -> list[dict[str, Any]]:
    docs = job_ref(job_id).collection("scenes").document(scene_id).collection("shots").order_by("shot_index").stream()
    return [doc.to_dict() for doc in docs]


def list_all_shots(job_id: str) -> list[dict[str, Any]]:
    result = []
    for scene in list_scenes(job_id):
        result.extend(list_shots(job_id, scene["scene_id"]))
    return result


def record_asset_usage(uid: str, project_id: str, delta_bytes: int) -> dict[str, Any]:
    """Atomically track project storage usage and enforce configured quota."""
    db = client()
    ref = project_ref(uid, project_id)
    quota = int(os.environ.get("STUDIOVOICE_PROJECT_QUOTA_BYTES", str(20 * 1024**3)))
    @db.transactional
    def apply(transaction):
        snap = ref.get(transaction=transaction)
        if not snap.exists:
            raise DatabaseError("Project was not found.")
        doc = snap.to_dict() or {}
        used = int(doc.get("storage_bytes", 0))
        proposed = used + int(delta_bytes)
        if proposed < 0:
            proposed = 0
        if delta_bytes > 0 and proposed > quota:
            raise DatabaseError(
                f"Project storage quota exceeded ({used / 1024**3:.2f} GiB used of {quota / 1024**3:.2f} GiB). Delete old media or increase the configured quota."
            )
        transaction.update(ref, {"storage_bytes": proposed, "updated_at": now()})
        doc["storage_bytes"] = proposed
        return doc
    return apply(db.transaction())


def add_shot_usage(job_id: str, delta_bytes: int) -> None:
    job = get_job(job_id)
    if not job:
        return
    try:
        record_asset_usage(job["owner_uid"], job["project_id"], delta_bytes)
    except Exception:
        # Shot usage is a secondary counter; final media records enforce quota.
        pass


def list_jobs(owner_uid: str, project_id: str | None = None) -> list[dict[str, Any]]:
    query = client().collection(_JOBS).where("owner_uid", "==", _uid(owner_uid))
    if project_id:
        query = query.where("project_id", "==", _id(project_id, "project ID"))
    values = [doc.to_dict() for doc in query.stream()]
    values = [item for item in values if item.get("job_type") == "movie_production"]
    return sorted(values, key=lambda item: item.get("created_at", ""), reverse=True)
