"""Authenticated project, media-library and video-generation APIs."""
from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, SecretStr

from .auth import get_current_user
from . import user_storage
from .media_jobs import MediaJobError, submit_video_generation
from .production_service import (
    ProductionError,
    get_production,
    list_productions,
    request_cancel,
    request_pause,
    resume_production,
    submit_production,
)
from . import project_database
from . import renderer_control

router = APIRouter(prefix="/api", tags=["workspace"])


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    script: str = Field(default="", max_length=500_000)


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    script: str | None = Field(default=None, max_length=500_000)
    assignments: dict[str, dict[str, Any]] | None = None


class SubtitleTranslationKeyRequest(BaseModel):
    api_key: SecretStr


class CinemaDirectorApiKeyRequest(BaseModel):
    api_key: SecretStr



class UploadSessionRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=180)
    content_type: str = Field(min_length=1, max_length=120)
    size_bytes: int = Field(gt=0, le=8 * 1024 * 1024 * 1024)
    media_type: str = Field(pattern=r"^(audio|video|image|document|model)$")
    title: str = Field(default="", max_length=180)
    script_text: str = Field(default="", max_length=500_000)


class VideoRequest(BaseModel):
    project_id: str = Field(default="default", min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    prompt: str = Field(min_length=20, max_length=4000)
    visual_style: str = Field(default="realistic", pattern=r"^(realistic|3d|2d)$")
    asset_source: str = Field(default="upload", pattern=r"^(upload|generate)$")
    reference_asset_id: str | None = Field(default=None, pattern=r"^[A-Fa-f0-9]{32}$")
    character_id: str | None = Field(default=None, pattern=r"^[A-Fa-f0-9]{32}$")
    background_asset_id: str | None = Field(default=None, pattern=r"^[A-Fa-f0-9]{32}$")
    duration_seconds: int = Field(default=5, ge=5, le=10)
    orientation: str = Field(default="landscape", pattern=r"^(landscape|portrait)$")




class SpatialAudioCueRequest(BaseModel):
    asset_id: str = Field(pattern=r"^[A-Fa-f0-9]{32}$")
    start_seconds: float = Field(default=0, ge=0, le=43_200)
    duration_seconds: float | None = Field(default=None, gt=0, le=43_200)
    from_azimuth: float = Field(default=0, ge=-180, le=180)
    to_azimuth: float = Field(default=0, ge=-180, le=180)
    gain_db: float = Field(default=0, ge=-60, le=12)
    fade_in_ms: int = Field(default=0, ge=0, le=30_000)
    fade_out_ms: int = Field(default=0, ge=0, le=30_000)
    lfe_send: float = Field(default=0, ge=0, le=1)
    mode: str = Field(default="point", pattern=r"^(point|ambience|stereo_bed)$")


class ProductionRequest(BaseModel):
    project_id: str = Field(default="default", min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    script: str = Field(default="", max_length=500_000)
    engine: str = Field(default="conventional", pattern=r"^(conventional|ai)$")
    visual_style: str = Field(default="realistic", pattern=r"^(realistic|3d|2d)$")
    shot_duration: int = Field(default=8, ge=5, le=10)
    orientation: str = Field(default="landscape", pattern=r"^(landscape|portrait)$")
    resolution: str = Field(default="720p", pattern=r"^(720p|1080p|2k_dci|qhd|4k_uhd|4k_dci)$")
    frame_rate: int = Field(default=24, ge=24, le=60)
    aspect_ratio: str = Field(default="16:9", pattern=r"^(1\.43|1\.90|2\.39|16:9)$")
    fit_mode: str = Field(default="fit", pattern=r"^(fit|fill)$")
    video_codec: str = Field(default="h264", pattern=r"^(h264|hevc)$")
    audio_profile: str = Field(default="stereo_aac", pattern=r"^(dual_ac3|stereo_aac|surround_ac3|wav_master)$")
    subtitle_languages: list[str] = Field(default_factory=lambda: ["en-IN", "te-IN"], min_length=1, max_length=23)
    audio_asset_id: str | None = Field(default=None, pattern=r"^[A-Fa-f0-9]{32}$")
    audio_cues: list[SpatialAudioCueRequest] = Field(default_factory=list, max_length=80)
    main_audio_azimuth: float = Field(default=0, ge=-180, le=180)
    character_id: str | None = Field(default=None, pattern=r"^[A-Fa-f0-9]{32}$")
    background_asset_id: str | None = Field(default=None, pattern=r"^[A-Fa-f0-9]{32}$")
    character_model_assets: dict[str, str] = Field(default_factory=dict, max_length=12)
    director_mode: str = Field(default="rules", pattern=r"^(rules|ai)$")


def _upload_size(file: UploadFile) -> int:
    file.file.seek(0, 2)
    size = file.file.tell()
    file.file.seek(0)
    return size


def _stream_response(stream, content_type: str, size: int, filename: str | None = None):
    import urllib.parse
    headers = {
        "Cache-Control": "private, no-store",
        "Content-Length": str(size),
        "X-Content-Type-Options": "nosniff",
    }
    if filename:
        safe = filename.replace('"', "").replace("\r", "").replace("\n", "")
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{urllib.parse.quote(safe)}"
    return StreamingResponse(stream, media_type=content_type, headers=headers)


@router.get("/settings/subtitle-translation")
def get_subtitle_translation_settings(user: dict = Depends(get_current_user)):
    """Return credential status only. The saved API key is never returned to the browser."""
    if not project_database.enabled():
        raise HTTPException(
            status_code=503,
            detail="Secure API-key storage requires the Firestore backend.",
        )
    try:
        configured = bool(project_database.get_subtitle_translation_api_key(user["uid"]))
        return {"configured": configured}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Could not read private subtitle settings.") from exc


@router.put("/settings/subtitle-translation")
def save_subtitle_translation_settings(
    request: SubtitleTranslationKeyRequest,
    user: dict = Depends(get_current_user),
):
    if not project_database.enabled():
        raise HTTPException(
            status_code=503,
            detail="Secure API-key storage requires the Firestore backend.",
        )
    api_key = request.api_key.get_secret_value().strip()
    if len(api_key) < 8 or len(api_key) > 512:
        raise HTTPException(status_code=422, detail="Sarvam API key must contain 8–512 characters.")
    try:
        project_database.set_subtitle_translation_api_key(user["uid"], api_key)
        return {"configured": True, "message": "Sarvam Translate key saved."}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Could not save the private subtitle setting.") from exc


@router.delete("/settings/subtitle-translation")
def remove_subtitle_translation_settings(user: dict = Depends(get_current_user)):
    if not project_database.enabled():
        raise HTTPException(
            status_code=503,
            detail="Secure API-key storage requires the Firestore backend.",
        )
    try:
        project_database.delete_subtitle_translation_api_key(user["uid"])
        return {"configured": False}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Could not remove the private subtitle setting.") from exc


@router.get("/settings/cinema-director")
def get_cinema_director_settings(user: dict = Depends(get_current_user)):
    """Expose only credential status and the configured model name."""
    if not project_database.enabled():
        raise HTTPException(status_code=503, detail="Private AI Director settings require Firestore.")
    try:
        from .cinema_director import director_model
        return {
            "configured": bool(project_database.get_cinema_director_api_key(user["uid"])),
            "provider": "Google Gemini",
            "model": director_model(),
        }
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Could not read private AI Director settings.") from exc


@router.put("/settings/cinema-director")
def save_cinema_director_settings(
    request: CinemaDirectorApiKeyRequest,
    user: dict = Depends(get_current_user),
):
    if not project_database.enabled():
        raise HTTPException(status_code=503, detail="Private AI Director settings require Firestore.")
    api_key = request.api_key.get_secret_value().strip()
    if len(api_key) < 8 or len(api_key) > 512:
        raise HTTPException(status_code=422, detail="Gemini API key must contain 8–512 characters.")
    try:
        project_database.set_cinema_director_api_key(user["uid"], api_key)
        return {"configured": True, "message": "Gemini AI Director key saved privately."}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Could not save the private AI Director key.") from exc


@router.delete("/settings/cinema-director")
def remove_cinema_director_settings(user: dict = Depends(get_current_user)):
    if not project_database.enabled():
        raise HTTPException(status_code=503, detail="Private AI Director settings require Firestore.")
    try:
        project_database.delete_cinema_director_api_key(user["uid"])
        return {"configured": False}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Could not remove the private AI Director key.") from exc



@router.post("/settings/cinema-director/test")
def test_cinema_director_connection(user: dict = Depends(get_current_user)):
    """Test the stored Gemini key without accepting or returning secret material."""
    if not project_database.enabled():
        raise HTTPException(status_code=503, detail="Private AI Director settings require Firestore.")
    try:
        api_key = project_database.get_cinema_director_api_key(user["uid"])
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Could not read the private AI Director key.") from exc
    if not api_key:
        raise HTTPException(status_code=409, detail="Save a Gemini API key before testing the connection.")

    from .cinema_director import CinemaDirectorError, verify_director_connection
    try:
        return verify_director_connection(api_key)
    except CinemaDirectorError as exc:
        message = str(exc)
        lowered = message.lower()
        if "rejected the saved api key" in lowered:
            status_code = 401
        elif "rate limit" in lowered or "quota" in lowered:
            status_code = 429
        elif "model is unavailable" in lowered:
            status_code = 422
        elif "timed out" in lowered:
            status_code = 504
        elif "could not reach" in lowered:
            status_code = 503
        else:
            status_code = 502
        raise HTTPException(status_code=status_code, detail=message) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Gemini connection check failed unexpectedly.") from exc


@router.post("/projects", status_code=201)
def create_project(request: ProjectCreate, user: dict = Depends(get_current_user)):
    try:
        return user_storage.create_project(user["uid"], request.name, request.script)
    except user_storage.UserStorageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects")
def list_projects(user: dict = Depends(get_current_user)):
    try:
        return {"projects": user_storage.list_projects(user["uid"])}
    except user_storage.UserStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/projects/{project_id}")
def get_project(project_id: str, user: dict = Depends(get_current_user)):
    try:
        return user_storage.get_project(user["uid"], project_id)
    except user_storage.UserStorageError as exc:
        status = 404 if "not found" in str(exc).lower() else 503
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.put("/projects/{project_id}")
def update_project(project_id: str, request: ProjectUpdate, user: dict = Depends(get_current_user)):
    try:
        return user_storage.update_project(
            user["uid"], project_id, request.model_dump(exclude_unset=True)
        )
    except user_storage.UserStorageError as exc:
        status = 404 if "not found" in str(exc).lower() else 422
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.delete("/projects/{project_id}")
def delete_project(project_id: str, user: dict = Depends(get_current_user)):
    try:
        return user_storage.delete_project(user["uid"], project_id)
    except user_storage.UserStorageError as exc:
        status = 404 if "not found" in str(exc).lower() else 503
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.post("/projects/{project_id}/media", status_code=201)
async def upload_media(
    project_id: str,
    file: UploadFile = File(...),
    media_type: str = Form(...),
    title: str = Form(default=""),
    script_text: str = Form(default=""),
    user: dict = Depends(get_current_user),
):
    try:
        record = await __import__("starlette.concurrency", fromlist=["run_in_threadpool"]).run_in_threadpool(
            user_storage.upload_media,
            user["uid"], project_id, file.file, file.filename or "upload",
            file.content_type or "", _upload_size(file), media_type, title, script_text,
        )
        return record
    except user_storage.UserStorageError as exc:
        status = 413 if "limit" in str(exc).lower() or "size" in str(exc).lower() else 422
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    finally:
        await file.close()




@router.post("/projects/{project_id}/media/upload-session", status_code=201)
def create_media_upload_session(
    project_id: str,
    request: UploadSessionRequest,
    http_request: Request,
    user: dict = Depends(get_current_user),
):
    try:
        return user_storage.create_resumable_upload_session(
            user["uid"],
            project_id,
            request.filename,
            request.content_type,
            request.size_bytes,
            request.media_type,
            request.title,
            request.script_text,
            http_request.headers.get("origin"),
        )
    except user_storage.UserStorageError as exc:
        status = 413 if "limit" in str(exc).lower() or "size" in str(exc).lower() else 422
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.post("/projects/{project_id}/media/{asset_id}/complete-upload", status_code=201)
def finalize_media_upload(project_id: str, asset_id: str, user: dict = Depends(get_current_user)):
    try:
        return user_storage.complete_resumable_upload(user["uid"], project_id, asset_id)
    except user_storage.UserStorageError as exc:
        status = 404 if "not found" in str(exc).lower() else 422
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.get("/projects/{project_id}/media")
def list_project_media(
    project_id: str,
    media_type: str | None = None,
    user: dict = Depends(get_current_user),
):
    try:
        return {"items": user_storage.list_media(user["uid"], project_id, media_type)}
    except user_storage.UserStorageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/media/{asset_id}")
def get_project_media(project_id: str, asset_id: str, user: dict = Depends(get_current_user)):
    try:
        return user_storage.get_media(user["uid"], project_id, asset_id)
    except user_storage.UserStorageError as exc:
        status = 404 if "not found" in str(exc).lower() else 422
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.get("/projects/{project_id}/media/{asset_id}/content")
def stream_project_media(
    project_id: str,
    asset_id: str,
    download: bool = False,
    user: dict = Depends(get_current_user),
):
    try:
        stream, record = user_storage.stream_media(user["uid"], project_id, asset_id)
        return _stream_response(
            stream, record["content_type"], record["size_bytes"],
            record["filename"] if download else None,
        )
    except user_storage.UserStorageError as exc:
        status = 404 if "not found" in str(exc).lower() else 403
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.get("/projects/{project_id}/media/{asset_id}/script")
def get_media_script(project_id: str, asset_id: str, user: dict = Depends(get_current_user)):
    try:
        return {"text": user_storage.get_script_text(user["uid"], project_id, asset_id)}
    except user_storage.UserStorageError as exc:
        status = 404 if "not found" in str(exc).lower() else 422
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.delete("/projects/{project_id}/media/{asset_id}")
def delete_project_media(project_id: str, asset_id: str, user: dict = Depends(get_current_user)):
    try:
        return user_storage.delete_media(user["uid"], project_id, asset_id)
    except user_storage.UserStorageError as exc:
        status = 404 if "not found" in str(exc).lower() else 503
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.post("/projects/{project_id}/characters/reference", status_code=201)
async def upload_character_reference(
    project_id: str,
    file: UploadFile = File(...),
    character_name: str = Form(...),
    description: str = Form(default=""),
    visual_style: str = Form(default="realistic"),
    user: dict = Depends(get_current_user),
):
    if visual_style not in {"realistic", "3d", "2d"}:
        raise HTTPException(status_code=422, detail="Choose realistic, 3D or 2D character appearance.")
    try:
        run = __import__("starlette.concurrency", fromlist=["run_in_threadpool"]).run_in_threadpool
        character = await run(
            user_storage.save_character_reference,
            user["uid"], project_id, file.file, file.filename or "character-reference",
            file.content_type or "", _upload_size(file), character_name, description, visual_style,
        )
        return character
    except user_storage.UserStorageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()


@router.get("/projects/{project_id}/characters")
def list_project_characters(project_id: str, user: dict = Depends(get_current_user)):
    try:
        return {"characters": user_storage.list_characters(user["uid"], project_id)}
    except user_storage.UserStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/projects/{project_id}/characters/{character_id}/image")
def stream_character_image(project_id: str, character_id: str, user: dict = Depends(get_current_user)):
    try:
        character = user_storage.get_character(user["uid"], project_id, character_id)
        stream, details = user_storage.stream_gcs_uri(user["uid"], character["canonical_image_uri"])
        return _stream_response(stream, details["content_type"], details["size"])
    except user_storage.UserStorageError as exc:
        status = 404 if "not found" in str(exc).lower() else 403
        raise HTTPException(status_code=status, detail=str(exc)) from exc




@router.post("/productions", status_code=202)
def create_movie_production(request: ProductionRequest, user: dict = Depends(get_current_user)):
    try:
        if not project_database.enabled():
            raise HTTPException(
                status_code=503,
                detail="Long-form production requires Firestore. Set STUDIOVOICE_DATABASE_BACKEND=firestore and deploy the updated API.",
            )
        project = user_storage.ensure_project(user["uid"], request.project_id)
        script = request.script.strip() or project.get("script", "").strip()
        if not script:
            raise HTTPException(status_code=422, detail="Save or upload a screenplay before starting production.")
        if request.script.strip():
            user_storage.update_project(user["uid"], request.project_id, {"script": script})
        job = submit_production(
            owner_uid=user["uid"],
            project_id=request.project_id,
            script=script,
            engine=request.engine,
            visual_style=request.visual_style,
            director_mode=request.director_mode,
            shot_duration=request.shot_duration,
            orientation=request.orientation,
            resolution=request.resolution,
            frame_rate=request.frame_rate,
            aspect_ratio=request.aspect_ratio,
            fit_mode=request.fit_mode,
            video_codec=request.video_codec,
            audio_profile=request.audio_profile,
            subtitle_languages=request.subtitle_languages,
            audio_asset_id=request.audio_asset_id,
            audio_cues=[cue.model_dump() for cue in request.audio_cues],
            main_audio_azimuth=request.main_audio_azimuth,
            character_id=request.character_id,
            background_asset_id=request.background_asset_id,
            character_model_assets=request.character_model_assets,
        )
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "engine": job["engine"],
            "scenes_total": job["scenes_total"],
            "shots_total": job["shots_total"],
            "estimated_total_seconds": job["estimated_total_seconds"],
            "status_url": f"/api/productions/{job['job_id']}",
        }
    except (ProductionError, user_storage.UserStorageError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/productions")
def list_movie_productions(project_id: str, user: dict = Depends(get_current_user)):
    try:
        if not project_database.enabled():
            return {"items": []}
        return {"items": list_productions(user["uid"], project_id)}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Could not list production jobs: {exc}") from exc


@router.get("/productions/{job_id}")
def movie_production_status(
    job_id: str,
    details: bool = False,
    user: dict = Depends(get_current_user),
):
    try:
        return get_production(job_id, user["uid"], include_shots=details)
    except ProductionError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class ProductionResumeRequest(BaseModel):
    include_subtitles: bool | None = None


@router.post("/productions/{job_id}/cancel")
def cancel_movie_production(job_id: str, user: dict = Depends(get_current_user)):
    try:
        return request_cancel(job_id, user["uid"])
    except ProductionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/productions/{job_id}/pause")
def pause_movie_production(job_id: str, user: dict = Depends(get_current_user)):
    try:
        return request_pause(job_id, user["uid"])
    except ProductionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/productions/{job_id}/resume")
def resume_movie_production(
    job_id: str,
    request: ProductionResumeRequest | None = None,
    user: dict = Depends(get_current_user),
):
    try:
        include_subtitles = request.include_subtitles if request else None
        return resume_production(job_id, user["uid"], include_subtitles=include_subtitles)
    except ProductionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/video/generate", status_code=202)
def create_video_job(request: VideoRequest, user: dict = Depends(get_current_user)):
    try:
        user_storage.ensure_project(user["uid"], request.project_id)
        reference_uri = None
        if request.asset_source == "upload":
            if request.reference_asset_id:
                media = user_storage.get_media(user["uid"], request.project_id, request.reference_asset_id)
                if media["media_type"] != "image":
                    raise HTTPException(status_code=422, detail="Choose an uploaded character reference image.")
                reference_uri = media["gs_uri"]
            elif request.character_id:
                character = user_storage.get_character(user["uid"], request.project_id, request.character_id)
                reference_uri = character["canonical_image_uri"]
            else:
                raise HTTPException(status_code=422, detail="Select an uploaded image or a saved character reference.")
        elif request.character_id:
            character = user_storage.get_character(user["uid"], request.project_id, request.character_id)
            if character.get("visual_style") != request.visual_style:
                raise HTTPException(status_code=422, detail="Character style does not match the selected video style.")
            reference_uri = character["canonical_image_uri"]

        job = submit_video_generation(
            owner_uid=user["uid"],
            project_id=request.project_id,
            prompt=request.prompt,
            visual_style=request.visual_style,
            asset_source=request.asset_source,
            reference_image_uri=reference_uri,
            character_id=request.character_id,
            duration_seconds=request.duration_seconds,
            orientation=request.orientation,
        )
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "job_type": job["job_type"],
            "status_url": f"/api/media-jobs/{job['job_id']}",
        }
    except (MediaJobError, user_storage.UserStorageError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/projects/{project_id}/media/{asset_id}/signed-url")
def media_signed_url(
    project_id: str,
    asset_id: str,
    download: bool = False,
    user: dict = Depends(get_current_user),
):
    try:
        return user_storage.signed_media_url(user["uid"], project_id, asset_id, download)
    except user_storage.UserStorageError as exc:
        status = 404 if "not found" in str(exc).lower() else 503
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.get("/renderer/status")
def renderer_status(user: dict = Depends(get_current_user)):
    try:
        return renderer_control.get_renderer_status()
    except renderer_control.RendererControlError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/renderer/start")
def start_renderer(user: dict = Depends(get_current_user)):
    try:
        return renderer_control.control_renderer("start")
    except renderer_control.RendererControlError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/renderer/stop")
def stop_renderer(user: dict = Depends(get_current_user)):
    try:
        return renderer_control.control_renderer("stop")
    except renderer_control.RendererControlError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
