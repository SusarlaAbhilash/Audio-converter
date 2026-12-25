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
        project = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT_ID")
        return firestore.Client(project=project)
    except Exception as exc:
        raise DatabaseError(f"Firestore database is unavailable: {exc}") from exc


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _transactional(db):
    custom = getattr(db, "transactional", None)
    if callable(custom):
        return custom
    from google.cloud import firestore
    return firestore.transactional


def _uid(uid: str) -> str:
    value = str(uid or "")
    if not value or len(value) > 128 or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in value):
        raise DatabaseError("Invalid owner ID.")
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


def _subtitle_translation_secret_ref(uid: str):
    """Private account-level credential; never place this document in project/job payloads."""
    return _user(uid).collection("privateSettings").document("subtitleTranslation")


def get_subtitle_translation_api_key(uid: str) -> str | None:
    """Read the signed-in owner's Sarvam key for trusted backend/worker use only."""
    if not enabled():
        raise DatabaseError("Private API-key storage requires the Firestore backend.")
    snapshot = _subtitle_translation_secret_ref(uid).get()
    if not snapshot.exists:
        return None
    value = str((snapshot.to_dict() or {}).get("api_key") or "").strip()
    return value or None


def set_subtitle_translation_api_key(uid: str, api_key: str) -> None:
    """Store the owner's Sarvam key in a server-only Firestore subcollection."""
    if not enabled():
        raise DatabaseError("Private API-key storage requires the Firestore backend.")
    value = str(api_key or "").strip()
    if len(value) < 8 or len(value) > 512:
        raise DatabaseError("Sarvam API key must contain 8–512 characters.")
    _subtitle_translation_secret_ref(uid).set({
        "api_key": value,
        "provider": "sarvam",
        "updated_at": now(),
    })


def delete_subtitle_translation_api_key(uid: str) -> None:
    """Remove the owner's stored Sarvam key."""
    if not enabled():
        raise DatabaseError("Private API-key storage requires the Firestore backend.")
    _subtitle_translation_secret_ref(uid).delete()


def _cinema_director_secret_ref(uid: str):
    """Private account-level Gemini credential; never place it in job documents."""
    return _user(uid).collection("privateSettings").document("cinemaDirector")


def get_cinema_director_api_key(uid: str) -> str | None:
    if not enabled():
        raise DatabaseError("Private AI Director key storage requires the Firestore backend.")
    snapshot = _cinema_director_secret_ref(uid).get()
    if not snapshot.exists:
        return None
    value = str((snapshot.to_dict() or {}).get("api_key") or "").strip()
    return value or None


def set_cinema_director_api_key(uid: str, api_key: str) -> None:
    if not enabled():
        raise DatabaseError("Private AI Director key storage requires the Firestore backend.")
    value = str(api_key or "").strip()
    if len(value) < 8 or len(value) > 512:
        raise DatabaseError("Gemini API key must contain 8–512 characters.")
    _cinema_director_secret_ref(uid).set({
        "api_key": value,
        "provider": "google_gemini",
        "updated_at": now(),
    })


def delete_cinema_director_api_key(uid: str) -> None:
    if not enabled():
        raise DatabaseError("Private AI Director key storage requires the Firestore backend.")
    _cinema_director_secret_ref(uid).delete()


TEXT_CHUNK_CHARS = 180_000

def _replace_text_chunks(collection, chunks: list[str]) -> None:
    for doc in collection.stream():
        doc.reference.delete()
    for index, chunk in enumerate(chunks):
        collection.document(f"{index:05d}").set({
            "chunk_index": index, "text": chunk, "updated_at": now()
        })

def _read_text_chunks(collection) -> str:
    docs = sorted(collection.stream(), key=lambda item: item.id)
    return "".join((doc.to_dict() or {}).get("text", "") for doc in docs)

def set_project_script(uid: str, project_id: str, script: str) -> None:
    chunks = [script[i:i + TEXT_CHUNK_CHARS] for i in range(0, len(script), TEXT_CHUNK_CHARS)]
    _replace_text_chunks(project_ref(uid, project_id).collection("scriptChunks"), chunks)

def get_project_script(uid: str, project_id: str) -> str:
    ref = project_ref(uid, project_id)
    chunked = _read_text_chunks(ref.collection("scriptChunks"))
    if chunked:
        return chunked
    snapshot = ref.get()
    return str((snapshot.to_dict() or {}).get("script", "") or "") if snapshot.exists else ""

def create_project(document: dict[str, Any]) -> None:
    payload = dict(document)
    script = str(payload.pop("script", "") or "")
    ref = project_ref(payload["user_id"], payload["project_id"])
    ref.create(payload)
    if script:
        set_project_script(payload["user_id"], payload["project_id"], script)

