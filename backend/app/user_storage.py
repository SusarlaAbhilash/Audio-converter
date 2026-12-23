"""User-scoped projects and persistent media backed by private Cloud Storage."""
from __future__ import annotations

import json
import mimetypes
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Iterator

from .media_jobs import MediaJobError, _storage_client, _configuration
from . import project_database

MEDIA_PREFIX = "media"
PROJECT_FILE = "project.json"
MAX_AUDIO_BYTES = 500 * 1024 * 1024
MAX_VIDEO_BYTES = 8 * 1024 * 1024 * 1024
MAX_IMAGE_BYTES = 25 * 1024 * 1024
MAX_MODEL_BYTES = 500 * 1024 * 1024


class UserStorageError(RuntimeError):
    """Raised for user-owned object, project and media errors."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _segment(value: str, label: str = "ID") -> str:
    value = str(value or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise UserStorageError(f"Invalid {label}.")
    return value


def _bucket():
    _, _, bucket_name = _configuration()
    return _storage_client().bucket(bucket_name)


def _user_root(uid: str) -> str:
    uid = _segment(uid, "user ID")
    return f"studiovoice/users/{uid}"


def _project_root(uid: str, project_id: str) -> str:
    return f"{_user_root(uid)}/projects/{_segment(project_id, 'project ID')}"


def _project_blob(uid: str, project_id: str):
    return _bucket().blob(f"{_project_root(uid, project_id)}/{PROJECT_FILE}")


def create_project(uid: str, name: str, script: str = "") -> dict[str, Any]:
    name = (name or "").strip()
    if not name or len(name) > 120:
        raise UserStorageError("Project name must contain 1–120 characters.")
    if len(script) > 500_000:
        raise UserStorageError("Project screenplay exceeds 500,000 characters.")
    project_id = uuid.uuid4().hex
    now = _now()
    document = {
        "project_id": project_id,
        "user_id": _segment(uid, "user ID"),
        "name": name,
        "script": script,
        "assignments": {},
        "created_at": now,
        "updated_at": now,
    }
    try:
        if project_database.enabled():
            project_database.create_project(document)
        else:
            _project_blob(uid, project_id).upload_from_string(
                json.dumps(document, ensure_ascii=False),
                content_type="application/json",
                if_generation_match=0,
            )
    except Exception as exc:
        raise UserStorageError(f"Could not create project: {exc}") from exc
    return document


def ensure_project(uid: str, project_id: str = "default") -> dict[str, Any]:
    project_id = _segment(project_id, "project ID")
    if project_database.enabled():
        try:
            existing = project_database.get_project(uid, project_id)
            if existing:
                return existing
            now = _now()
            document = {
                "project_id": project_id, "user_id": _segment(uid, "user ID"),
                "name": "My Studio" if project_id == "default" else "Untitled Project",
                "script": "", "assignments": {}, "storage_bytes": 0,
                "created_at": now, "updated_at": now,
            }
            project_database.create_project(document)
            return document
        except Exception as exc:
            raise UserStorageError(f"Could not open project: {exc}") from exc
    blob = _project_blob(uid, project_id)
    try:
        if blob.exists():
            return json.loads(blob.download_as_text())
        now = _now()
        document = {
            "project_id": project_id,
            "user_id": _segment(uid, "user ID"),
            "name": "My Studio" if project_id == "default" else "Untitled Project",
            "script": "",
            "assignments": {},
            "created_at": now,
            "updated_at": now,
        }
        blob.upload_from_string(
            json.dumps(document, ensure_ascii=False),
            content_type="application/json",
            if_generation_match=0,
        )
        return document
    except Exception as exc:
        raise UserStorageError(f"Could not open project: {exc}") from exc


def list_projects(uid: str) -> list[dict[str, Any]]:
    if project_database.enabled():
        try:
            return project_database.list_projects(uid)
        except Exception as exc:
            raise UserStorageError(f"Could not list projects: {exc}") from exc
    prefix = f"{_user_root(uid)}/projects/"
    try:
        results = []
        for blob in _bucket().list_blobs(prefix=prefix):
            if blob.name.endswith(f"/{PROJECT_FILE}"):
                try:
                    results.append(json.loads(blob.download_as_text()))
                except (ValueError, UnicodeDecodeError):
                    continue
        results.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
        return results
    except Exception as exc:
        raise UserStorageError(f"Could not list projects: {exc}") from exc


def get_project(uid: str, project_id: str) -> dict[str, Any]:
    if project_database.enabled():
        try:
            document = project_database.get_project(uid, project_id)
            if not document or document.get("user_id") != _segment(uid, "user ID"):
                raise UserStorageError("Project was not found.")
            return document
        except UserStorageError:
            raise
        except Exception as exc:
            raise UserStorageError(f"Could not read project: {exc}") from exc
    blob = _project_blob(uid, project_id)
    try:
        if not blob.exists():
            raise UserStorageError("Project was not found.")
        document = json.loads(blob.download_as_text())
        if document.get("user_id") != _segment(uid, "user ID"):
            raise UserStorageError("Project was not found.")
        return document
    except UserStorageError:
        raise
    except Exception as exc:
        raise UserStorageError(f"Could not read project: {exc}") from exc


def update_project(uid: str, project_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    allowed = {"name", "script", "assignments"}
    if set(updates) - allowed:
        raise UserStorageError("Unsupported project update.")
    current = get_project(uid, project_id)
    if "name" in updates:
        name = str(updates["name"]).strip()
        if not name or len(name) > 120:
            raise UserStorageError("Project name must contain 1–120 characters.")
        current["name"] = name
    if "script" in updates:
        script = str(updates["script"])
        if len(script) > 500_000:
            raise UserStorageError("Project screenplay exceeds 500,000 characters.")
        current["script"] = script
    if "assignments" in updates:
        if not isinstance(updates["assignments"], dict):
            raise UserStorageError("Character assignments must be an object.")
        current["assignments"] = updates["assignments"]
    current["updated_at"] = _now()
    try:
        if project_database.enabled():
            return project_database.update_project(uid, project_id, updates)
        _project_blob(uid, project_id).upload_from_string(
            json.dumps(current, ensure_ascii=False),
            content_type="application/json",
        )
        return current
    except Exception as exc:
        raise UserStorageError(f"Could not save project: {exc}") from exc


def _media_manifest(uid: str, project_id: str, asset_id: str):
    root = _project_root(uid, project_id)
    return _bucket().blob(f"{root}/{MEDIA_PREFIX}/{_segment(asset_id, 'media ID')}.json")


def upload_media(
    uid: str,
    project_id: str,
    file_obj: BinaryIO,
    filename: str,
    content_type: str,
    size: int,
    media_type: str,
    title: str = "",
    script_text: str = "",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    project = ensure_project(uid, project_id)
    project_id = project["project_id"]
    if media_type not in {"audio", "video", "image", "document", "model"}:
        raise UserStorageError("Media type must be audio, video, image, document or model.")
    limits = {
        "audio": MAX_AUDIO_BYTES,
        "video": MAX_VIDEO_BYTES,
        "image": MAX_IMAGE_BYTES,
        "document": 20 * 1024 * 1024,
        "model": MAX_MODEL_BYTES,
    }
    if size <= 0 or size > limits[media_type]:
        raise UserStorageError(f"File size is invalid or exceeds the {limits[media_type] // (1024 * 1024)} MB limit.")
    allowed = {
        "audio": {"audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/mp4", "audio/aac", "audio/ogg", "audio/webm", "audio/flac"},
        "video": {"video/mp4", "video/webm", "video/quicktime", "video/x-matroska", "video/mpeg"},
        "image": {"image/jpeg", "image/png", "image/webp"},
        "document": {"text/plain", "text/markdown", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
        "model": {"model/gltf-binary", "model/gltf+json", "application/octet-stream", "application/x-fbx"},
    }
    supplied_type = (content_type or "").split(";")[0].lower()
    detected_type = mimetypes.guess_type(filename)[0]
    content_type = detected_type if supplied_type in {"", "application/octet-stream"} and detected_type else (supplied_type or "application/octet-stream")
    if content_type not in allowed[media_type]:
        raise UserStorageError(f"Unsupported {media_type} file format: {content_type}.")
    if media_type == "document" and script_text:
        raise UserStorageError("Provide either a document file or screenplay text, not both.")
    if len(script_text) > 500_000:
        raise UserStorageError("Attached screenplay text exceeds 500,000 characters.")

    safe_name = Path(filename or "upload").name.replace("\\", "_").replace("/", "_")[:180]
    suffix = Path(safe_name).suffix.lower()
    if media_type == "model" and suffix not in {".glb", ".gltf", ".fbx"}:
        raise UserStorageError("3D model uploads must use GLB, glTF or FBX files.")
    if not suffix:
        suffix = mimetypes.guess_extension(content_type) or ".bin"
    asset_id = uuid.uuid4().hex
    now = _now()
    prefix = f"{_project_root(uid, project_id)}/{MEDIA_PREFIX}/{asset_id}"
    object_name = f"{prefix}{suffix}"
    script_object = f"{prefix}.script.txt" if script_text else None
    bucket = _bucket()
    media_blob = bucket.blob(object_name)
    try:
        file_obj.seek(0)
        media_blob.upload_from_file(file_obj, rewind=True, size=size, content_type=content_type, timeout=1800)
        use_db = project_database.enabled()
        if script_object and not use_db:
            bucket.blob(script_object).upload_from_string(script_text, content_type="text/plain; charset=utf-8")
        record = {
            "asset_id": asset_id,
            "project_id": project_id,
            "user_id": _segment(uid, "user ID"),
            "media_type": media_type,
            "filename": safe_name,
            "title": (title or safe_name).strip()[:180],
            "content_type": content_type,
            "size_bytes": size,
            "object_name": object_name,
            "gs_uri": f"gs://{bucket.name}/{object_name}",
            "script_object": script_object if not use_db else None,
            "script_text": script_text if use_db else "",
            "has_script": bool(script_text),
            "created_at": now,
            "updated_at": now,
            "metadata": metadata or {},
        }
        if use_db:
            project_database.record_asset_usage(uid, project_id, size)
            project_database.create_media(uid, project_id, record)
        else:
            _media_manifest(uid, project_id, asset_id).upload_from_string(
                json.dumps(record, ensure_ascii=False),
                content_type="application/json",
                if_generation_match=0,
            )
        update_project(uid, project_id, {"name": project.get("name", "My Studio")})
        if use_db:
            record.pop("script_text", None)
        return record
    except Exception as exc:
        try:
            media_blob.delete()
        except Exception:
            pass
        try:
            if project_database.enabled():
                project_database.delete_media(uid, project_id, asset_id)
                project_database.record_asset_usage(uid, project_id, -int(size))
        except Exception:
            pass
        raise UserStorageError(f"Could not save media to the project library: {exc}") from exc


def save_generated_media(
    uid: str,
    project_id: str,
    local_path: str | Path,
    filename: str,
    content_type: str,
    media_type: str,
    title: str,
    metadata: dict[str, Any] | None = None,
    script_text: str = "",
) -> dict[str, Any]:
    path = Path(local_path)
    if not path.is_file():
        raise UserStorageError("Generated media file does not exist.")
    with path.open("rb") as stream:
        return upload_media(
            uid, project_id, stream, filename, content_type, path.stat().st_size,
            media_type, title=title, script_text=script_text, metadata=metadata,
        )


def list_media(uid: str, project_id: str, media_type: str | None = None) -> list[dict[str, Any]]:
    if media_type not in {None, "audio", "video", "image", "document", "model"}:
        raise UserStorageError("Invalid media type filter.")
    if project_database.enabled():
        try:
            return project_database.list_media(uid, project_id, media_type)
        except Exception as exc:
            raise UserStorageError(f"Could not list media: {exc}") from exc
    prefix = f"{_project_root(uid, project_id)}/{MEDIA_PREFIX}/"
    try:
        results = []
        for blob in _bucket().list_blobs(prefix=prefix):
            if not blob.name.endswith(".json") or "/upload_sessions/" in blob.name:
                continue
            try:
                record = json.loads(blob.download_as_text())
            except (ValueError, UnicodeDecodeError):
                continue
            if record.get("user_id") != _segment(uid, "user ID"):
                continue
            if media_type is None or record.get("media_type") == media_type:
                results.append(record)
        results.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        return results
    except Exception as exc:
        raise UserStorageError(f"Could not list media: {exc}") from exc


def get_media(uid: str, project_id: str, asset_id: str) -> dict[str, Any]:
    if project_database.enabled():
        try:
            record = project_database.get_media(uid, project_id, asset_id)
            if not record or record.get("user_id") != _segment(uid, "user ID"):
                raise UserStorageError("Media item was not found.")
            return record
        except UserStorageError:
            raise
        except Exception as exc:
            raise UserStorageError(f"Could not read media item: {exc}") from exc
    manifest = _media_manifest(uid, project_id, asset_id)
    try:
        if not manifest.exists():
            raise UserStorageError("Media item was not found.")
        record = json.loads(manifest.download_as_text())
        if record.get("user_id") != _segment(uid, "user ID"):
            raise UserStorageError("Media item was not found.")
        return record
    except UserStorageError:
        raise
    except Exception as exc:
        raise UserStorageError(f"Could not read media item: {exc}") from exc


def stream_media(uid: str, project_id: str, asset_id: str) -> tuple[Iterator[bytes], dict[str, Any]]:
    record = get_media(uid, project_id, asset_id)
    blob = _bucket().blob(record["object_name"])
    if not blob.exists():
        raise UserStorageError("Media file was not found in Cloud Storage.")

    def chunks() -> Iterator[bytes]:
        with blob.open("rb", chunk_size=8 * 1024 * 1024) as stream:
            while True:
                chunk = stream.read(8 * 1024 * 1024)
                if not chunk:
                    break
                yield chunk
    return chunks(), record


def get_script_text(uid: str, project_id: str, asset_id: str) -> str:
    record = get_media(uid, project_id, asset_id)
    if record.get("script_text"):
        return record["script_text"]
    if not record.get("script_object"):
        raise UserStorageError("No screenplay text is attached to this media item.")
    return _bucket().blob(record["script_object"]).download_as_text()


def _delete_all_generations(bucket, object_name: str) -> int:
    """Permanently remove every live/noncurrent generation for one object name."""
    removed = 0
    for blob in bucket.list_blobs(prefix=object_name, versions=True):
        if blob.name == object_name:
            blob.delete(if_generation_match=blob.generation)
            removed += 1
    return removed


def delete_media(uid: str, project_id: str, asset_id: str) -> dict[str, Any]:
    record = get_media(uid, project_id, asset_id)
    bucket = _bucket()
    names = (
        record.get("object_name"),
        record.get("script_object"),
        f"{_project_root(uid, project_id)}/{MEDIA_PREFIX}/{asset_id}.json",
    )
    removed = 0
    quota_bytes_released = 0
    try:
        # Delete every object generation first. If a cloud deletion fails, leave
        # the Firestore record and quota reservation intact so the user can retry.
        for name in names:
            if name:
                removed += _delete_all_generations(bucket, name)

        if project_database.enabled():
            accounting = project_database.delete_media_and_release_usage(
                uid, project_id, asset_id
            )
            quota_bytes_released = int(accounting.get("quota_bytes_released", 0))

        return {
            "deleted": True,
            "asset_id": asset_id,
            "object_generations_deleted": removed,
            "quota_bytes_released": quota_bytes_released,
        }
    except Exception as exc:
        raise UserStorageError(
            f"Could not permanently delete media or reconcile its storage usage: {exc}"
        ) from exc


def delete_project(uid: str, project_id: str) -> dict[str, Any]:
    root = _project_root(uid, project_id) + "/"
    try:
        existing = get_project(uid, project_id)
        if not existing:
            raise UserStorageError("Project was not found.")
        media_records = list_media(uid, project_id)
        total_bytes = sum(int(item.get("size_bytes", 0)) for item in media_records)
        if project_database.enabled():
            # Delete temporary shot clips and legacy job manifests owned by this project.
            for job in project_database.list_user_jobs(uid, project_id):
                job_id = job.get("job_id", "")
                if job_id:
                    for temp_blob in _bucket().list_blobs(prefix=f"studiovoice-tmp/productions/{job_id}/", versions=True):
                        temp_blob.delete(if_generation_match=temp_blob.generation)
                    legacy_job_blob = _bucket().blob(f"studiovoice/jobs/{job_id}.json")
                    if legacy_job_blob.exists():
                        legacy_job_blob.delete()
            if total_bytes:
                project_database.record_asset_usage(uid, project_id, -total_bytes)
        blobs = list(_bucket().list_blobs(prefix=root, versions=True))
        removed = 0
        for blob in blobs:
            blob.delete(if_generation_match=blob.generation)
            removed += 1
        if project_database.enabled():
            project_database.delete_project(uid, project_id)
        return {"deleted": True, "project_id": project_id, "object_generations_deleted": removed, "media_bytes_released": total_bytes}
    except UserStorageError:
        raise
    except Exception as exc:
        raise UserStorageError(f"Could not delete project: {exc}") from exc


def save_character_reference(
    uid: str,
    project_id: str,
    file_obj: BinaryIO,
    filename: str,
    content_type: str,
    size: int,
    character_name: str,
    description: str,
    style: str,
) -> dict[str, Any]:
    record = upload_media(
        uid, project_id, file_obj, filename, content_type, size,
        "image", title=f"{character_name} — Reference Portrait",
        metadata={"role": "character_reference", "character_name": character_name, "style": style},
    )
    character_id = uuid.uuid4().hex
    character = {
        "character_id": character_id,
        "project_id": record["project_id"],
        "user_id": _segment(uid, "user ID"),
        "name": character_name.strip(),
        "description": description.strip(),
        "visual_style": style,
        "asset_source": "upload",
        "canonical_image_asset_id": record["asset_id"],
        "canonical_image_uri": record["gs_uri"],
        "created_at": _now(),
        "updated_at": _now(),
    }
    if project_database.enabled():
        project_database.save_character(uid, project_id, character)
    else:
        blob = _bucket().blob(f"{_project_root(uid, project_id)}/characters/{character_id}/character.json")
        blob.upload_from_string(json.dumps(character, ensure_ascii=False), content_type="application/json")
    return character


def save_generated_character(uid: str, project_id: str, canonical: dict[str, Any]) -> dict[str, Any]:
    project = ensure_project(uid, project_id)
    character_id = _segment(canonical.get("character_id", ""), "character ID")
    document = {
        **canonical,
        "project_id": project["project_id"],
        "user_id": _segment(uid, "user ID"),
        "visual_style": canonical.get("visual_style", "realistic"),
        "asset_source": "generate",
        "updated_at": _now(),
    }
    if project_database.enabled():
        project_database.save_character(uid, project_id, document)
    else:
        blob = _bucket().blob(f"{_project_root(uid, project_id)}/characters/{character_id}/character.json")
        blob.upload_from_string(json.dumps(document, ensure_ascii=False), content_type="application/json")
    return document


def list_characters(uid: str, project_id: str) -> list[dict[str, Any]]:
    if project_database.enabled():
        try:
            return project_database.list_characters(uid, project_id)
        except Exception as exc:
            raise UserStorageError(f"Could not list characters: {exc}") from exc
    prefix = f"{_project_root(uid, project_id)}/characters/"
    results = []
    for blob in _bucket().list_blobs(prefix=prefix):
        if blob.name.endswith("/character.json"):
            item = json.loads(blob.download_as_text())
            if item.get("user_id") == _segment(uid, "user ID"):
                results.append(item)
    return results


def get_character(uid: str, project_id: str, character_id: str) -> dict[str, Any]:
    if project_database.enabled():
        try:
            document = project_database.get_character(uid, project_id, character_id)
            if not document or document.get("user_id") != _segment(uid, "user ID"):
                raise UserStorageError("Character was not found.")
            return document
        except UserStorageError:
            raise
        except Exception as exc:
            raise UserStorageError(f"Could not read character: {exc}") from exc
    key = f"{_project_root(uid, project_id)}/characters/{_segment(character_id, 'character ID')}/character.json"
    try:
        blob = _bucket().blob(key)
        if not blob.exists():
            raise UserStorageError("Character was not found.")
        document = json.loads(blob.download_as_text())
        if document.get("user_id") != _segment(uid, "user ID"):
            raise UserStorageError("Character was not found.")
        return document
    except UserStorageError:
        raise
    except Exception as exc:
        raise UserStorageError(f"Could not read character: {exc}") from exc


def stream_gcs_uri(uid: str, uri: str) -> tuple[Iterator[bytes], dict[str, Any]]:
    """Stream only an object inside the caller's own project prefix."""
    if not uri.startswith("gs://"):
        raise UserStorageError("Invalid private media reference.")
    _, _, bucket_name = _configuration()
    try:
        _, remainder = uri.split("gs://", 1)
        uri_bucket, object_name = remainder.split("/", 1)
        if uri_bucket != bucket_name or not object_name.startswith(f"{_user_root(uid)}/projects/"):
            raise UserStorageError("Media reference is outside the signed-in user's storage.")
        blob = _bucket().blob(object_name)
        if not blob.exists():
            raise UserStorageError("Media file was not found.")
        details = {"content_type": blob.content_type or "application/octet-stream", "size": blob.size or 0}
        def chunks() -> Iterator[bytes]:
            with blob.open("rb", chunk_size=8 * 1024 * 1024) as stream:
                while True:
                    chunk = stream.read(8 * 1024 * 1024)
                    if not chunk:
                        break
                    yield chunk
        return chunks(), details
    except UserStorageError:
        raise
    except Exception as exc:
        raise UserStorageError(f"Could not stream private media: {exc}") from exc


