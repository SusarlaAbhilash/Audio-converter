"""Durable GCP-backed media job metadata and Pub/Sub dispatch.

The API stores job state in Cloud Storage and publishes work to Pub/Sub.
No in-process background task is used: jobs survive API restarts and can be
processed by independently scaled GPU workers.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any

JOB_PREFIX = "studiovoice/jobs/"
PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT_ID")
BUCKET_NAME = os.environ.get("STUDIOVOICE_GCS_BUCKET", "")
TOPIC_NAME = os.environ.get("STUDIOVOICE_MEDIA_TOPIC", "studiovoice-media-jobs")
from . import project_database


class MediaJobError(RuntimeError):
    """Raised when durable media-job infrastructure is not configured or reachable."""


def _storage_client():
    try:
        from google.cloud import storage
        return storage.Client()
    except Exception as exc:
        raise MediaJobError(f"Cloud Storage client is unavailable: {exc}") from exc


def _publisher():
    try:
        from google.cloud import pubsub_v1
        return pubsub_v1.PublisherClient()
    except Exception as exc:
        raise MediaJobError(f"Pub/Sub client is unavailable: {exc}") from exc


def _configuration() -> tuple[str, str, str]:
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT_ID")
    bucket_name = os.environ.get("STUDIOVOICE_GCS_BUCKET")
    topic_name = os.environ.get("STUDIOVOICE_MEDIA_TOPIC", TOPIC_NAME)
    if not project_id:
        raise MediaJobError("Set GOOGLE_CLOUD_PROJECT (or GCP_PROJECT_ID) for GCP media jobs.")
    if not bucket_name:
        raise MediaJobError("Set STUDIOVOICE_GCS_BUCKET to a private Cloud Storage bucket.")
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,61}[a-z0-9]", bucket_name):
        raise MediaJobError("STUDIOVOICE_GCS_BUCKET must be a valid Cloud Storage bucket name.")
    if not re.fullmatch(r"[A-Za-z0-9._~-]{3,255}", topic_name):
        raise MediaJobError("STUDIOVOICE_MEDIA_TOPIC is not a valid Pub/Sub topic ID.")
    return project_id, topic_name, bucket_name


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _job_blob(bucket, job_id: str):
    return bucket.blob(f"{JOB_PREFIX}{job_id}.json")


def submit_character_design(
    *,
    name: str,
    description: str,
    candidate_count: int = 4,
    project_id: str = "default",
    owner_uid: str = "legacy",
    visual_style: str = "realistic",
) -> dict[str, Any]:
    """Create durable job metadata, then publish a character-design request."""
    cloud_project, topic_name, bucket_name = _configuration()
    if visual_style not in {"realistic", "3d", "2d"}:
        raise MediaJobError("Visual style must be realistic, 3d or 2d.")
    owner_uid = re.sub(r"[^A-Za-z0-9_-]", "", owner_uid)[:128]
    if not owner_uid:
        raise MediaJobError("A verified user ID is required for character design.")
    job_id = uuid.uuid4().hex
    now = _now()
    document: dict[str, Any] = {
        "job_id": job_id,
        "job_type": "character_design",
        "owner_uid": owner_uid,
        "visual_style": visual_style,
        "status": "queued",
        "progress": 0,
        "created_at": now,
        "updated_at": now,
        "project_id": project_id,
        "character": {"id": uuid.uuid4().hex, "name": name.strip(), "description": description.strip()},
        "candidate_count": candidate_count,
        "model": "black-forest-labs/FLUX.1-schnell",
        "assets": [],
        "error": None,
    }
    blob = None
    try:
        if project_database.enabled():
            project_database.create_job(document)
        storage_client = _storage_client()
        bucket = storage_client.bucket(bucket_name)
        blob = _job_blob(bucket, job_id)
        blob.upload_from_string(json.dumps(document, ensure_ascii=False), content_type="application/json",
                                if_generation_match=0)

        event = {
            "job_id": job_id,
            "job_type": "character_design",
            "project_id": project_id,
            "owner_uid": owner_uid,
            "visual_style": visual_style,
            "candidate_count": candidate_count,
            "character": document["character"],
        }
        publisher = _publisher()
        topic_path = publisher.topic_path(cloud_project, topic_name)
        publisher.publish(topic_path, json.dumps(event, ensure_ascii=False).encode("utf-8"),
                          job_id=job_id).result(timeout=15)
    except Exception as exc:
        document["status"] = "failed"
        document["error"] = f"Could not submit media job: {exc}"
        document["updated_at"] = _now()
        try:
            if blob is not None:
                blob.upload_from_string(json.dumps(document, ensure_ascii=False), content_type="application/json")
        except Exception:
            pass
        raise MediaJobError(document["error"]) from exc
    return document


def get_media_job(job_id: str, owner_uid: str | None = None) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise MediaJobError("Invalid media job ID.")
    if project_database.enabled():
        document = project_database.get_job(job_id, owner_uid=owner_uid)
        if not document:
            raise MediaJobError("Media job was not found.")
        return document
    _, _, bucket_name = _configuration()
    try:
        blob = _job_blob(_storage_client().bucket(bucket_name), job_id)
        if not blob.exists():
            raise MediaJobError("Media job was not found.")
        document = json.loads(blob.download_as_text())
        if owner_uid is not None and document.get("owner_uid") != owner_uid:
            raise MediaJobError("Media job was not found.")
        return document
    except MediaJobError:
        raise
    except Exception as exc:
        raise MediaJobError(f"Could not read media job: {exc}") from exc


def update_media_job(job_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Worker-side state update; only allow known job status fields."""
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise MediaJobError("Invalid media job ID.")
    allowed = {"status", "progress", "assets", "error", "started_at", "completed_at", "model", "seed", "render"}
    if set(updates) - allowed:
        raise MediaJobError("Media job update contains unsupported fields.")
    if project_database.enabled():
        try:
            updated = project_database.update_job(job_id, updates)
            # Keep a GCS mirror for rolling deployments and worker recovery.
            _, _, bucket_name = _configuration()
            mirror = _job_blob(_storage_client().bucket(bucket_name), job_id)
            mirror_document = json.loads(mirror.download_as_text()) if mirror.exists() else {}
            mirror_document.update(updates)
            mirror_document["updated_at"] = _now()
            mirror.upload_from_string(
                json.dumps(mirror_document, ensure_ascii=False),
                content_type="application/json",
            )
            return updated
        except Exception as exc:
            raise MediaJobError(f"Could not update database job: {exc}") from exc
    _, _, bucket_name = _configuration()
    try:
        blob = _job_blob(_storage_client().bucket(bucket_name), job_id)
        if not blob.exists():
            raise MediaJobError("Media job was not found.")
        document = json.loads(blob.download_as_text())
        document.update(updates)
        document["updated_at"] = _now()
        blob.upload_from_string(json.dumps(document, ensure_ascii=False), content_type="application/json")
        return document
    except MediaJobError:
        raise
    except Exception as exc:
        raise MediaJobError(f"Could not update media job: {exc}") from exc