def get_project(uid: str, project_id: str) -> dict[str, Any] | None:
    snapshot = project_ref(uid, project_id).get()
    if not snapshot.exists:
        return None
    document = snapshot.to_dict() or {}
    document["script"] = get_project_script(uid, project_id)
    return document

def list_projects(uid: str) -> list[dict[str, Any]]:
    docs = _user(uid).collection("projects").stream()
    values = [doc.to_dict() for doc in docs]
    return sorted(values, key=lambda item: item.get("updated_at", ""), reverse=True)

def update_project(uid: str, project_id: str, values: dict[str, Any]) -> dict[str, Any]:
    ref = project_ref(uid, project_id)
    updates = dict(values)
    script = updates.pop("script", None)
    ref.update({**updates, "updated_at": now()})
    if script is not None:
        set_project_script(uid, project_id, str(script))
    snapshot = ref.get()
    document = snapshot.to_dict() or {}
    document["script"] = str(script) if script is not None else get_project_script(uid, project_id)
    return document
def delete_project(uid: str, project_id: str) -> None:
    ref = project_ref(uid, project_id)
    snapshot = ref.get()
    if not snapshot.exists:
        raise DatabaseError("Project was not found.")
    # Delete nested documents explicitly; Firestore does not cascade deletes.
    for media_doc in ref.collection("media").stream():
        for text_doc in media_doc.reference.collection("scriptChunks").stream():
            text_doc.reference.delete()
        media_doc.reference.delete()
    for collection_name in ("characters", "uploadSessions", "renderJobs", "scriptChunks"):
        for doc in ref.collection(collection_name).stream():
            doc.reference.delete()
    for job_document in list_user_jobs(uid, project_id):
        job_ref_value = job_ref(job_document["job_id"])
        for script_chunk in job_ref_value.collection("scriptChunks").stream():
            script_chunk.reference.delete()
        for scene_doc in job_ref_value.collection("scenes").stream():
            for shot_doc in scene_doc.reference.collection("shots").stream():
                shot_doc.reference.delete()
            scene_doc.reference.delete()
        for event_doc in job_ref_value.collection("events").stream():
            event_doc.reference.delete()
        job_ref_value.delete()
    ref.delete()


def media_ref(uid: str, project_id: str, asset_id: str):
    return project_ref(uid, project_id).collection("media").document(_id(asset_id, "media ID"))


def create_media(uid: str, project_id: str, record: dict[str, Any]) -> None:
    payload = dict(record)
    script_text = str(payload.pop("script_text", "") or "")
    ref = media_ref(uid, project_id, record["asset_id"])
    ref.create(payload)
    if script_text:
        _replace_text_chunks(ref.collection("scriptChunks"), [
            script_text[i:i + TEXT_CHUNK_CHARS] for i in range(0, len(script_text), TEXT_CHUNK_CHARS)
        ])

def get_media(uid: str, project_id: str, asset_id: str) -> dict[str, Any] | None:
    ref = media_ref(uid, project_id, asset_id)
    snap = ref.get()
    if not snap.exists:
        return None
    document = snap.to_dict() or {}
    document["script_text"] = _read_text_chunks(ref.collection("scriptChunks"))
    return document

def list_media(uid: str, project_id: str, media_type: str | None = None) -> list[dict[str, Any]]:
    query = project_ref(uid, project_id).collection("media")
    if media_type:
        query = query.where("media_type", "==", media_type)
    result = [doc.to_dict() for doc in query.stream()]
    return sorted(result, key=lambda item: item.get("created_at", ""), reverse=True)

def delete_media(uid: str, project_id: str, asset_id: str) -> None:
    ref = media_ref(uid, project_id, asset_id)
    for doc in ref.collection("scriptChunks").stream():
        doc.reference.delete()
    ref.delete()


