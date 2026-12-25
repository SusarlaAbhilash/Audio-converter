"""CPU-only conventional cinema worker; does not load generative AI models."""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from google.cloud import pubsub_v1, storage

from backend.app import project_database
from backend.app.production_service import advance_production, complete_shot, fail_production, recover_stale_productions
from backend.app.speech.maya_http import LocalTTSHTTP
from workers.conventional.renderer import render_conventional_shot
from workers.conventional.blender_engine import render_conventional_3d_shot
from backend.app.cinema_director import CinemaDirectorError, compile_shot_instruction, generate_scene_shot_directions
from workers.production_runtime import assemble_production, download_gcs_uri, save_intermediate_audio, save_intermediate_clip

_DEFAULT_DIALOGUE_VOICES = ("Satvik", "Charvi", "Anirban", "Ahana", "Nakul", "Vaidehi")


def _infer_speech_language(text: str) -> str:
    return "te" if re.search(r"[\u0c00-\u0c7f]", text or "") else "en"


def _resolve_dialogue_voice(assignments: dict[str, Any], speaker: str, text: str) -> tuple[str, str]:
    language = _infer_speech_language(text)
    key = str(speaker or "NARRATOR").strip().upper()
    assignment = next(
        (value for name, value in (assignments or {}).items() if str(name).strip().upper() == key),
        None,
    )
    voice = ((assignment or {}).get("voices") or {}).get(language)
    if voice:
        return language, str(voice)
    if key in {"NARRATOR", ""}:
        return language, "Satvik"
    index = sum(ord(ch) for ch in key) % len(_DEFAULT_DIALOGUE_VOICES)
    return language, _DEFAULT_DIALOGUE_VOICES[index]