def find_media(uid: str, asset_id: str) -> tuple[str, dict[str, Any]]:
    """Find one media item only within the signed-in user's project manifests."""
    _segment(asset_id, "media ID")
    for project in list_projects(uid):
        try:
            record = get_media(uid, project["project_id"], asset_id)
            return project["project_id"], record
        except UserStorageError as exc:
            if "not found" in str(exc).lower():
                continue
            raise
    raise UserStorageError("Media item was not found.")


def signed_media_url(uid: str, project_id: str, asset_id: str, download: bool = False) -> dict[str, Any]:
    """Issue a short-lived V4 URL only after checking the media owner manifest."""
    from datetime import timedelta
    import google.auth
    from google.auth.transport.requests import Request

    record = get_media(uid, project_id, asset_id)
    blob = _bucket().blob(record["object_name"])
    try:
        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        if not credentials.valid or not getattr(credentials, "token", None):
            credentials.refresh(Request())
        service_account_email = getattr(credentials, "service_account_email", None)
        if not service_account_email:
            service_account_email = getattr(credentials, "_service_account_email", None)
        if not service_account_email:
            raise UserStorageError("The API runtime identity cannot sign temporary media URLs.")
        url = blob.generate_signed_url(
            version="v4",
            expiration=timedelta(minutes=10),
            method="GET",
            service_account_email=service_account_email,
            access_token=credentials.token,
            response_disposition=(
                "attachment; filename*=UTF-8''" + __import__("urllib.parse", fromlist=["quote"]).quote(record["filename"])
                if download else None
            ),
        )
        return {"url": url, "expires_in": 600, "content_type": record["content_type"], "filename": record["filename"]}
    except UserStorageError:
        raise
    except Exception as exc:
        raise UserStorageError(f"Could not create a temporary media URL: {exc}") from exc


