"""Durable long-form movie production orchestration.

Each scene/shot is a separate Firestore checkpoint and Pub/Sub work item. Browser
sessions are never involved in job execution; workers continue while users log out.
"""
from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from . import project_database, user_storage
from .media_jobs import MediaJobError
from .storyboard import StoryboardError, build_storyboard
from .speech.language import infer_speech_language
from .voices import get_voice
from .subtitles import DEFAULT_SUBTITLE_LANGUAGES, normalize_subtitle_languages
from .cinema_export import normalize_export_profile


class ProductionError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _seconds_since(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        return max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(value)).total_seconds())
    except (TypeError, ValueError):
        return 0.0


def _publisher():
    from google.cloud import pubsub_v1
    return pubsub_v1.PublisherClient()


def _publish_event(event: dict[str, Any]) -> None:
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT_ID")
    topic = os.environ.get("STUDIOVOICE_MEDIA_TOPIC", "studiovoice-media-jobs")
    if not project_id:
        raise ProductionError("GOOGLE_CLOUD_PROJECT is not configured.")
    publisher = _publisher()
    publisher.publish(
        publisher.topic_path(project_id, topic),
        __import__("json").dumps(event, ensure_ascii=False).encode("utf-8"),
        job_id=str(event["job_id"]),
    ).result(timeout=30)