def delete_media_and_release_usage(uid: str, project_id: str, asset_id: str) -> dict[str, Any]:
    """Atomically remove a media record and release its project/account quota.

    Cloud Storage objects must be deleted before this transaction is called. If
    the transaction fails, the Firestore media record remains available so the
    caller can safely retry without losing the byte count needed for accounting.
    """
    db = client()
    media_document = media_ref(uid, project_id, asset_id)
    project_document = project_ref(uid, project_id)
    user_document = _user(uid)

    @_transactional(db)
    def apply(transaction):
        media_snapshot = media_document.get(transaction=transaction)
        if not media_snapshot.exists:
            return {"deleted": False, "quota_bytes_released": 0}

        # Complete every read before issuing writes: Firestore transactions do
        # not permit additional reads after the first write.
        project_snapshot = project_document.get(transaction=transaction)
        user_snapshot = user_document.get(transaction=transaction)
        if not project_snapshot.exists:
            raise DatabaseError("Project was not found while deleting media.")

        # Firestore does not cascade-delete subcollections. Read their documents
        # inside this transaction so the media record, text chunks and quota
        # counters are committed or rolled back together.
        script_chunks = list(
            media_document.collection("scriptChunks").stream(transaction=transaction)
        )
        media_record = media_snapshot.to_dict() or {}
        project_record = project_snapshot.to_dict() or {}
        user_record = user_snapshot.to_dict() if user_snapshot.exists else {}
        size_bytes = max(0, int(media_record.get("size_bytes", 0)))
        project_used = max(0, int(project_record.get("storage_bytes", 0)) - size_bytes)
        user_used = max(0, int(user_record.get("storage_bytes", 0)) - size_bytes)
        timestamp = now()

        for chunk in script_chunks:
            transaction.delete(chunk.reference)
        transaction.delete(media_document)
        transaction.update(project_document, {
            "storage_bytes": project_used,
            "updated_at": timestamp,
        })
        transaction.set(user_document, {
            "user_id": uid,
            "storage_bytes": user_used,
            "updated_at": timestamp,
        }, merge=True)
        return {"deleted": True, "quota_bytes_released": size_bytes}

    return apply(db.transaction())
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
    payload = dict(document)
    script_text = str(payload.pop("script_text", "") or "")
    ref = upload_session_ref(uid, project_id, asset_id)
    ref.create(payload)
    if script_text:
        _replace_text_chunks(ref.collection("scriptChunks"), [
            script_text[i:i + TEXT_CHUNK_CHARS] for i in range(0, len(script_text), TEXT_CHUNK_CHARS)
        ])


def get_upload_session(uid: str, project_id: str, asset_id: str) -> dict[str, Any] | None:
    ref = upload_session_ref(uid, project_id, asset_id)
    snap = ref.get()
    if not snap.exists:
        return None
    result = snap.to_dict() or {}
    result["script_text"] = _read_text_chunks(ref.collection("scriptChunks"))
    return result


def delete_upload_session(uid: str, project_id: str, asset_id: str) -> None:
    ref = upload_session_ref(uid, project_id, asset_id)
    for chunk in ref.collection("scriptChunks").stream():
        chunk.reference.delete()
    ref.delete()


def job_ref(job_id: str):
    return client().collection(_JOBS).document(_id(job_id, "job ID"))


def create_job(document: dict[str, Any]) -> None:
    job_ref(document["job_id"]).create(document)


def create_audio_render_job(document: dict[str, Any], script: str) -> None:
    """Create a compact Audio Studio job with an immutable chunked screenplay snapshot."""
    payload = dict(document)
    payload.pop("script", None)
    ref = job_ref(payload["job_id"])
    ref.create(payload)
    chunks = [
        script[index:index + TEXT_CHUNK_CHARS]
        for index in range(0, len(script), TEXT_CHUNK_CHARS)
    ]
    _replace_text_chunks(ref.collection("scriptChunks"), chunks)


def get_job_script(job_id: str) -> str:
    """Read the immutable screenplay snapshot attached to an Audio Studio job."""
    ref = job_ref(job_id)
    snapshot = ref.get()
    if not snapshot.exists or (snapshot.to_dict() or {}).get("job_type") != "audio_render":
        raise DatabaseError("Audio Studio render job was not found.")
    return _read_text_chunks(ref.collection("scriptChunks"))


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
        "heartbeat_at", "eta_updated_at", "attempt", "cancel_requested", "output_asset_id",
        "engine", "storyboard", "last_error", "queue_published_at",
        "lease_owner", "lease_expires_at", "attempt_count",
        "cancel_requested_at", "cancel_requested_by_user", "cancelled_at",
        "pause_requested", "paused_at", "assembly_attempts", "subtitle_languages",
        "alternate_output_asset_ids",
    }
    unknown = set(values) - allowed
    if unknown:
        raise DatabaseError("Unsupported job update fields: " + ", ".join(sorted(unknown)))
    merged = {**values, "updated_at": now()}
    ref.update(merged)
    result = ref.get().to_dict() or {}
    event_fields = {"status", "progress", "current_stage", "stage_detail", "scenes_completed", "shots_completed", "error", "output_asset_id"}
    changed = any(field in values and values.get(field) != current.get(field) for field in event_fields)
    if changed:
        _append_job_event(job_id, {
            "type": "progress",
            "status": result.get("status"),
            "progress": result.get("progress", 0),
            "stage": result.get("current_stage", ""),
            "message": result.get("stage_detail", ""),
            "created_at": now(),
        })
    return result


