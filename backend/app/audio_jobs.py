"""Durable Pub/Sub-backed Audio Studio screenplay-render jobs."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any

from . import project_database, user_storage
from .parser import parse_screenplay
from .voices import get_voice


class AudioJobError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _publish(job_id: str) -> None:
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT_ID")
    topic = os.environ.get("STUDIOVOICE_MEDIA_TOPIC", "studiovoice-media-jobs")
    if not project_id:
        raise AudioJobError("GOOGLE_CLOUD_PROJECT is not configured.")
    from google.cloud import pubsub_v1
    publisher = pubsub_v1.PublisherClient()
    publisher.publish(
        publisher.topic_path(project_id, topic),
        json.dumps({"job_id": job_id, "job_type": "audio_render"}, ensure_ascii=False).encode("utf-8"),
        job_id=job_id,
    ).result(timeout=30)


def submit_audio_render(
    *,
    owner_uid: str,
    project_id: str,
    script: str,
    assignments: dict[str, dict[str, Any]],
    language: str,
    pause_ms: int,
    include_narration: bool,
) -> dict[str, Any]:
    if language not in {"en", "te"}:
        raise AudioJobError("Audio output language must be English or Telugu.")
    if len(script) > 250_000:
        raise AudioJobError("Screenplay is larger than the 250,000-character Audio Studio limit.")
    parsed = parse_screenplay(script)
    active_segments = [
        segment for segment in parsed["segments"]
        if segment["kind"] in {"dialogue", "narration"}
        and (include_narration or segment["kind"] != "narration")
        and str(segment.get("text") or "").strip()
    ]
    if not active_segments:
        raise AudioJobError("The screenplay contains no selected speech segments.")

    active_speakers = list(dict.fromkeys(
        segment.get("speaker") or "NARRATOR" for segment in active_segments
    ))
    cross_lingual: list[dict[str, str]] = []
    for speaker in active_speakers:
        config = assignments.get(speaker, {})
        voice_id = (config.get("voices") or {}).get(language) or config.get("voice_id")
        if not voice_id:
            raise AudioJobError(f"Assign a {language.upper()} voice to {speaker} before rendering.")
        voice = get_voice(str(voice_id))
        if not voice:
            raise AudioJobError(f"Unknown voice '{voice_id}' for {speaker}.")
        if config.get("gender") not in {"male", "female"}:
            raise AudioJobError(f"Choose male or female for {speaker} before assigning a voice.")
        if voice["gender"] != config["gender"]:
            raise AudioJobError(
                f"The selected voice {voice_id} is {voice['gender']}, "
                f"but {speaker} is configured as {config['gender']}."
            )
        if language not in voice["trained_languages"]:
            cross_lingual.append({"speaker": speaker, "voice": str(voice_id)})

    if not project_database.enabled():
        raise AudioJobError(
            "Background Audio Studio rendering requires Firestore. "
            "Enable STUDIOVOICE_DATABASE_BACKEND=firestore."
        )
    project = user_storage.ensure_project(owner_uid, project_id)
    project_id = project["project_id"]
    user_storage.update_project(
        owner_uid, project_id, {"script": script, "assignments": assignments}
    )
    job_id = uuid.uuid4().hex
    now = _now()
    document = {
        "job_id": job_id,
        "job_type": "audio_render",
        "owner_uid": owner_uid,
        "project_id": project_id,
        "status": "queued",
        "progress": 0,
        "current_stage": "queued",
        "stage_detail": "Audio task accepted. Waiting for the private speech worker.",
        "created_at": now,
        "updated_at": now,
        "queue_published_at": now,
        "assignments": assignments,
        "language": language,
        "pause_ms": int(max(0, min(pause_ms, 3000))),
        "include_narration": bool(include_narration),
        "segments_total": len(active_segments),
        "attempt_count": 0,
        "cancel_requested": False,
        "cross_lingual_voices": cross_lingual,
        "assets": [],
    }
    try:
        project_database.create_audio_render_job(document, script)
        _publish(job_id)
    except Exception as exc:
        try:
            project_database.update_job(job_id, {
                "status": "failed",
                "current_stage": "failed",
                "error": str(exc)[:2000],
                "stage_detail": "Audio task could not be placed on the durable queue.",
            })
        except Exception:
            pass
        raise AudioJobError(f"Could not queue Audio Studio render: {exc}") from exc
    return _public_job(document)


def _public_job(job: dict[str, Any]) -> dict[str, Any]:
    """Keep screenplay text and voice configuration on the server, not in polling payloads."""
    return {
        key: value for key, value in job.items()
        if key not in {"script", "assignments"}
    }


def get_audio_render(job_id: str, owner_uid: str) -> dict[str, Any]:
    if not project_database.enabled():
        raise AudioJobError("Audio render history requires Firestore.")
    job = project_database.get_job(job_id, owner_uid=owner_uid)
    if not job or job.get("job_type") != "audio_render":
        raise AudioJobError("Audio render job was not found.")
    return _public_job(job)


def list_audio_renders(owner_uid: str, project_id: str) -> list[dict[str, Any]]:
    if not project_database.enabled():
        raise AudioJobError("Audio render history requires Firestore.")
    return [
        _public_job(job)
        for job in project_database.list_jobs(owner_uid, project_id, job_type="audio_render")
    ]


def request_cancel_audio_render(job_id: str, owner_uid: str) -> dict[str, Any]:
    job = get_audio_render(job_id, owner_uid)
    if job.get("status") in {"completed", "failed", "cancelled"}:
        raise AudioJobError("This audio task is already finished.")
    values: dict[str, Any] = {
        "cancel_requested": True,
        "cancel_requested_at": _now(),
        "cancel_requested_by_user": owner_uid,
        "stage_detail": "Manual cancellation requested by the project owner.",
    }
    if job.get("status") == "queued":
        values.update({
            "status": "cancelled",
            "current_stage": "cancelled",
            "stage_detail": "Audio task cancelled manually before the worker started.",
        })
    return project_database.update_job(job_id, values, owner_uid=owner_uid)