def submit_production(
    *,
    owner_uid: str,
    project_id: str,
    script: str,
    engine: str,
    visual_style: str,
    director_mode: str = "rules",
    shot_duration: int = 8,
    orientation: str = "landscape",
    resolution: str = "720p",
    frame_rate: int = 24,
    aspect_ratio: str = "16:9",
    fit_mode: str = "fit",
    video_codec: str = "h264",
    audio_profile: str = "stereo_aac",
    subtitle_languages: list[str] | None = None,
    audio_asset_id: str | None = None,
    audio_cues: list[dict[str, Any]] | None = None,
    main_audio_azimuth: float = 0.0,
    character_id: str | None = None,
    background_asset_id: str | None = None,
    character_model_assets: dict[str, str] | None = None,
) -> dict[str, Any]:
    if not project_database.enabled():
        raise ProductionError("Set STUDIOVOICE_DATABASE_BACKEND=firestore before starting production jobs.")
    if engine not in {"conventional", "ai"}:
        raise ProductionError("Choose Conventional Cinema or AI Cinema.")
    if visual_style not in {"realistic", "3d", "2d"}:
        raise ProductionError("Visual style must be realistic, 3D or 2D.")
    if director_mode not in {"rules", "ai"}:
        raise ProductionError("Director mode must be AI Director or rule-based.")
    if director_mode == "ai":
        if engine != "conventional" or visual_style != "3d":
            raise ProductionError("AI Director mode currently requires Conventional Cinema with the 3D visual style.")
        try:
            director_key = project_database.get_cinema_director_api_key(owner_uid)
        except Exception as exc:
            raise ProductionError(str(exc)) from exc
        if not director_key:
            raise ProductionError("Save your Gemini API key in Settings before selecting AI Director mode.")
    if shot_duration not in {5, 8, 10}:
        raise ProductionError("Choose a 5, 8 or 10 second shot duration.")
    if orientation not in {"landscape", "portrait"}:
        raise ProductionError("Choose landscape or portrait output.")
    try:
        export_profile = normalize_export_profile(
            resolution=resolution, frame_rate=frame_rate, aspect_ratio=aspect_ratio,
            fit_mode=fit_mode, video_codec=video_codec, audio_profile=audio_profile,
        )
    except ValueError as exc:
        raise ProductionError(str(exc)) from exc
    if engine == "conventional" and visual_style != "3d" and aspect_ratio != "16:9":
        raise ProductionError(
            "True expanded 1.43:1, 1.90:1 or 2.39:1 scene coverage requires AI Cinema outpainting or Conventional 3D camera rendering. "
            "Conventional 2D/2.5D image plates currently support standard 16:9 only; they will not be cropped and labelled as IMAX."
        )
    try:
        selected_subtitle_languages = normalize_subtitle_languages(
            subtitle_languages if subtitle_languages is not None else DEFAULT_SUBTITLE_LANGUAGES,
            allow_empty=True,
        )
    except ValueError as exc:
        raise ProductionError(str(exc)) from exc
    if not script.strip():
        raise ProductionError("Provide a screenplay before starting a movie production.")
    if len(script) > 500_000:
        raise ProductionError("Screenplay exceeds the 500,000-character limit.")

    project = user_storage.ensure_project(owner_uid, project_id)
    project_id = project["project_id"]
    audio_uri = None
    if audio_asset_id:
        audio = user_storage.get_media(owner_uid, project_id, audio_asset_id)
        if audio.get("media_type") != "audio":
            raise ProductionError("The selected soundtrack must be an audio-library item.")
        audio_uri = audio["gs_uri"]
    if not isinstance(main_audio_azimuth, (int, float)) or not -180 <= float(main_audio_azimuth) <= 180:
        raise ProductionError("Main audio position must be between -180 and +180 degrees.")
    prepared_audio_cues = []
    for cue_index, cue in enumerate(audio_cues or []):
        cue_asset_id = str(cue.get("asset_id") or "")
        cue_asset = user_storage.get_media(owner_uid, project_id, cue_asset_id)
        if cue_asset.get("media_type") != "audio":
            raise ProductionError(f"Spatial audio cue {cue_index + 1} must reference an audio-library item.")
        prepared_audio_cues.append({
            **cue,
            "asset_id": cue_asset_id,
            "gs_uri": cue_asset["gs_uri"],
        })
    character_reference_uri = None
    if character_id:
        character = user_storage.get_character(owner_uid, project_id, character_id)
        if engine == "conventional" and visual_style != "3d" and character.get("asset_source") != "upload":
            raise ProductionError("Conventional Cinema 2D/2.5D uses uploaded character artwork; 3D mode can use saved character profiles.")
        if character.get("visual_style") != visual_style:
            raise ProductionError("The selected character uses a different visual style.")
        character_reference_uri = character.get("canonical_image_uri")
    background_uri = None
    if background_asset_id:
        background = user_storage.get_media(owner_uid, project_id, background_asset_id)
        if background.get("media_type") != "image":
            raise ProductionError("Choose an image-library item for the scene background.")
        background_uri = background.get("gs_uri")
    character_refs = {}
    character_profiles = []
    character_model_refs = {}
    saved_characters = user_storage.list_characters(owner_uid, project_id)
    for saved_character in saved_characters:
        if saved_character.get("visual_style") != visual_style:
            continue
        # 3D production can use saved character bible metadata to produce a
        # deterministic actor even before a custom rigged model is uploaded.
        if engine == "conventional" and visual_style != "3d" and saved_character.get("asset_source") != "upload":
            continue
        character_name = str(saved_character.get("name", "")).strip()
        character_key = character_name.upper()
        image_uri = saved_character.get("canonical_image_uri")
        if character_key and image_uri:
            character_refs[character_key] = image_uri
        if character_name:
            character_profiles.append({
                "name": character_name,
                "description": str(saved_character.get("description") or "")[:1200],
            })

    for character_name, asset_id in (character_model_assets or {}).items():
        normalized_name = str(character_name or "").strip().upper()
        if not normalized_name or len(normalized_name) > 80:
            raise ProductionError("Character model mapping contains an invalid character name.")
        if engine != "conventional" or visual_style != "3d":
            raise ProductionError("Rigged 3D character models can only be assigned to Conventional Cinema 3D productions.")
        matching = next((item for item in saved_characters if str(item.get("name", "")).strip().upper() == normalized_name and item.get("visual_style") == "3d"), None)
        if not matching:
            raise ProductionError(f"No saved 3D character named {character_name!r} exists in this project.")
        model = user_storage.get_media(owner_uid, project_id, str(asset_id)) or {}
        if model.get("media_type") != "model":
            raise ProductionError(f"The model assigned to {character_name!r} is not a 3D model-library asset.")
        extension = __import__("pathlib").Path(str(model.get("filename") or "")).suffix.lower()
        if extension not in {".glb", ".gltf", ".fbx"}:
            raise ProductionError(f"Unsupported rigged model format for {character_name!r}. Use GLB, glTF or FBX.")
        character_model_refs[normalized_name] = model["gs_uri"]

    storyboard = build_storyboard(
        script,
        shot_duration=shot_duration,
        max_shots=int(os.environ.get("STUDIOVOICE_MAX_SHOTS", "1200")),
    )
    voice_assignments = project.get("assignments") or {}
    if engine == "ai":
        for scene in storyboard["scenes"]:
            for shot in scene["shots"]:
                speech_text = str(shot.get("dialogue_text") or shot.get("narration_text") or "").strip()
                if not speech_text:
                    continue
                speech_speaker = str(shot.get("speech_speaker") or shot.get("speaker") or "NARRATOR")
                language = infer_speech_language(speech_text)
                assignment = next((
                    value for name, value in voice_assignments.items()
                    if str(name).strip().upper() == speech_speaker.strip().upper()
                ), {})
                voice_id = ((assignment or {}).get("voices") or {}).get(language)
                voice = get_voice(str(voice_id or "")) if voice_id else None
                if not voice or language not in voice.get("trained_languages", []):
                    raise ProductionError(
                        f"Assign a valid {language.upper()} voice to {speech_speaker} in Audio Studio "
                        "before starting AI Cinema. Dialogue is synthesized and synchronized per shot."
                    )
    job_id = uuid.uuid4().hex
    now = _now()
    default_shot_seconds = (
        float(os.environ.get("STUDIOVOICE_AI_SECONDS_PER_SHOT_ESTIMATE", "240"))
        if engine == "ai"
        else float(os.environ.get("STUDIOVOICE_3D_SECONDS_PER_SHOT_ESTIMATE", "300"))
        if visual_style == "3d"
        else float(os.environ.get("STUDIOVOICE_CONVENTIONAL_SECONDS_PER_SHOT_ESTIMATE", "45"))
    )
    assembly_estimate = max(60.0, storyboard["shot_count"] * 1.5)
    estimated_total = storyboard["shot_count"] * default_shot_seconds + assembly_estimate
    document = {
        "job_id": job_id,
        "job_type": "movie_production",
        "owner_uid": owner_uid,
        "project_id": project_id,
        "engine": engine,
        "visual_style": visual_style,
        "director_mode": director_mode,
        "status": "queued",
        "progress": 0,
        "current_stage": "queued",
        "stage_detail": "Waiting for a production worker.",
        "created_at": now,
        "updated_at": now,
        "scenes_total": storyboard["scene_count"],
        "scenes_completed": 0,
        "shots_total": storyboard["shot_count"],
        "shots_completed": 0,
        "estimated_total_seconds": int(estimated_total),
        "elapsed_seconds": 0,
        "remaining_seconds": int(estimated_total),
        "shot_duration_seconds": shot_duration,
        "orientation": orientation,
        "export_profile": export_profile,
        "resolution": export_profile["resolution"],
        "width": export_profile["width"],
        "height": export_profile["height"],
        "fps": export_profile["frame_rate"],
        "aspect_ratio": export_profile["aspect_ratio"],
        "fit_mode": export_profile["fit_mode"],
        "video_codec": export_profile["video_codec"],
        "audio_profile": export_profile["audio_profile"],
        "subtitle_languages": selected_subtitle_languages,
        "subtitle_translation_model": "sarvam-translate:v1",
        "audio_asset_id": audio_asset_id,
        "audio_uri": audio_uri,
        "audio_cues": prepared_audio_cues,
        "main_audio_azimuth": float(main_audio_azimuth),
        "audio_export": {
            "container": "mp4",
            "profile": export_profile["audio_profile"],
            "tracks": export_profile["audio_tracks"],
            "separate_master": export_profile["audio_master"],
        },
        "character_id": character_id,
        "character_reference_uri": character_reference_uri,
        "character_refs": character_refs,
        "character_profiles": character_profiles,
        "voice_assignments": voice_assignments if engine == "ai" else {},
        "ai_auto_dialogue": engine == "ai",
        "character_model_refs": character_model_refs,
        "background_asset_id": background_asset_id,
        "background_uri": background_uri,
        "storyboard_summary": {
            "scene_count": storyboard["scene_count"],
            "shot_count": storyboard["shot_count"],
            "dialogue_count": storyboard["dialogue_count"],
            "narration_count": storyboard["narration_count"],
        },
        "assets": [],
        "error": None,
        "cancel_requested": False,
    }
    try:
        user_storage.update_project(owner_uid, project_id, {"script": script})
        project_database.create_job(document)
        timeline_cursor = 0.0
        for scene in storyboard["scenes"]:
            scene_document = {
                "scene_id": scene["scene_id"],
                "scene_index": scene["scene_index"],
                "heading": scene["heading"],
                "scene_text": str(scene.get("scene_text") or "")[:6000],
                "shot_count": scene["shot_count"],
                "shots_completed": 0,
                "next_shot_index": 1,
                "status": "queued",
                "created_at": now,
                "updated_at": now,
            }
            project_database.create_scene(job_id, scene_document)
            for shot in scene["shots"]:
                shot_document = {
                    **shot,
                    "scene_id": scene["scene_id"],
                    "scene_index": scene["scene_index"],
                    "timeline_start_seconds": timeline_cursor,
                    "status": "queued",
                    "created_at": now,
                    "updated_at": now,
                }
                project_database.create_shot(job_id, scene["scene_id"], shot_document)
                timeline_cursor += float(shot.get("duration_seconds", shot_duration))
        _publish_event({
            "job_id": job_id,
            "job_type": "production_shot",
            "engine": engine,
            "scene_id": storyboard["scenes"][0]["scene_id"],
            "shot_id": storyboard["scenes"][0]["shots"][0]["shot_id"],
        })
        project_database.update_job(job_id, {
            "queue_published_at": _now(),
            "stage_detail": ("AI Director enabled. First shot queued for direction and rendering." if director_mode == "ai" else "Storyboard saved. First shot queued."),
        })
    except Exception as exc:
        try:
            project_database.update_job(job_id, {
                "status": "failed",
                "current_stage": "failed",
                "error": str(exc)[:2000],
                "stage_detail": "Could not initialise the production queue.",
            })
        except Exception:
            pass
        raise ProductionError(f"Could not start movie production: {exc}") from exc
    return document