def finalize_production_cancellation(
    job_id: str,
    owner_uid: str | None = None,
    scene_id: str | None = None,
    shot_id: str | None = None,
    worker_id: str | None = None,
    stage_detail: str | None = None,
) -> dict[str, Any]:
    """Atomically mark a production cancelled and release its in-flight shot lease.

    Queued jobs can be finalized immediately. A running job calls this only at a
    shot boundary, so already completed checkpoints remain durable and the worker
    can acknowledge the current Pub/Sub message to let the next queued job run.
    """
    db = client()
    parent_ref = job_ref(job_id)
    scene_document_ref = (
        parent_ref.collection("scenes").document(_id(scene_id, "scene ID"))
        if scene_id else None
    )
    shot_document_ref = (
        _shot_ref(job_id, scene_id, shot_id)
        if scene_id and shot_id else None
    )
    timestamp = now()

    @_transactional(db)
    def apply(transaction):
        job_snapshot = parent_ref.get(transaction=transaction)
        if not job_snapshot.exists:
            raise DatabaseError("Production job was not found.")
        job = job_snapshot.to_dict() or {}
        if owner_uid is not None and job.get("owner_uid") != owner_uid:
            raise DatabaseError("Production job was not found.")
        if job.get("status") in {"completed", "failed", "cancelled"}:
            return {**job, "_newly_cancelled": False}

        scene_snapshot = (
            scene_document_ref.get(transaction=transaction)
            if scene_document_ref is not None else None
        )
        shot_snapshot = (
            shot_document_ref.get(transaction=transaction)
            if shot_document_ref is not None else None
        )
        shot = shot_snapshot.to_dict() or {} if shot_snapshot and shot_snapshot.exists else {}
        if worker_id and shot and shot.get("status") not in {"completed", "cancelled"}:
            if shot.get("lease_owner") != worker_id:
                return {"status": "superseded", "_newly_cancelled": False}
        elif not worker_id and shot.get("status") == "processing":
            # A duplicate Pub/Sub delivery must not cancel a shot that another
            # worker currently owns. That worker will observe cancel_requested
            # at its next safe boundary and finalize the job itself.
            lease_until = shot.get("lease_expires_at")
            try:
                if lease_until and datetime.fromisoformat(lease_until) > datetime.now(timezone.utc):
                    return {**job, "status": "cancellation_pending", "_newly_cancelled": False}
            except (TypeError, ValueError):
                # An invalid/missing expiry cannot be trusted as an active lease.
                pass

        if shot_document_ref is not None and shot_snapshot and shot_snapshot.exists:
            if shot.get("status") != "completed":
                transaction.update(shot_document_ref, {
                    "status": "cancelled",
                    "cancelled_at": timestamp,
                    "lease_owner": None,
                    "lease_expires_at": None,
                    "stage_detail": "Shot stopped at the requested safe cancellation boundary.",
                    "updated_at": timestamp,
                })
        if (
            scene_document_ref is not None
            and scene_snapshot is not None
            and scene_snapshot.exists
        ):
            scene = scene_snapshot.to_dict() or {}
            if scene.get("status") != "completed":
                transaction.update(scene_document_ref, {
                    "status": "cancelled",
                    "updated_at": timestamp,
                })

        updates = {
            "status": "cancelled",
            "current_stage": "cancelled",
            "cancel_requested": True,
            "cancelled_at": timestamp,
            "remaining_seconds": 0,
            "stage_detail": stage_detail or (
                "Production cancelled. The worker will acknowledge this task and continue with the next queued production."
            ),
            "updated_at": timestamp,
        }
        transaction.update(parent_ref, updates)
        return {**job, **updates, "_newly_cancelled": True}

    result = apply(db.transaction())
    newly_cancelled = bool(result.pop("_newly_cancelled", False))
    if newly_cancelled:
        if scene_id is None and shot_id is None:
            for scene_snap in parent_ref.collection("scenes").stream():
                scene_data = scene_snap.to_dict() or {}
                if scene_data.get("status") not in {"completed", "cancelled"}:
                    scene_snap.reference.update({"status": "cancelled", "updated_at": timestamp})
                for shot_snap in scene_snap.reference.collection("shots").stream():
                    shot_data = shot_snap.to_dict() or {}
                    if shot_data.get("status") in {"completed", "cancelled"}:
                        continue
                    shot_snap.reference.update({
                        "status": "cancelled",
                        "cancelled_at": timestamp,
                        "lease_owner": None,
                        "lease_expires_at": None,
                        "updated_at": timestamp,
                    })
        try:
            _append_job_event(job_id, {
                "type": "progress",
                "status": "cancelled",
                "progress": result.get("progress", 0),
                "stage": "cancelled",
                "message": result.get("stage_detail", "Production cancelled."),
                "created_at": timestamp,
            })
        except Exception:
            # The durable job state is authoritative; event history is best-effort.
            pass
    return result


def _append_job_event(job_id: str, event: dict[str, Any]) -> None:
    job_ref(job_id).collection("events").document().create(event)


