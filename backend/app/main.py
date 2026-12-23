from __future__ import annotations
import io
import os
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile, Depends
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .parser import parse_screenplay
from .voices import list_voices, get_voice
from .lexicon import entries, upsert, delete, seed_lexicon
from .speech.maya_http import LocalTTSHTTP
from .renderer import render_screenplay
from .media_jobs import MediaJobError, submit_character_design, get_media_job, download_media_asset, approve_character_design
from .auth import get_current_user
from . import user_storage
from .workspace import router as workspace_router

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
GENERATED = ROOT / "generated"
GENERATED.mkdir(exist_ok=True)
engine = LocalTTSHTTP()


@asynccontextmanager
async def lifespan(_app):
    seed_lexicon()
    yield


app = FastAPI(title="StudioVoice", version="0.2.0",
              description="English and Telugu screenplay narration studio", lifespan=lifespan)


class ParseRequest(BaseModel):
    script: str = Field(min_length=1, max_length=500_000)


class RenderRequest(BaseModel):
    script: str = Field(min_length=1, max_length=250_000)
    assignments: dict[str, dict[str, Any]] = Field(default_factory=dict)
    language: str = Field(default="en", pattern="^(en|te)$")
    pause_ms: int = Field(default=450, ge=0, le=3000)
    include_narration: bool = True
    project_id: str = Field(default="default", min_length=1, max_length=80, pattern="^[A-Za-z0-9_-]+$")



class CharacterDesignRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=20, max_length=4000)
    candidate_count: int = Field(default=4, ge=1, le=4)
    project_id: str = Field(default="default", min_length=1, max_length=80, pattern="^[A-Za-z0-9_-]+$")
    visual_style: str = Field(default="realistic", pattern="^(realistic|3d|2d)$")


class CharacterApprovalRequest(BaseModel):
    asset_index: int = Field(ge=0, le=3)


class PronunciationRequest(BaseModel):
    term: str = Field(min_length=1, max_length=160)
    language: str = Field(pattern="^(en|te)$")
    spoken_form: str = Field(min_length=1, max_length=240)
    ipa: str = Field(default="", max_length=240)
    notes: str = Field(default="", max_length=500)


class VoicePreviewRequest(BaseModel):
    voice_id: str = Field(min_length=1, max_length=64)
    language: str = Field(pattern="^(en|te)$")
    text: str | None = Field(default=None, max_length=1200)
    project_id: str = Field(default="default", min_length=1, max_length=80, pattern="^[A-Za-z0-9_-]+$")


@app.get("/api/config")
def public_config():
    return {
        "firebase": {
            "apiKey": os.environ.get("STUDIOVOICE_FIREBASE_API_KEY", ""),
            "authDomain": os.environ.get("STUDIOVOICE_FIREBASE_AUTH_DOMAIN", ""),
            "projectId": os.environ.get("FIREBASE_PROJECT_ID") or os.environ.get("GOOGLE_CLOUD_PROJECT", ""),
            "appId": os.environ.get("STUDIOVOICE_FIREBASE_APP_ID", ""),
        },
        "auth_required": os.environ.get("STUDIOVOICE_AUTH_DISABLED", "").lower() != "true",
    }


@app.get("/api/health")
def health():
    tts = engine.health()
    return {"status": "ok", "app": "StudioVoice", "version": app.version,
            "speech_engine": "mithi-v1-edge", "tts_available": tts["available"], "tts": tts}


@app.post("/api/parse")
def parse(request: ParseRequest):
    try:
        return parse_screenplay(request.script)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/import-script")
async def import_script(file: UploadFile = File(...)):
    filename = Path(file.filename or "").name
    suffix = Path(filename).suffix.lower()
    if suffix not in {".txt", ".md", ".docx"}:
        raise HTTPException(status_code=415, detail="Supported screenplay files are .txt, .md and .docx.")
    data = await file.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="The screenplay file must be 20 MB or smaller.")
    try:
        if suffix == ".docx":
            from docx import Document
            document = Document(io.BytesIO(data))
            parts = [paragraph.text for paragraph in document.paragraphs]
            for table in document.tables:
                for row in table.rows:
                    parts.append("\t".join(cell.text for cell in row.cells))
            script_text = "\n".join(parts)
        else:
            script_text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="Text files must be UTF-8 encoded so Telugu characters are preserved.") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not read the DOCX file: {exc}") from exc
    if not script_text.strip():
        raise HTTPException(status_code=422, detail="The selected file contains no readable screenplay text.")
    if len(script_text) > 500_000:
        raise HTTPException(status_code=413, detail="The extracted screenplay exceeds the 500,000-character limit.")
    return {"filename": filename, "characters": len(script_text), "text": script_text}