def _finalize_if_never_started_cancelled(
    job: dict[str, Any],
    owner_uid: str | None = None,
) -> dict[str, Any]:
    """Finalize a queued job whose cancellation was requested before any shot ran."""
    if (
        job.get("job_type") == "movie_production"
        and job.get("cancel_requested")
        and job.get("status") == "queued"
        and not job.get("started_at")
        and job.get("current_stage") in {None, "", "queued"}
    ):
        return project_database.finalize_production_cancellation(
            job["job_id"],
            owner_uid=owner_uid,
            stage_detail=(
                "Queued production cancelled before rendering started. "
                "The worker will skip this task and continue with the next queued production."
            ),
        )
    return job


def list_productions(owner_uid: str, project_id: str) -> list[dict[str, Any]]:
    jobs = project_database.list_jobs(owner_uid, project_id)
    return [_finalize_if_never_started_cancelled(job, owner_uid=owner_uid) for job in jobs]


def get_production(job_id: str, owner_uid: str, include_shots: bool = False) -> dict[str, Any]:
    job = project_database.get_job(job_id, owner_uid=owner_uid)
    if not job or job.get("job_type") != "movie_production":
        raise ProductionError("Production job was not found.")
    job = _finalize_if_never_started_cancelled(job, owner_uid=owner_uid)
    scenes = project_database.list_scenes(job_id)
    if include_shots:
        for scene in scenes:
            scene["shots"] = project_database.list_shots(job_id, scene["scene_id"])
    events = project_database.list_job_events(job_id, owner_uid)
    return {"job": job, "scenes": scenes, "events": events}