def list_job_events(job_id: str, owner_uid: str) -> list[dict[str, Any]]:
    job = get_job(job_id, owner_uid)
    if not job:
        return []
    from google.cloud.firestore_v1 import Query
    query = job_ref(job_id).collection("events").order_by(
        "created_at", direction=Query.DESCENDING
    ).limit(25)
    return list(reversed([doc.to_dict() for doc in query.stream()]))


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


def get_shot(job_id: str, scene_id: str, shot_id: str) -> dict[str, Any] | None:
    snapshot = _shot_ref(job_id, scene_id, shot_id).get()
    return snapshot.to_dict() if snapshot.exists else None


def list_shots(job_id: str, scene_id: str) -> list[dict[str, Any]]:
    docs = job_ref(job_id).collection("scenes").document(scene_id).collection("shots").order_by("shot_index").stream()
    return [doc.to_dict() for doc in docs]


def complete_shot_checkpoint(
    job_id: str,
    scene_id: str,
    shot_id: str,
    clip_uri: str,
    render_seconds: float,
    size_bytes: int,
    worker_id: str | None = None,
) -> dict[str, Any]:
    """Atomically commit a completed shot owned by this lease and increment counters."""
    from datetime import timedelta

    db = client()
    shot_ref = _shot_ref(job_id, scene_id, shot_id)
    scene_document_ref = job_ref(job_id).collection("scenes").document(_id(scene_id, "scene ID"))
    parent_job_ref = job_ref(job_id)
    current_time = datetime.now(timezone.utc)

    @_transactional(db)
    def apply(transaction):
        shot_snapshot = shot_ref.get(transaction=transaction)
        scene_snapshot = scene_document_ref.get(transaction=transaction)
        job_snapshot = parent_job_ref.get(transaction=transaction)
        if not shot_snapshot.exists or not scene_snapshot.exists or not job_snapshot.exists:
            raise DatabaseError("Production shot, scene or job was not found.")
        shot = shot_snapshot.to_dict() or {}
        scene = scene_snapshot.to_dict() or {}
        job = job_snapshot.to_dict() or {}
        if shot.get("status") == "completed":
            return {"newly_completed": False, "job": job}
        if job.get("status") in {"failed", "cancelled"}:
            return {"newly_completed": False, "job": job, "terminal": True}
        if worker_id and shot.get("lease_owner") != worker_id:
            return {"newly_completed": False, "job": job, "lease_lost": True}
        if job.get("cancel_requested"):
            return {"newly_completed": False, "job": job, "cancel_requested": True}

        shot_index = int(shot.get("shot_index", 0))
        scene_completed = int(scene.get("shots_completed", 0)) + 1
        scene_shot_count = int(scene.get("shot_count", 0))
        scene_finished = scene_shot_count > 0 and scene_completed >= scene_shot_count
        completed_shots = int(job.get("shots_completed", 0)) + 1
        completed_scenes = int(job.get("scenes_completed", 0)) + (1 if scene_finished else 0)
        render_total = float(job.get("total_render_seconds", 0.0)) + max(0.0, float(render_seconds))
        average = render_total / max(1, completed_shots)
        remaining_shots = max(0, int(job.get("shots_total", 0)) - completed_shots)
        remaining = int(remaining_shots * average + max(15, remaining_shots * 1.5))
        progress = 5 + int(85 * completed_shots / max(1, int(job.get("shots_total", 1))))
        start_value = job.get("started_at") or job.get("created_at")
        try:
            elapsed = max(0, int((current_time - datetime.fromisoformat(start_value)).total_seconds()))
        except (TypeError, ValueError):
            elapsed = 0

        transaction.update(shot_ref, {
            "status": "completed",
            "output_uri": clip_uri,
            "render_seconds": round(max(0.0, float(render_seconds)), 2),
            "size_bytes": int(size_bytes),
            "completed_at": current_time.isoformat(),
            "lease_owner": None,
            "lease_expires_at": None,
            "updated_at": current_time.isoformat(),
        })
        transaction.update(scene_document_ref, {
            "shots_completed": scene_completed,
            "next_shot_index": max(int(scene.get("next_shot_index", 1)), shot_index + 1),
            "status": "completed" if scene_finished else "processing",
            "updated_at": current_time.isoformat(),
        })
        transaction.update(parent_job_ref, {
            "shots_completed": completed_shots,
            "scenes_completed": completed_scenes,
            "total_render_seconds": render_total,
            "progress": min(94, progress),
            "elapsed_seconds": elapsed,
            "remaining_seconds": remaining,
            "estimated_total_seconds": elapsed + remaining,
            "eta_updated_at": current_time.isoformat(),
            "status": "processing",
            "current_stage": "rendering",
            "stage_detail": f"Completed {completed_shots} of {job.get('shots_total', 0)} shots.",
            "updated_at": current_time.isoformat(),
        })
        job.update({
            "shots_completed": completed_shots,
            "scenes_completed": completed_scenes,
            "total_render_seconds": render_total,
            "progress": min(94, progress),
            "elapsed_seconds": elapsed,
            "remaining_seconds": remaining,
            "estimated_total_seconds": elapsed + remaining,
            "eta_updated_at": current_time.isoformat(),
            "status": "processing",
            "current_stage": "rendering",
            "stage_detail": f"Completed {completed_shots} of {job.get('shots_total', 0)} shots.",
        })
        return {"newly_completed": True, "job": job, "scene_finished": scene_finished}

    outcome = apply(db.transaction())
    if outcome.get("newly_completed"):
        try:
            _append_job_event(job_id, {
                "type": "progress",
                "status": outcome["job"].get("status"),
                "progress": outcome["job"].get("progress", 0),
                "stage": outcome["job"].get("current_stage", ""),
                "message": outcome["job"].get("stage_detail", ""),
                "created_at": now(),
            })
        except Exception:
            # The shot checkpoint and counters are already durable. Progress-event
            # history is supplementary and must not cause the shot to be retried.
            pass
    return outcome