def download_media_asset(asset_name: str) -> tuple[bytes, str]:
    """Download an asset referenced by a completed job from the private bucket."""
    if not asset_name.startswith("gs://"):
        raise MediaJobError("Invalid media asset reference.")
    _, _, configured_bucket = _configuration()
    try:
        _, remainder = asset_name.split("gs://", 1)
        bucket_name, object_name = remainder.split("/", 1)
        if bucket_name != configured_bucket or not object_name.startswith("studiovoice/"):
            raise MediaJobError("Media asset is outside the configured StudioVoice bucket/prefix.")
        blob = _storage_client().bucket(bucket_name).blob(object_name)
        if not blob.exists():
            raise MediaJobError("Media asset was not found.")
        return blob.download_as_bytes(), blob.content_type or "application/octet-stream"
    except MediaJobError:
        raise
    except Exception as exc:
        raise MediaJobError(f"Could not download media asset: {exc}") from exc


def approve_character_design(job_id: str, asset_index: int, owner_uid: str | None = None) -> dict[str, Any]:
    """Persist the selected portrait as the stable canonical character reference."""
    job = get_media_job(job_id, owner_uid=owner_uid) if owner_uid is not None else get_media_job(job_id)
    if job.get("job_type") != "character_design" or job.get("status") != "completed":
        raise MediaJobError("Only a completed character-design job can be approved.")
    assets = job.get("assets", [])
    if asset_index < 0 or asset_index >= len(assets):
        raise MediaJobError("Selected character-design candidate does not exist.")
    character = job.get("character") or {}
    project_id = str(job.get("project_id", "default"))
    character_id = str(character.get("id", ""))
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", project_id):
        raise MediaJobError("Character project ID is invalid.")
    if not re.fullmatch(r"[0-9a-f]{32}", character_id):
        raise MediaJobError("Character ID is invalid.")
    canonical = {
        "character_id": character_id,
        "project_id": project_id,
        "name": character.get("name", ""),
        "description": character.get("description", ""),
        "canonical_image_uri": assets[asset_index]["uri"],
        "generation_seed": assets[asset_index].get("seed"),
        "design_prompt": assets[asset_index].get("prompt"),
        "approved_from_job": job_id,
        "approved_at": _now(),
        "design_model": job.get("model", "black-forest-labs/FLUX.1-schnell"),
        "visual_style": job.get("visual_style", "realistic"),
        "user_id": job.get("owner_uid", "legacy"),
    }
    try:
        if owner_uid:
            from .user_storage import save_generated_character
            save_generated_character(owner_uid, project_id, canonical)
        else:
            _, _, bucket_name = _configuration()
            blob = _storage_client().bucket(bucket_name).blob(
                f"studiovoice/characters/{project_id}/{character_id}/character.json"
            )
            blob.upload_from_string(
                json.dumps(canonical, ensure_ascii=False),
                content_type="application/json",
            )
        return canonical
    except Exception as exc:
        raise MediaJobError(f"Could not save the canonical character design: {exc}") from exc