def request_cancel(job_id: str, owner_uid: str) -> dict[str, Any]:
    job = project_database.get_job(job_id, owner_uid=owner_uid)
    if not job or job.get("job_type") != "movie_production":
        raise ProductionError("Production job was not found.")
    if job.get("status") in {"completed", "failed", "cancelled"}:
        raise ProductionError("This production is already finished.")
    if job.get("current_stage") == "assembling":
        raise ProductionError("Final movie assembly has already started and cannot be cancelled safely.")
    if job.get("cancel_requested"):
        return _finalize_if_never_started_cancelled(job, owner_uid=owner_uid)

    project_database.update_job(job_id, {
        "cancel_requested": True,
        "cancel_requested_at": _now(),
        "cancel_requested_by_user": owner_uid,
        "stage_detail": (
            "Cancellation requested. The current shot will finish safely; "
            "the next queued production will start after this task is acknowledged."
        ),
    }, owner_uid=owner_uid)

    # A never-started queued job has no active render to wait for. Finalize it
    # immediately; its already-published Pub/Sub event becomes a harmless no-op.
    never_started = (
        job.get("status") == "queued"
        and not job.get("started_at")
        and job.get("current_stage") in {None, "", "queued"}
    )
    if never_started:
        return project_database.finalize_production_cancellation(
            job_id,
            owner_uid=owner_uid,
            stage_detail=(
                "Queued production cancelled before rendering started. "
                "The worker will skip this task and continue with the next queued production."
            ),
        )
    return project_database.get_job(job_id, owner_uid=owner_uid) or job