def _write_pcm_wav(audio_bytes: bytes, destination: Path, sample_rate: int = 24000) -> float:
    """Persist TTS output (raw 24 kHz mono 16-bit PCM or RIFF WAV) as a valid WAV file."""
    if not audio_bytes:
        raise ValueError("TTS service returned empty audio.")
    if audio_bytes[:4] == b"RIFF":
        destination.write_bytes(audio_bytes)
        with wave.open(str(destination), "rb") as wav_file:
            return wav_file.getnframes() / float(wav_file.getframerate())
    with wave.open(str(destination), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(audio_bytes)
    return len(audio_bytes) / float(sample_rate * 2)

LOG = logging.getLogger("studiovoice.conventional_worker")
PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ["GCP_PROJECT_ID"]
SUBSCRIPTION_NAME = os.environ.get(
    "STUDIOVOICE_CONVENTIONAL_SUBSCRIPTION", "studiovoice-conventional-worker"
)


class ConventionalCinemaWorker:
    def __init__(self) -> None:
        self.subscriber = pubsub_v1.SubscriberClient()
        self.subscription_path = self.subscriber.subscription_path(PROJECT_ID, SUBSCRIPTION_NAME)
        self._active_job: str | None = None
        self._active_shot: tuple[str, str, str] | None = None
        self._active_assembly_job: str | None = None
        self.worker_id = uuid.uuid4().hex
        self._heartbeat_stop = threading.Event()
        self._recovery_stop = threading.Event()

    def _heartbeat(self, job_id: str) -> None:
        while not self._heartbeat_stop.wait(20):
            try:
                job = project_database.get_job(job_id)
                if not job:
                    return
                now = datetime.now(timezone.utc)
                started_at = datetime.fromisoformat(
                    job.get("started_at") or job.get("created_at")
                )
                eta_anchor = datetime.fromisoformat(
                    job.get("eta_updated_at") or job.get("updated_at") or job.get("created_at")
                )
                elapsed = int(max(0, (now - started_at).total_seconds()))
                delta = max(0, int((now - eta_anchor).total_seconds()))
                remaining = max(0, int(job.get("remaining_seconds", 0)) - delta)
                if self._active_shot:
                    project_database.renew_shot_lease(*self._active_shot, self.worker_id)
                project_database.update_job(job_id, {
                    "heartbeat_at": now.isoformat(),
                    "eta_updated_at": now.isoformat(),
                    "elapsed_seconds": elapsed,
                    "remaining_seconds": remaining,
                    "stage_detail": job.get("stage_detail", "Rendering the current shot."),
                })
                if self._active_assembly_job == job_id:
                    project_database.renew_assembly_lease(job_id, self.worker_id)
            except Exception:
                LOG.exception("Could not update production heartbeat for %s", job_id)

    def _start_heartbeat(self, job_id: str) -> threading.Thread:
        self._heartbeat_stop.clear()
        thread = threading.Thread(target=self._heartbeat, args=(job_id,), daemon=True)
        thread.start()
        return thread

    def _finalize_cancelled_shot(
        self, job_id: str, scene_id: str, shot_id: str
    ) -> bool:
        """Stop a cancelled movie at the current shot boundary.

        The callback acknowledges this Pub/Sub message after returning. With
        max_messages=1, the next queued production message is then delivered
        to this worker automatically.
        """
        latest = project_database.get_job(job_id)
        if not latest or not latest.get("cancel_requested"):
            return False
        result = project_database.finalize_production_cancellation(
            job_id,
            scene_id=scene_id,
            shot_id=shot_id,
            worker_id=self.worker_id,
            stage_detail=(
                "Production cancelled at a safe shot boundary. "
                "Completed checkpoints are preserved; the worker will process the next queued production."
            ),
        )
        LOG.info(
            "Conventional production cancellation finalized for %s (status=%s)",
            job_id,
            result.get("status"),
        )
        return result.get("status") in {"cancelled", "completed", "failed", "superseded"}

    def process_shot(self, event: dict[str, Any]) -> None:
        job_id = str(event.get("job_id", ""))
        scene_id = str(event.get("scene_id", ""))
        shot_id = str(event.get("shot_id", ""))
        job = project_database.get_job(job_id)
        if not job or job.get("engine") != "conventional" or job.get("job_type") != "movie_production":
            raise ValueError("Conventional production job was not found.")
        if job.get("status") in {"completed", "failed", "cancelled", "paused"}:
            return
        if job.get("pause_requested"):
            project_database.update_job(job_id, {
                "status": "paused",
                "current_stage": "paused",
                "stage_detail": "Production paused at a safe shot boundary. Completed checkpoints are preserved.",
            })
            return
        if job.get("cancel_requested"):
            project_database.finalize_production_cancellation(
                job_id,
                scene_id=scene_id,
                shot_id=shot_id,
                stage_detail=(
                    "Production cancelled before this queued shot started. "
                    "The worker will continue with the next queued production."
                ),
            )
            return
        scenes = project_database.list_scenes(job_id)
        scene = next((item for item in scenes if item["scene_id"] == scene_id), None)
        shots = sorted(project_database.list_shots(job_id, scene_id), key=lambda item: int(item.get("shot_index", 0)))
        shot_position = next((index for index, item in enumerate(shots) if item["shot_id"] == shot_id), -1)
        shot = shots[shot_position] if shot_position >= 0 else None
        if not scene or not shot:
            raise ValueError("Storyboard scene or shot was not found.")
        if shot.get("status") == "completed":
            advance_production(job_id)
            return
        claim = project_database.claim_shot(job_id, scene_id, shot_id, self.worker_id)
        if claim == "busy":
            return
        if claim == "cancelled":
            project_database.finalize_production_cancellation(job_id)
            return
        if claim == "completed":
            advance_production(job_id)
            return

        started = time.monotonic()
        project_database.update_shot(job_id, scene_id, shot_id, {
            "status": "processing",
            "started_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            "worker": "conventional-cpu",
        })
        if not job.get("started_at"):
            started_at = datetime.now(timezone.utc).isoformat()
            project_database.update_job(job_id, {
                "started_at": started_at,
                "eta_updated_at": started_at,
                "status": "processing",
                "current_stage": "rendering",
                "stage_detail": "Blender 3D CPU renderer started." if job.get("visual_style") == "3d" else "Conventional Cinema CPU renderer started.",
            })

        if job.get("director_mode") == "ai":
            unplanned_shots = [item for item in shots if not isinstance(item.get("director"), dict)]
            if unplanned_shots:
                project_database.update_job(job_id, {
                    "current_stage": "directing",
                    "stage_detail": "AI Director is planning this scene in bounded batches and saving each shot plan.",
                })
                director_key = project_database.get_cinema_director_api_key(job["owner_uid"])
                if not director_key:
                    raise CinemaDirectorError("Gemini AI Director key is missing from private account settings.")
                directions = generate_scene_shot_directions(
                    director_key,
                    scene=scene,
                    shots=unplanned_shots,
                    character_profiles=list(job.get("character_profiles") or []),
                )
                for unplanned in unplanned_shots:
                    planned = compile_shot_instruction(scene, unplanned, directions[unplanned["shot_id"]])
                    project_database.update_shot(job_id, scene_id, unplanned["shot_id"], {
                        "director": directions[unplanned["shot_id"]],
                        "visual_direction": planned["visual_direction"],
                        "prompt": planned["prompt"],
                        "director_generated_at": datetime.now(timezone.utc).isoformat(),
                    })
                    if unplanned["shot_id"] == shot_id:
                        shot = planned
                project_database.update_job(job_id, {
                    "current_stage": "rendering",
                    "stage_detail": "AI Director scene plan saved. Blender is constructing and rendering this shot.",
                })
            elif isinstance(shot.get("director"), dict):
                # Rebuild the renderer contract from the durable AI direction after a worker retry.
                shot = compile_shot_instruction(scene, shot, shot["director"])

        with tempfile.TemporaryDirectory(prefix=f"studiovoice-conv-{job_id[:8]}-") as temp:
            reference_path = None
            background_path = None
            reference_uri = (
                (job.get("character_refs") or {}).get(str(shot.get("speaker") or "").strip().upper())
                or job.get("character_reference_uri")
            )
            background_uri = job.get("background_uri")
            if reference_uri:
                reference_path = download_gcs_uri(reference_uri, Path(temp) / "character-reference")
            if background_uri:
                background_path = download_gcs_uri(background_uri, Path(temp) / "scene-background")
            output = Path(temp) / f"{shot_id}.mp4"
            duration = int(job.get("shot_duration_seconds", 8))
            if self._finalize_cancelled_shot(job_id, scene_id, shot_id):
                return
            if job.get("visual_style") in {"3d", "realistic"}:
                # Resolve only private model assets attached to this authenticated
                # project/job. The renderer never sees client-provided URLs or paths.
                profiles = list(job.get("character_profiles") or [])
                model_refs = job.get("character_model_refs") or {}
                for profile_index, profile in enumerate(profiles):
                    profile_name = str(profile.get("name") or "").strip().upper()
                    model_uri = model_refs.get(profile_name)
                    if model_uri:
                        model_path = Path(temp) / ("model-" + str(profile_index) + Path(model_uri).suffix.lower())
                        download_gcs_uri(model_uri, model_path)
                        profile["model_path"] = str(model_path)
                render_conventional_3d_shot(
                    scene=scene,
                    shot=shot,
                    visual_style="3d",
                    orientation=job.get("orientation", "landscape"),
                    aspect_ratio=str((job.get("export_profile") or {}).get("aspect_ratio") or ("9:16" if job.get("orientation") == "portrait" else "16:9")),
                    duration_seconds=duration,
                    destination=output,
                    render_width=int((job.get("export_profile") or {}).get("width") or 1280),
                    render_height=int((job.get("export_profile") or {}).get("height") or 720),
                    characters=profiles,
                    background_image=str(background_path) if background_path else None,
                )
            else:
                render_conventional_shot(
                    scene=scene,
                    shot=shot,
                    visual_style=job.get("visual_style", "2d"),
                    orientation=job.get("orientation", "landscape"),
                    aspect_ratio=str((job.get("export_profile") or {}).get("aspect_ratio") or ("9:16" if job.get("orientation") == "portrait" else "16:9")),
                    duration_seconds=duration,
                    destination=output,
                    reference_image=str(reference_path) if reference_path else None,
                    background_image=str(background_path) if background_path else None,
                )
            # Rendering is intentionally allowed to finish the current shot
            # before stopping. Re-check before uploading its clip so a cancelled
            # job does not leave an unreferenced temporary object in GCS.
            if self._finalize_cancelled_shot(job_id, scene_id, shot_id):
                return
            dialogue_text = str(shot.get("dialogue_text") or shot.get("narration_text") or "").strip()
            if dialogue_text and not job.get("audio_uri") and not shot.get("dialogue_audio_cue"):
                if not os.environ.get("STUDIOVOICE_TTS_URL") or not os.environ.get("STUDIOVOICE_TTS_TOKEN"):
                    raise RuntimeError(
                        "Conventional Cinema dialogue requires STUDIOVOICE_TTS_URL and STUDIOVOICE_TTS_TOKEN "
                        "for the authenticated private speech service."
                    )
                speech_speaker = str(shot.get("speech_speaker") or shot.get("speaker") or "NARRATOR")
                language, voice_id = _resolve_dialogue_voice(
                    job.get("voice_assignments") or {}, speech_speaker, dialogue_text
                )
                tts_bytes = LocalTTSHTTP().synthesize(dialogue_text, language, voice_id)
                audio_path = Path(temp) / f"{shot_id}-dialogue.wav"
                audio_duration = _write_pcm_wav(tts_bytes, audio_path)
                audio_record = save_intermediate_audio(job_id, scene_id, shot_id, audio_path)
                dialogue_cue = {
                    "gs_uri": audio_record["uri"],
                    "start_seconds": float(shot.get("timeline_start_seconds", 0)) + 0.25,
                    "duration_seconds": audio_duration,
                    "from_azimuth": 0,
                    "to_azimuth": 0,
                    "gain_db": 0,
                    "lfe_send": 0,
                    "mode": "point",
                    "speaker": speech_speaker,
                    "language": language,
                    "voice": voice_id,
                }
                project_database.update_shot(job_id, scene_id, shot_id, {
                    "dialogue_audio_cue": dialogue_cue,
                    "speech_language": language,
                    "speech_voice": voice_id,
                })
            stored = save_intermediate_clip(job_id, scene_id, shot_id, output)

        complete_shot(
            job_id, scene_id, shot_id, stored["uri"],
            time.monotonic() - started, stored["size_bytes"],
            worker_id=self.worker_id,
        )
        LOG.info("Conventional shot completed %s / %s", job_id, shot_id)

    def process_assembly(self, event: dict[str, Any]) -> None:
        job_id = str(event.get("job_id", ""))
        job = project_database.get_job(job_id)
        if not job or job.get("engine") != "conventional":
            raise ValueError("Conventional assembly job was not found.")
        if job.get("status") == "completed":
            return
        if job.get("cancel_requested"):
            advance_production(job_id)
            return
        claim = project_database.claim_assembly(job_id, self.worker_id)
        if claim in {"busy", "completed"}:
            return
        if claim in {"failed", "cancelled"}:
            return
        assemble_production(job_id)
        LOG.info("Conventional movie completed %s", job_id)

    def callback(self, message) -> None:
        try:
            event = json.loads(message.data.decode("utf-8"))
            if event.get("engine") != "conventional":
                message.ack()
                return
            job_id = str(event.get("job_id", ""))
            self._active_job = job_id
            self._active_shot = (job_id, str(event.get("scene_id", "")), str(event.get("shot_id", ""))) if event.get("job_type") == "production_shot" else None
            self._active_assembly_job = job_id if event.get("job_type") == "production_assemble" else None
            heartbeat = self._start_heartbeat(job_id) if job_id else None
            try:
                if event.get("job_type") == "production_shot":
                    self.process_shot(event)
                elif event.get("job_type") == "production_assemble":
                    self.process_assembly(event)
                else:
                    message.ack()
                    return
            finally:
                self._heartbeat_stop.set()
                if heartbeat:
                    heartbeat.join(timeout=2)
                self._active_job = None
                self._active_shot = None
                self._active_assembly_job = None
            message.ack()
        except Exception as exc:
            LOG.exception("Conventional production task failed")
            try:
                failed_event = json.loads(message.data.decode("utf-8"))
                job_id = str(failed_event.get("job_id", ""))
                if job_id:
                    if failed_event.get("job_type") == "production_shot":
                        project_database.release_shot_lease(
                            job_id, str(failed_event.get("scene_id", "")),
                            str(failed_event.get("shot_id", "")), self.worker_id
                        )
                    elif failed_event.get("job_type") == "production_assemble":
                        project_database.release_assembly_lease(job_id, self.worker_id)
                    fail_production(
                        job_id, str(exc), retryable=True,
                        scene_id=str(failed_event.get("scene_id", "")) if failed_event.get("job_type") == "production_shot" else None,
                        shot_id=str(failed_event.get("shot_id", "")) if failed_event.get("job_type") == "production_shot" else None,
                    )
                message.ack()
            except Exception:
                LOG.exception("Could not persist conventional worker failure; requesting redelivery")
                message.nack()

    def _recovery_loop(self) -> None:
        while not self._recovery_stop.wait(60):
            try:
                count = recover_stale_productions("conventional")
                if count:
                    LOG.warning("Requeued %s stale Conventional Cinema jobs", count)
            except Exception:
                LOG.exception("Conventional production recovery scan failed")
    def run(self) -> None:
        try:
            count = recover_stale_productions("conventional", stale_after_seconds=180)
            if count:
                LOG.warning("Recovered %s Conventional Cinema jobs at startup", count)
        except Exception:
            LOG.exception("Conventional startup recovery failed")
        threading.Thread(target=self._recovery_loop, daemon=True).start()
        flow = pubsub_v1.types.FlowControl(max_messages=1, max_lease_duration=3600)
        future = self.subscriber.subscribe(
            self.subscription_path,
            callback=self.callback,
            flow_control=flow,
        )
        LOG.info("Conventional Cinema worker listening on %s", self.subscription_path)
        try:
            future.result()
        except KeyboardInterrupt:
            future.cancel()
            future.result(timeout=30)


if __name__ == "__main__":
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    ConventionalCinemaWorker().run()