def submit_video_generation(
    *,
    owner_uid: str,
    project_id: str,
    prompt: str,
    visual_style: str,
    asset_source: str,
    reference_image_uri: str | None = None,
    character_id: str | None = None,
    duration_seconds: int = 5,
    orientation: str = "landscape",
) -> dict[str, Any]:
    """Persist and enqueue one Wan 2.2 TI2V-5B scene generation job."""
    cloud_project, topic_name, bucket_name = _configuration()
    if visual_style not in {"realistic", "3d", "2d"}:
        raise MediaJobError("Visual style must be realistic, 3d or 2d.")
    if asset_source not in {"upload", "generate"}:
        raise MediaJobError("Choose uploaded reference images or original character generation.")
    if asset_source == "upload" and not reference_image_uri:
        raise MediaJobError("Upload a character reference image before generating an image-to-video scene.")
    if orientation not in {"landscape", "portrait"}:
        raise MediaJobError("Orientation must be landscape or portrait.")
    if duration_seconds not in {5, 8, 10}:
        raise MediaJobError("Choose a 5, 8 or 10 second video duration.")
    prompt = (prompt or "").strip()
    if len(prompt) < 20 or len(prompt) > 4000:
        raise MediaJobError("Scene prompt must contain 20–4,000 characters.")
    owner_uid = re.sub(r"[^A-Za-z0-9_-]", "", owner_uid)[:128]
    if not owner_uid:
        raise MediaJobError("A verified user ID is required for video generation.")
    job_id = uuid.uuid4().hex
    now = _now()
    character = {
        "id": character_id,
        "style": visual_style,
        "asset_source": asset_source,
    }
    document: dict[str, Any] = {
        "job_id": job_id,
        "job_type": "video_generation",
        "owner_uid": owner_uid,
        "project_id": project_id,
        "status": "queued",
        "progress": 0,
        "created_at": now,
        "updated_at": now,
        "prompt": prompt,
        "visual_style": visual_style,
        "asset_source": asset_source,
        "reference_image_uri": reference_image_uri,
        "character": character,
        "duration_seconds": duration_seconds,
        "orientation": orientation,
        "model": "Wan-AI/Wan2.2-TI2V-5B",
        "assets": [],
        "error": None,
    }
    blob = None
    try:
        if project_database.enabled():
            project_database.create_job(document)
        blob = _storage_client().bucket(bucket_name).blob(f"{JOB_PREFIX}{job_id}.json")
        blob.upload_from_string(json.dumps(document, ensure_ascii=False), content_type="application/json",
                                if_generation_match=0)
        event = {
            "job_id": job_id,
            "job_type": "video_generation",
            "owner_uid": owner_uid,
            "project_id": project_id,
            "prompt": prompt,
            "visual_style": visual_style,
            "asset_source": asset_source,
            "reference_image_uri": reference_image_uri,
            "character": character,
            "duration_seconds": duration_seconds,
            "orientation": orientation,
        }
        publisher = _publisher()
        publisher.publish(
            publisher.topic_path(cloud_project, topic_name),
            json.dumps(event, ensure_ascii=False).encode("utf-8"),
            job_id=job_id,
        ).result(timeout=15)
    except Exception as exc:
        document["status"] = "failed"
        document["error"] = f"Could not submit video job: {exc}"
        document["updated_at"] = _now()
        try:
            if blob is not None:
                blob.upload_from_string(json.dumps(document, ensure_ascii=False), content_type="application/json")
        except Exception:
            pass
        raise MediaJobError(document["error"]) from exc
    return document