def request_pause(job_id: str, owner_uid: str) -> dict[str, Any]:
    job = project_database.get_job(job_id, owner_uid=owner_uid)
    if not job or job.get("job_type") != "movie_production":
        raise ProductionError("Production job was not found.")
    if job.get("status") in {"completed", "failed", "cancelled", "paused"}:
        return job
    if job.get("current_stage") == "assembling":
        raise ProductionError("Final movie assembly has already started and cannot be paused safely.")
    never_started = (
        job.get("status") == "queued"
        and not job.get("started_at")
        and job.get("current_stage") in {None, "", "queued"}
    )
    if never_started:
        return project_database.update_job(job_id, {
            "status": "paused",
            "current_stage": "paused",
            "pause_requested": True,
            "paused_at": _now(),
            "stage_detail": "Production paused before rendering started. Click Resume when ready.",
        }, owner_uid=owner_uid)
    return project_database.update_job(job_id, {
        "pause_requested": True,
        "paused_at": _now(),
        "stage_detail": "Pause requested. Will pause safely after the current shot finishes.",
    }, owner_uid=owner_uid)


def resume_production(
    job_id: str,
    owner_uid: str,
    include_subtitles: bool | None = None,
) -> dict[str, Any]:
    job = project_database.get_job(job_id, owner_uid=owner_uid)
    if not job or job.get("job_type") != "movie_production":
        raise ProductionError("Production job was not found.")
    if job.get("status") not in {"paused", "failed", "cancelled"}:
        raise ProductionError("Only paused, failed, or cancelled productions can be resumed.")

    updates: dict[str, Any] = {
        "status": "queued",
        "current_stage": "queued",
        "pause_requested": False,
        "cancel_requested": False,
        "error": None,
        "assembly_attempts": 0,
        "stage_detail": "Resuming production from saved checkpoints.",
    }
    if include_subtitles is False:
        updates["subtitle_languages"] = []

    project_database.update_job(job_id, updates, owner_uid=owner_uid)

    for scene in project_database.list_scenes(job_id):
        if scene.get("status") in {"cancelled", "failed", "paused"}:
            project_database.update_scene(job_id, scene["scene_id"], {"status": "queued"})
        for shot in project_database.list_shots(job_id, scene["scene_id"]):
            if shot.get("status") != "completed":
                project_database.update_shot(job_id, scene["scene_id"], shot["shot_id"], {
                    "status": "queued",
                    "lease_owner": None,
                    "lease_expires_at": None,
                    "error": None,
                })

    advance_production(job_id)
    return project_database.get_job(job_id, owner_uid=owner_uid) or job


def _all_shots(job_id: str) -> list[dict[str, Any]]:
    return project_database.list_all_shots(job_id)