@app.get("/api/voices")
def voices(language: str | None = None, gender: str | None = None, allow_cross_language: bool = False):
    if language not in (None, "en", "te"):
        raise HTTPException(status_code=422, detail="language must be en or te")
    return {"languages": [{"id": "en", "label": "English"}, {"id": "te", "label": "Telugu"}],
            "model": "Mithi v1 Edge", "voice_slots": list_voices(language, gender, allow_cross_language)}


@app.post("/api/voices/preview")
async def preview_voice(request: VoicePreviewRequest, user: dict = Depends(get_current_user)):
    voice = get_voice(request.voice_id)
    if not voice:
        raise HTTPException(status_code=422, detail=f"Unknown voice '{request.voice_id}'.")
    sample_text = (request.text or "").strip() or (
        "Hello. This is a short StudioVoice sample." if request.language == "en"
        else "నమస్కారం. ఇది స్టూడియో వాయిస్ పరీక్ష కోసం ఒక చిన్న నమూనా."
    )
    try:
        audio = await run_in_threadpool(engine.synthesize, sample_text, request.language, voice["id"])
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    try:
        record = await run_in_threadpool(
            user_storage.upload_media,
            user["uid"], request.project_id, io.BytesIO(audio),
            f"voice-preview-{voice['id']}-{request.language}.wav",
            "audio/wav", len(audio), "audio", f"{voice['id']} voice preview",
            metadata={"kind": "voice_preview", "language": request.language, "voice": voice["id"]},
        )
    except user_storage.UserStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "job_id": record["asset_id"],
        "asset_id": record["asset_id"],
        "project_id": record["project_id"],
        "file": f"/api/projects/{record['project_id']}/media/{record['asset_id']}/content",
        "language": request.language,
        "voice": voice["id"],
        "cross_lingual": request.language not in voice["trained_languages"],
        "format": "wav",
    }


@app.post("/api/render")
async def render(request: RenderRequest, user: dict = Depends(get_current_user)):
    parsed = parse_screenplay(request.script)
    active_segments = [segment for segment in parsed["segments"]
                       if segment["kind"] in {"dialogue", "narration"}
                       and (request.include_narration or segment["kind"] != "narration")]
    if not active_segments:
        raise HTTPException(status_code=422, detail="The screenplay contains no selected speech segments.")
    active_speakers = list(dict.fromkeys(segment["speaker"] or "NARRATOR" for segment in active_segments))
    for speaker in active_speakers:
        config = request.assignments.get(speaker, {})
        voice_id = config.get("voices", {}).get(request.language) or config.get("voice_id")
        if not voice_id:
            raise HTTPException(status_code=422, detail=f"Assign a {request.language} voice to {speaker} before rendering.")
        voice = get_voice(str(voice_id))
        if not voice:
            raise HTTPException(status_code=422, detail=f"Unknown voice '{voice_id}' for {speaker}.")
        configured_gender = config.get("gender")
        if configured_gender not in {"male", "female"}:
            raise HTTPException(status_code=422, detail=f"Choose male or female for {speaker} before assigning a voice.")
        if voice["gender"] != configured_gender:
            raise HTTPException(status_code=422, detail=f"The selected voice {voice_id} is {voice['gender']}, but {speaker} is configured as {configured_gender}.")
        # Maya supports cross-lingual synthesis for every named voice. The response
        # flags voices outside their trained languages for a quality warning.
    try:
        audio = await run_in_threadpool(render_screenplay, parsed, request.assignments, request.language, engine,
                                        request.pause_ms, request.include_narration)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503 if isinstance(exc, RuntimeError) else 422, detail=str(exc)) from exc
    try:
        record = await run_in_threadpool(
            user_storage.upload_media,
            user["uid"], request.project_id, io.BytesIO(audio),
            f"studiovoice-{request.language}-{uuid.uuid4().hex[:8]}.wav",
            "audio/wav", len(audio), "audio",
            f"Screenplay narration ({request.language.upper()})",
            request.script,
            {"kind": "screenplay_narration", "language": request.language, "segments": len(active_segments)},
        )
        await run_in_threadpool(
            user_storage.update_project,
            user["uid"], request.project_id,
            {"script": request.script, "assignments": request.assignments},
        )
    except user_storage.UserStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    cross_lingual = [
        {"speaker": speaker, "voice": voice_id}
        for speaker in active_speakers
        for config in [request.assignments[speaker]]
        for voice_id in [str(config.get("voices", {}).get(request.language) or config.get("voice_id"))]
        if request.language not in get_voice(voice_id)["trained_languages"]
    ]
    return {"job_id": record["asset_id"], "asset_id": record["asset_id"],
            "project_id": record["project_id"], "language": request.language,
            "file": f"/api/projects/{record['project_id']}/media/{record['asset_id']}/content",
            "download": f"/api/projects/{record['project_id']}/media/{record['asset_id']}/content?download=true",
            "cross_lingual_voices": cross_lingual, "segments": len(active_segments),
            "bytes": len(audio), "format": "wav", "sample_rate": 24000}