def list_all_shots(job_id: str) -> list[dict[str, Any]]:
    result = []
    for scene in list_scenes(job_id):
        result.extend(list_shots(job_id, scene["scene_id"]))
    return result


def record_asset_usage(uid: str, project_id: str, delta_bytes: int) -> dict[str, Any]:
    """Atomically track project storage usage and enforce configured quota."""
    db = client()
    ref = project_ref(uid, project_id)
    project_quota = int(os.environ.get("STUDIOVOICE_PROJECT_QUOTA_BYTES", str(12 * 1024**3)))
    user_quota = int(os.environ.get("STUDIOVOICE_USER_QUOTA_BYTES", str(18 * 1024**3)))
    user_ref = _user(uid)
    @_transactional(db)
    def apply(transaction):
        project_snap = ref.get(transaction=transaction)
        user_snap = user_ref.get(transaction=transaction)
        if not project_snap.exists:
            raise DatabaseError("Project was not found.")
        project_doc = project_snap.to_dict() or {}
        user_doc = user_snap.to_dict() if user_snap.exists else {"user_id": uid, "storage_bytes": 0}
        project_used = int(project_doc.get("storage_bytes", 0))
        user_used = int(user_doc.get("storage_bytes", 0))
        project_proposed = max(0, project_used + int(delta_bytes))
        user_proposed = max(0, user_used + int(delta_bytes))
        if delta_bytes > 0 and project_proposed > project_quota:
            raise DatabaseError(
                f"Project storage quota exceeded ({project_used / 1024**3:.2f} GiB used of {project_quota / 1024**3:.2f} GiB). Delete old media or increase the configured quota."
            )
        if delta_bytes > 0 and user_proposed > user_quota:
            raise DatabaseError(
                f"Your account storage quota is full ({user_used / 1024**3:.2f} GiB used of {user_quota / 1024**3:.2f} GiB across all projects). Delete older media to free space."
            )
        transaction.update(ref, {"storage_bytes": project_proposed, "updated_at": now()})
        transaction.set(user_ref, {
            "user_id": uid, "storage_bytes": user_proposed, "updated_at": now()
        }, merge=True)
        project_doc["storage_bytes"] = project_proposed
        project_doc["user_storage_bytes"] = user_proposed
        project_doc["project_quota_bytes"] = project_quota
        project_doc["user_quota_bytes"] = user_quota
        return project_doc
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


def list_jobs(
    owner_uid: str,
    project_id: str | None = None,
    job_type: str = "movie_production",
) -> list[dict[str, Any]]:
    query = client().collection(_JOBS).where("owner_uid", "==", _uid(owner_uid))
    values = [doc.to_dict() for doc in query.stream()]
    values = [
        item for item in values
        if item.get("job_type") == job_type
        and (project_id is None or item.get("project_id") == _id(project_id, "project ID"))
    ]
    return sorted(values, key=lambda item: item.get("created_at", ""), reverse=True)


def list_user_jobs(owner_uid: str, project_id: str | None = None) -> list[dict[str, Any]]:
    query = client().collection(_JOBS).where("owner_uid", "==", _uid(owner_uid))
    values = [doc.to_dict() for doc in query.stream()]
    if project_id:
        wanted = _id(project_id, "project ID")
        values = [item for item in values if item.get("project_id") == wanted]
    return sorted(values, key=lambda item: item.get("created_at", ""), reverse=True)

def _shot_ref(job_id: str, scene_id: str, shot_id: str):
    return job_ref(job_id).collection("scenes").document(_id(scene_id, "scene ID")).collection("shots").document(_id(shot_id, "shot ID"))