def advance_production(job_id: str) -> dict[str, Any]:
    """Queue exactly the next not-yet-completed shot using scene pointers."""
    job = project_database.get_job(job_id)
    if not job:
        raise ProductionError("Production job was not found.")
    if job.get("cancel_requested"):
        return project_database.finalize_production_cancellation(
            job_id,
            stage_detail=(
                "Production cancelled at a safe shot boundary. "
                "The current Pub/Sub task can now be acknowledged and the next queued production can start."
            ),
        )
    if job.get("pause_requested") or job.get("status") == "paused":
        return project_database.update_job(job_id, {
            "status": "paused",
            "current_stage": "paused",
            "paused_at": _now(),
            "stage_detail": "Production paused at a safe shot boundary. Completed checkpoints are preserved.",
        })
    if job.get("status") in {"completed", "failed", "cancelled", "paused"}:
        return {"status": job["status"]}

    completed = int(job.get("shots_completed", 0))
    total = int(job.get("shots_total", 0))
    if total > 0 and completed >= total:
        assembly_expiry = job.get("assembly_lease_expires_at")
        if job.get("assembly_status") == "processing" and assembly_expiry:
            try:
                if datetime.fromisoformat(assembly_expiry) > datetime.now(timezone.utc):
                    return {"status": "assembling", "lease": "active"}
            except (TypeError, ValueError):
                pass
        project_database.update_job(job_id, {
            "status": "processing",
            "current_stage": "assembling",
            "progress": 96,
            "stage_detail": "All shots are rendered. Assembling the final movie.",
            "remaining_seconds": max(15, int(job.get("remaining_seconds", 60) * 0.25)),
        })
        _publish_event({
            "job_id": job_id,
            "job_type": "production_assemble",
            "engine": job["engine"],
        })
        return {"status": "assembling"}

    # One scene document per scene; use next_shot_index instead of reading all
    # shot documents on every completion. This remains efficient for large scripts.
    for scene in project_database.list_scenes(job_id):
        next_index = int(scene.get("next_shot_index", 1))
        shot_count = int(scene.get("shot_count", 0))
        if next_index > shot_count:
            continue
        shot_id = f"{scene['scene_id']}-shot-{next_index:04d}"
        pending = project_database.get_shot(job_id, scene["scene_id"], shot_id)
        if not pending:
            # Compatibility with storyboards created before next_shot_index existed.
            old_shots = project_database.list_shots(job_id, scene["scene_id"])
            pending = next((shot for shot in old_shots if shot.get("status") != "completed"), None)
            if not pending:
                continue
            next_index = int(pending.get("shot_index", next_index))
        if pending.get("status") == "completed":
            # A legacy pointer may lag a completed checkpoint; advance it safely.
            project_database.update_scene(job_id, scene["scene_id"], {
                "next_shot_index": int(pending.get("shot_index", next_index)) + 1,
            })
            continue

        scene_id = scene["scene_id"]
        shot_id = pending["shot_id"]
        project_database.update_job(job_id, {
            "status": "processing",
            "current_stage": "rendering",
            "stage_detail": (
                f"Scene {pending['scene_index']} of {job['scenes_total']} · "
                f"Shot {pending['shot_index']} · {pending['shot_type'].replace('_', ' ')}"
            ),
        })
        _publish_event({
            "job_id": job_id,
            "job_type": "production_shot",
            "engine": job["engine"],
            "scene_id": scene_id,
            "shot_id": shot_id,
        })
        return {"status": "processing", "scene_id": scene_id, "shot_id": shot_id}

    # If pointers are stale, reconcile only the scene summaries (not the entire
    # 1,200-shot storyboard) and then schedule assembly if the atomic counters say done.
    refreshed = project_database.get_job(job_id) or job
    if int(refreshed.get("shots_completed", 0)) >= int(refreshed.get("shots_total", 0)) > 0:
        return advance_production(job_id)
    raise ProductionError("No pending production shot was found although the job is incomplete.")


def complete_shot(
    job_id: str,
    scene_id: str,
    shot_id: str,
    clip_uri: str,
    render_seconds: float,
    size_bytes: int,
    worker_id: str | None = None,
) -> dict[str, Any]:
    job = project_database.get_job(job_id)
    if not job:
        raise ProductionError("Production job was not found.")
    outcome = project_database.complete_shot_checkpoint(
        job_id,
        scene_id,
        shot_id,
        clip_uri,
        render_seconds,
        size_bytes,
        worker_id=worker_id,
    )
    if outcome.get("lease_lost"):
        return {"status": "superseded"}
    if outcome.get("cancel_requested"):
        return project_database.finalize_production_cancellation(
            job_id,
            scene_id=scene_id,
            shot_id=shot_id,
            worker_id=worker_id,
            stage_detail=(
                "Production cancelled after the current shot reached its safe boundary. "
                "Completed shot checkpoints were preserved; the next queued production can start."
            ),
        )
    if not outcome.get("newly_completed"):
        # Pub/Sub redelivery after a durable shot checkpoint must not double-count.
        return advance_production(job_id)
    return advance_production(job_id)