@app.get("/api/audio/{job_id}")
def get_audio(job_id: str, download: bool = False, user: dict = Depends(get_current_user)):
    try:
        project_id, record = user_storage.find_media(user["uid"], job_id)
        if record["media_type"] != "audio":
            raise HTTPException(status_code=404, detail="Audio file not found.")
        stream, stored = user_storage.stream_media(user["uid"], project_id, job_id)
        import urllib.parse
        headers = {"Cache-Control": "private, no-store", "Content-Length": str(stored["size_bytes"])}
        if download:
            headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + urllib.parse.quote(stored["filename"])
        return StreamingResponse(stream, media_type=stored["content_type"], headers=headers)
    except user_storage.UserStorageError as exc:
        raise HTTPException(status_code=404, detail="Audio file not found.") from exc


@app.post("/api/characters/design", status_code=202)
def create_character_design(request: CharacterDesignRequest, user: dict = Depends(get_current_user)):
    """Queue original realistic cinematic character artwork on the GCP GPU worker."""
    try:
        job = submit_character_design(
            name=request.name,
            description=request.description,
            candidate_count=request.candidate_count,
            project_id=request.project_id,
            owner_uid=user["uid"],
            visual_style=request.visual_style,
        )
    except MediaJobError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "job_id": job["job_id"],
        "status": job["status"],
        "job_type": job["job_type"],
        "character": job["character"],
        "status_url": f"/api/media-jobs/{job['job_id']}",
    }


@app.get("/api/media-jobs/{job_id}")
def media_job_status(job_id: str, user: dict = Depends(get_current_user)):
    try:
        job = get_media_job(job_id, owner_uid=user["uid"])
    except MediaJobError as exc:
        status = 404 if "not found" in str(exc).lower() or "invalid" in str(exc).lower() else 503
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    return job


@app.get("/api/media-jobs/{job_id}/assets/{asset_index}")
def media_job_asset(job_id: str, asset_index: int, user: dict = Depends(get_current_user)):
    try:
        job = get_media_job(job_id, owner_uid=user["uid"])
        assets = job.get("assets", [])
        if job.get("status") != "completed" or asset_index < 0 or asset_index >= len(assets):
            raise HTTPException(status_code=404, detail="Media asset not found.")
        data, media_type = download_media_asset(assets[asset_index]["uri"])
        return Response(content=data, media_type=media_type, headers={"Cache-Control": "private, max-age=300"})
    except MediaJobError as exc:
        status = 404 if "not found" in str(exc).lower() or "invalid" in str(exc).lower() else 503
        raise HTTPException(status_code=status, detail=str(exc)) from exc



@app.post("/api/characters/design/{job_id}/approve")
def approve_character(request: CharacterApprovalRequest, job_id: str, user: dict = Depends(get_current_user)):
    try:
        return approve_character_design(job_id, request.asset_index, owner_uid=user["uid"])
    except MediaJobError as exc:
        status = 404 if "not found" in str(exc).lower() or "invalid" in str(exc).lower() or "does not exist" in str(exc).lower() else 409
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@app.get("/api/lexicon")
def get_lexicon(language: str | None = None):
    if language not in (None, "en", "te"):
        raise HTTPException(status_code=422, detail="language must be en or te")
    return {"entries": entries(language)}


@app.post("/api/lexicon")
def add_pronunciation(request: PronunciationRequest):
    try:
        return upsert(request.term, request.language, request.spoken_form, request.ipa, request.notes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.delete("/api/lexicon")
def remove_pronunciation(term: str, language: str):
    if language not in {"en", "te"}:
        raise HTTPException(status_code=422, detail="language must be en or te")
    return {"deleted": delete(term, language)}


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


app.include_router(workspace_router)

app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