def claim_shot(job_id: str, scene_id: str, shot_id: str, worker_id: str, lease_seconds: int = 150) -> str:
    """Claim a pending shot. Firestore transaction prevents duplicate concurrent renders."""
    from datetime import timedelta
    db = client()
    ref = _shot_ref(job_id, scene_id, shot_id)
    parent_ref = job_ref(job_id)
    current_time = datetime.now(timezone.utc)
    @_transactional(db)
    def apply(transaction):
        parent_snapshot = parent_ref.get(transaction=transaction)
        if not parent_snapshot.exists:
            return "cancelled"
        parent = parent_snapshot.to_dict() or {}
        if parent.get("status") in {"completed", "failed", "cancelled"} or parent.get("cancel_requested"):
            return "cancelled"
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            raise DatabaseError("Production shot was not found.")
        document = snapshot.to_dict() or {}
        if document.get("status") == "completed":
            return "completed"
        lease_until = document.get("lease_expires_at")
        if document.get("status") == "processing" and lease_until:
            try:
                expires = datetime.fromisoformat(lease_until)
                if expires > current_time and document.get("lease_owner") != worker_id:
                    return "busy"
            except (TypeError, ValueError):
                pass
        attempts = int(document.get("attempt_count", 0)) + 1
        transaction.update(ref, {
            "status": "processing",
            "lease_owner": worker_id,
            "lease_expires_at": (current_time + timedelta(seconds=lease_seconds)).isoformat(),
            "attempt_count": attempts,
            "started_at": current_time.isoformat(),
            "updated_at": current_time.isoformat(),
        })
        return "claimed"
    return apply(db.transaction())

def renew_shot_lease(job_id: str, scene_id: str, shot_id: str, worker_id: str, lease_seconds: int = 150) -> bool:
    from datetime import timedelta
    db = client()
    ref = _shot_ref(job_id, scene_id, shot_id)
    current_time = datetime.now(timezone.utc)
    @_transactional(db)
    def apply(transaction):
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            return False
        document = snapshot.to_dict() or {}
        if document.get("status") != "processing" or document.get("lease_owner") != worker_id:
            return False
        transaction.update(ref, {
            "lease_expires_at": (current_time + timedelta(seconds=lease_seconds)).isoformat(),
            "updated_at": current_time.isoformat(),
        })
        return True
    return apply(db.transaction())

def release_shot_lease(job_id: str, scene_id: str, shot_id: str, worker_id: str) -> None:
    ref = _shot_ref(job_id, scene_id, shot_id)
    snapshot = ref.get()
    if not snapshot.exists:
        return
    document = snapshot.to_dict() or {}
    if document.get("lease_owner") != worker_id or document.get("status") == "completed":
        return
    ref.update({
        "status": "queued",
        "lease_owner": None,
        "lease_expires_at": None,
        "updated_at": now(),
    })

def list_active_productions(engine: str | None = None) -> list[dict[str, Any]]:
    # Query the two active statuses using a single-field index. Do not read every
    # historical or completed movie job during the periodic worker recovery scan.
    collection = client().collection(_JOBS)
    values: list[dict[str, Any]] = []
    for status in ("queued", "processing"):
        values.extend(doc.to_dict() for doc in collection.where("status", "==", status).stream())
    return [
        item for item in values
        if item.get("job_type") == "movie_production"
        and (engine is None or item.get("engine") == engine)
    ]


def list_active_jobs(job_type: str) -> list[dict[str, Any]]:
    """Return active durable tasks of one type for worker recovery scans."""
    collection = client().collection(_JOBS)
    values: list[dict[str, Any]] = []
    for status in ("queued", "processing"):
        values.extend(doc.to_dict() for doc in collection.where("status", "==", status).stream())
    return [item for item in values if item.get("job_type") == job_type]


def claim_audio_render_job(job_id: str, worker_id: str, lease_seconds: int = 180) -> str:
    """Transactionally claim an Audio Studio render and reject duplicate deliveries."""
    from datetime import timedelta
    db = client()
    ref = job_ref(job_id)
    current_time = datetime.now(timezone.utc)

    @_transactional(db)
    def apply(transaction):
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            raise DatabaseError("Audio render job was not found.")
        document = snapshot.to_dict() or {}
        if document.get("job_type") != "audio_render":
            raise DatabaseError("Job is not an Audio Studio render.")
        if document.get("status") in {"completed", "failed", "cancelled"}:
            return document.get("status")
        if document.get("cancel_requested"):
            return "cancelled"
        expires_at = document.get("lease_expires_at")
        if document.get("status") == "processing" and expires_at:
            try:
                if datetime.fromisoformat(expires_at) > current_time and document.get("lease_owner") != worker_id:
                    return "busy"
            except (TypeError, ValueError):
                pass
        attempts = int(document.get("attempt_count", 0)) + 1
        transaction.update(ref, {
            "status": "processing",
            "current_stage": "rendering",
            "stage_detail": "Private Audio Studio worker is synthesizing the screenplay.",
            "lease_owner": worker_id,
            "lease_expires_at": (current_time + timedelta(seconds=lease_seconds)).isoformat(),
            "attempt_count": attempts,
            "started_at": document.get("started_at") or current_time.isoformat(),
            "heartbeat_at": current_time.isoformat(),
            "updated_at": current_time.isoformat(),
        })
        return "claimed"

    return apply(db.transaction())