def fail_production(
    job_id: str,
    message: str,
    retryable: bool = True,
    scene_id: str | None = None,
    shot_id: str | None = None,
) -> None:
    job = project_database.get_job(job_id)
    if not job:
        return
    if job.get("cancel_requested"):
        project_database.finalize_production_cancellation(
            job_id,
            scene_id=scene_id,
            shot_id=shot_id,
            stage_detail=(
                "Production cancelled after the worker stopped. "
                "Completed shot checkpoints were preserved; the next queued production can start."
            ),
        )
        return
    max_retries = int(os.environ.get("STUDIOVOICE_MAX_SHOT_RETRIES", "3"))
    if retryable and scene_id and shot_id:
        shot = next(
            (item for item in project_database.list_shots(job_id, scene_id) if item.get("shot_id") == shot_id),
            None,
        )
        if shot and int(shot.get("attempt_count", 0)) < max_retries:
            project_database.update_shot(job_id, scene_id, shot_id, {
                "status": "queued",
                "lease_owner": None,
                "lease_expires_at": None,
                "last_error": message[-2000:],
                "stage_detail": "Shot failed; retrying this shot while preserving completed checkpoints.",
            })
            project_database.update_job(job_id, {
                "status": "queued",
                "current_stage": "retrying",
                "stage_detail": f"Retrying scene {shot.get('scene_index')} shot {shot.get('shot_index')}.",
                "last_error": message[-2000:],
            })
            advance_production(job_id)
            return
        project_database.update_job(job_id, {
            "status": "failed",
            "current_stage": "failed",
            "error": message[-4000:],
            "stage_detail": f"Shot retry limit ({max_retries}) reached. Completed scene checkpoints are preserved.",
        })
        return
    attempt = int(job.get("attempt", 0))
    if retryable and attempt < max_retries:
        project_database.update_job(job_id, {
            "status": "queued",
            "current_stage": "retrying",
            "attempt": attempt + 1,
            "stage_detail": "A production task failed. The saved scene checkpoints will be reused.",
            "last_error": message[-2000:],
        })
        advance_production(job_id)
    else:
        project_database.update_job(job_id, {
            "status": "failed",
            "current_stage": "failed",
            "error": message[-4000:],
            "stage_detail": "Production task retry limit reached. Completed scene checkpoints are preserved.",
        })

def finish_production(
    job_id: str,
    media_record: dict[str, Any],
    additional_media_records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    job = project_database.get_job(job_id)
    if not job:
        raise ProductionError("Production job was not found.")
    elapsed = _seconds_since(job.get("created_at"))
    project_database.update_job(job_id, {
        "status": "completed",
        "current_stage": "completed",
        "progress": 100,
        "elapsed_seconds": int(elapsed),
        "remaining_seconds": 0,
        "shots_completed": job.get("shots_total", 0),
        "scenes_completed": job.get("scenes_total", 0),
        "output_asset_id": media_record["asset_id"],
        "assets": [
            {
                "asset_id": item["asset_id"],
                "project_id": item["project_id"],
                "media_type": "video",
                "title": item["title"],
                "size_bytes": item["size_bytes"],
                "gs_uri": item["gs_uri"],
            }
            for item in [media_record, *(additional_media_records or [])]
        ],
        "alternate_output_asset_ids": [
            item["asset_id"] for item in (additional_media_records or [])
        ],
        "stage_detail": "Movie completed and saved in the Video Library.",
        "completed_at": _now(),
    })
    project_database.complete_assembly_lease(job_id)
    return project_database.get_job(job_id)


def save_scene_clip(job_id: str, scene_id: str, shot_id: str, local_path: str, bucket) -> dict[str, Any]:
    name = (
        f"studiovoice-tmp/productions/{job_id}/{scene_id}/{shot_id}.mp4"
    )
    blob = bucket.blob(name)
    blob.upload_from_filename(local_path, content_type="video/mp4")
    return {"uri": f"gs://{bucket.name}/{name}", "size_bytes": int(blob.size or 0)}


def recover_stale_productions(engine: str, stale_after_seconds: int = 180) -> int:
    """Re-publish the next checkpoint for jobs whose worker heartbeat has stopped."""
    if engine not in {"ai", "conventional"}:
        raise ProductionError("Unknown production engine.")
    now_dt = datetime.now(timezone.utc)
    recovered = 0
    for job in project_database.list_active_productions(engine=engine):
        if job.get("engine") != engine:
            continue
        heartbeat = job.get("heartbeat_at") or job.get("updated_at") or job.get("created_at")
        try:
            last_seen = datetime.fromisoformat(heartbeat)
            age = (now_dt - last_seen).total_seconds()
        except (TypeError, ValueError):
            age = stale_after_seconds + 1
        if age < stale_after_seconds:
            continue
        # A crashed assembly worker can leave a long lease in Firestore.
        # A stale heartbeat is authoritative for recovery; release that lease
        # before asking advance_production to publish the assembly task again.
        if job.get("current_stage") == "assembling" and job.get("assembly_owner"):
            project_database.release_assembly_lease(
                job["job_id"], str(job["assembly_owner"])
            )
        advance_production(job["job_id"])
        recovered += 1
    return recovered