def create_resumable_upload_session(
    uid: str,
    project_id: str,
    filename: str,
    content_type: str,
    size: int,
    media_type: str,
    title: str = "",
    script_text: str = "",
    origin: str | None = None,
) -> dict[str, Any]:
    """Create an owner-scoped GCS resumable session; bytes go browser -> GCS."""
    project = ensure_project(uid, project_id)
    project_id = project["project_id"]
    if media_type not in {"audio", "video", "image", "document", "model"}:
        raise UserStorageError("Media type must be audio, video, image, document or model.")
    limits = {
        "audio": MAX_AUDIO_BYTES,
        "video": MAX_VIDEO_BYTES,
        "image": 25 * 1024 * 1024,
        "document": 20 * 1024 * 1024,
        "model": MAX_MODEL_BYTES,
    }
    if size <= 0 or size > limits[media_type]:
        raise UserStorageError(
            f"File size is invalid or exceeds the {limits[media_type] // (1024 * 1024)} MB limit."
        )
    allowed = {
        "audio": {"audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/mp4", "audio/aac", "audio/ogg", "audio/webm", "audio/flac"},
        "video": {"video/mp4", "video/webm", "video/quicktime", "video/x-matroska", "video/mpeg"},
        "image": {"image/jpeg", "image/png", "image/webp"},
        "document": {"text/plain", "text/markdown", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
        "model": {"model/gltf-binary", "model/gltf+json", "application/octet-stream", "application/x-fbx"},
    }
    content_type = (content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream").split(";")[0].lower()
    if content_type not in allowed[media_type]:
        raise UserStorageError(f"Unsupported {media_type} file format: {content_type}.")
    if media_type == "document" and script_text:
        raise UserStorageError("Provide either a document file or screenplay text, not both.")
    if len(script_text) > 500_000:
        raise UserStorageError("Attached screenplay text exceeds 500,000 characters.")
    safe_name = Path(filename or "upload").name.replace("\\", "_").replace("/", "_")[:180]
    suffix = Path(safe_name).suffix.lower() or mimetypes.guess_extension(content_type) or ".bin"
    if media_type == "model" and suffix not in {".glb", ".gltf", ".fbx"}:
        raise UserStorageError("3D model uploads must use GLB, glTF or FBX files.")
    asset_id = uuid.uuid4().hex
    object_name = f"{_project_root(uid, project_id)}/{MEDIA_PREFIX}/{asset_id}{suffix}"
    pending_name = f"{_project_root(uid, project_id)}/{MEDIA_PREFIX}/upload_sessions/{asset_id}.json"
    pending = {
        "asset_id": asset_id,
        "user_id": _segment(uid, "user ID"),
        "project_id": project_id,
        "media_type": media_type,
        "filename": safe_name,
        "title": (title or safe_name).strip()[:180],
        "content_type": content_type,
        "size_bytes": size,
        "object_name": object_name,
        "script_text": script_text,
        "created_at": _now(),
    }
    try:
        blob = _bucket().blob(object_name)
        upload_url = blob.create_resumable_upload_session(
            content_type=content_type,
            size=size,
            origin=origin,
            if_generation_match=0,
            timeout=60,
        )
        if project_database.enabled():
            project_database.save_upload_session(uid, project_id, asset_id, pending)
        else:
            _bucket().blob(pending_name).upload_from_string(
                json.dumps(pending, ensure_ascii=False),
                content_type="application/json",
                if_generation_match=0,
            )
        return {
            "asset_id": asset_id,
            "project_id": project_id,
            "upload_url": upload_url,
            "method": "PUT",
            "content_type": content_type,
        }
    except Exception as exc:
        raise UserStorageError(f"Could not create a secure upload session: {exc}") from exc


def complete_resumable_upload(uid: str, project_id: str, asset_id: str) -> dict[str, Any]:
    """Finalize a browser-to-GCS upload after verifying its pending owner manifest."""
    project_id = _segment(project_id, "project ID")
    asset_id = _segment(asset_id, "media ID")
    root = _project_root(uid, project_id)
    bucket = _bucket()
    pending_blob = bucket.blob(f"{root}/{MEDIA_PREFIX}/upload_sessions/{asset_id}.json")
    usage_reserved = False
    try:
        if project_database.enabled():
            pending = project_database.get_upload_session(uid, project_id, asset_id)
            if not pending:
                raise UserStorageError("Upload session was not found or has already been completed.")
        else:
            if not pending_blob.exists():
                raise UserStorageError("Upload session was not found or has already been completed.")
            pending = json.loads(pending_blob.download_as_text())
        if pending.get("user_id") != _segment(uid, "user ID") or pending.get("project_id") != project_id:
            raise UserStorageError("Upload session was not found.")
        media_blob = bucket.blob(pending["object_name"])
        if not media_blob.exists():
            raise UserStorageError("The file has not finished uploading to Cloud Storage.")
        media_blob.reload()
        if int(media_blob.size or 0) != int(pending["size_bytes"]):
            raise UserStorageError("Uploaded file size does not match the expected size.")
        if (media_blob.content_type or "").split(";")[0].lower() != pending["content_type"]:
            raise UserStorageError("Uploaded file content type does not match the upload session.")
        script_text = pending.get("script_text", "")
        use_db = project_database.enabled()
        script_object = f"{pending['object_name']}.script.txt" if script_text and not use_db else None
        if script_object:
            bucket.blob(script_object).upload_from_string(
                script_text,
                content_type="text/plain; charset=utf-8",
            )
        record = {
            "asset_id": asset_id,
            "project_id": project_id,
            "user_id": _segment(uid, "user ID"),
            "media_type": pending["media_type"],
            "filename": pending["filename"],
            "title": pending["title"],
            "content_type": pending["content_type"],
            "size_bytes": pending["size_bytes"],
            "object_name": pending["object_name"],
            "gs_uri": f"gs://{bucket.name}/{pending['object_name']}",
            "script_object": script_object,
            "script_text": script_text if use_db else "",
            "has_script": bool(script_text),
            "created_at": pending["created_at"],
            "updated_at": _now(),
            "metadata": {"upload_method": "gcs_resumable"},
        }
        if use_db:
            project_database.record_asset_usage(uid, project_id, int(record["size_bytes"]))
            usage_reserved = True
            project_database.create_media(uid, project_id, record)
            project_database.delete_upload_session(uid, project_id, asset_id)
            record.pop("script_text", None)
        else:
            _media_manifest(uid, project_id, asset_id).upload_from_string(
                json.dumps(record, ensure_ascii=False),
                content_type="application/json",
                if_generation_match=0,
            )
            pending_blob.delete()
        update_project(uid, project_id, {"name": ensure_project(uid, project_id).get("name", "My Studio")})
        return record
    except UserStorageError:
        try:
            media_blob.delete() if "media_blob" in locals() and media_blob is not None else None
            if "script_object" in locals() and script_object:
                bucket.blob(script_object).delete()
            if project_database.enabled():
                project_database.delete_media(uid, project_id, asset_id)
                if usage_reserved:
                    project_database.record_asset_usage(uid, project_id, -int(pending.get("size_bytes", 0)))
                project_database.delete_upload_session(uid, project_id, asset_id)
            elif pending_blob.exists():
                pending_blob.delete()
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            media_blob.delete() if "media_blob" in locals() and media_blob is not None else None
            if "script_object" in locals() and script_object:
                bucket.blob(script_object).delete()
            if project_database.enabled():
                project_database.delete_media(uid, project_id, asset_id)
                if usage_reserved:
                    project_database.record_asset_usage(uid, project_id, -int(pending.get("size_bytes", 0)))
                project_database.delete_upload_session(uid, project_id, asset_id)
            elif pending_blob.exists():
                pending_blob.delete()
        except Exception:
            pass
        raise UserStorageError(f"Could not finalize the Cloud Storage upload: {exc}") from exc