def renew_audio_render_lease(job_id: str, worker_id: str, lease_seconds: int = 180) -> bool:
    from datetime import timedelta
    db = client()
    ref = job_ref(job_id)
    current_time = datetime.now(timezone.utc)

    @_transactional(db)
    def apply(transaction):
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            return False
        document = snapshot.to_dict() or {}
        if document.get("job_type") != "audio_render" or document.get("status") != "processing":
            return False
        if document.get("lease_owner") != worker_id:
            return False
        transaction.update(ref, {
            "lease_expires_at": (current_time + timedelta(seconds=lease_seconds)).isoformat(),
            "heartbeat_at": current_time.isoformat(),
            "updated_at": current_time.isoformat(),
        })
        return True

    return apply(db.transaction())


def release_audio_render_lease(job_id: str, worker_id: str | None = None) -> None:
    ref = job_ref(job_id)
    snapshot = ref.get()
    if not snapshot.exists:
        return
    document = snapshot.to_dict() or {}
    if document.get("job_type") != "audio_render":
        return
    if worker_id and document.get("lease_owner") != worker_id:
        return
    ref.update({
        "lease_owner": None,
        "lease_expires_at": None,
        "updated_at": now(),
    })


def claim_assembly(job_id: str, worker_id: str, lease_seconds: int = 3600) -> str:
    """Claim final MP4 assembly so duplicate Pub/Sub deliveries do not render twice."""
    from datetime import timedelta
    db = client()
    ref = job_ref(job_id)
    current_time = datetime.now(timezone.utc)

    @_transactional(db)
    def apply(transaction):
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            raise DatabaseError("Production job was not found.")
        document = snapshot.to_dict() or {}
        if document.get("status") == "completed" or document.get("assembly_status") == "completed":
            return "completed"
        if document.get("status") in {"failed", "cancelled"}:
            return document.get("status")
        expires_at = document.get("assembly_lease_expires_at")
        if document.get("assembly_status") == "processing" and expires_at:
            try:
                if datetime.fromisoformat(expires_at) > current_time and document.get("assembly_owner") != worker_id:
                    return "busy"
            except (TypeError, ValueError):
                pass
        transaction.update(ref, {
            "assembly_status": "processing",
            "assembly_owner": worker_id,
            "assembly_lease_expires_at": (current_time + timedelta(seconds=lease_seconds)).isoformat(),
            "assembly_started_at": document.get("assembly_started_at") or current_time.isoformat(),
            "updated_at": current_time.isoformat(),
        })
        return "claimed"

    return apply(db.transaction())


def renew_assembly_lease(job_id: str, worker_id: str, lease_seconds: int = 3600) -> bool:
    from datetime import timedelta
    db = client()
    ref = job_ref(job_id)
    current_time = datetime.now(timezone.utc)

    @_transactional(db)
    def apply(transaction):
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            return False
        document = snapshot.to_dict() or {}
        if document.get("assembly_status") != "processing" or document.get("assembly_owner") != worker_id:
            return False
        transaction.update(ref, {
            "assembly_lease_expires_at": (current_time + timedelta(seconds=lease_seconds)).isoformat(),
            "updated_at": current_time.isoformat(),
        })
        return True

    return apply(db.transaction())


def release_assembly_lease(job_id: str, worker_id: str) -> None:
    ref = job_ref(job_id)
    snapshot = ref.get()
    if not snapshot.exists:
        return
    document = snapshot.to_dict() or {}
    if document.get("assembly_owner") != worker_id or document.get("assembly_status") == "completed":
        return
    ref.update({
        "assembly_status": "queued",
        "assembly_owner": None,
        "assembly_lease_expires_at": None,
        "updated_at": now(),
    })


def complete_assembly_lease(job_id: str) -> None:
    ref = job_ref(job_id)
    snapshot = ref.get()
    if not snapshot.exists:
        raise DatabaseError("Production job was not found.")
    ref.update({
        "assembly_status": "completed",
        "assembly_owner": None,
        "assembly_lease_expires_at": None,
        "updated_at": now(),
    })
