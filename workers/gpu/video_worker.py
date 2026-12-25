"""Wan 2.2 TI2V-5B GCP video generation worker.

Consumes the video-specific Pub/Sub subscription, runs text-to-video or
image-to-video using the official Wan2.2 generate.py entrypoint, and stores the
finished MP4 in the user's private project library.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import uuid
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import torch
from google.cloud import pubsub_v1, storage
from huggingface_hub import snapshot_download

from backend.app.media_jobs import update_media_job
from backend.app.user_storage import save_generated_media
from backend.app.speech.maya_http import LocalTTSHTTP
from backend.app import project_database
from backend.app.production_service import advance_production, complete_shot, fail_production, recover_stale_productions
from workers.gpu.ai_cinema import (
    build_ai_shot_prompt,
    build_ai_standard_frame_prompt,
    resolve_voice_assignment,
    select_character_reference,
    stable_shot_seed,
    validate_wan_hardware,
)
from workers.production_runtime import (
    assemble_production, save_intermediate_audio, save_intermediate_clip, save_intermediate_image,
)
from workers.gpu.imax_expansion import generate_scene_frame_variants

LOG = logging.getLogger("studiovoice.video_worker")
MODEL_ID = "Wan-AI/Wan2.2-TI2V-5B"
PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ["GCP_PROJECT_ID"]
BUCKET_NAME = os.environ["STUDIOVOICE_GCS_BUCKET"]
SUBSCRIPTION_NAME = os.environ.get("STUDIOVOICE_VIDEO_SUBSCRIPTION", "studiovoice-video-worker")
WAN_REPO_DIR = Path(os.environ.get("WAN_REPO_DIR", "/opt/Wan2.2"))
WAN_MODEL_DIR = Path(os.environ.get("WAN_MODEL_DIR", "/work/models/Wan2.2-TI2V-5B"))


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def video_size(orientation: str) -> str:
    return "1280*704" if orientation == "landscape" else "704*1280"


def frame_count(duration_seconds: int) -> int:
    # Wan requires 4n+1 frames. 24fps: 5s=121, 8s=193, 10s=241.
    if duration_seconds not in {5, 8, 10}:
        raise ValueError("Video duration must be 5, 8 or 10 seconds.")
    return duration_seconds * 24 + 1


def cinematic_prompt(prompt: str, visual_style: str) -> str:
    styles = {
        "realistic": (
            "Photorealistic live-action feature-film cinematography, believable human anatomy, "
            "natural skin and fabric textures, realistic environment, physically plausible motion, "
            "cinematic lensing, nuanced lighting and film-grade color."
        ),
        "3d": (
            "High-end 3D animated feature-film visual style, expressive stylized human characters, "
            "detailed physically based materials, coherent character anatomy, cinematic global illumination, "
            "polished theatrical animation quality."
        ),
        "2d": (
            "High-end 2D theatrical animation, carefully drawn character silhouettes, expressive hand-illustrated "
            "facial features, painterly backgrounds, deliberate animation timing and consistent linework."
        ),
    }
    style = styles.get(visual_style)
    if not style:
        raise ValueError("Unknown video visual style.")
    return (
        f"{style} "
        "A deliberate film shot with stable subject identity and coherent movement. "
        "Avoid subtitles, captions, titles, logos, watermarks and on-screen text. "
        f"Scene direction: {prompt.strip()}"
    )


class WanVideoWorker:
    def __init__(self) -> None:
        minimum_vram = float(os.environ.get("STUDIOVOICE_WAN_MIN_VRAM_GB", "24"))
        total_memory = torch.cuda.get_device_properties(0).total_memory if torch.cuda.is_available() else 0
        self.gpu_memory_gb = validate_wan_hardware(
            torch.cuda.is_available(), total_memory, minimum_vram_gb=minimum_vram
        )
        self.storage = storage.Client(project=PROJECT_ID)
        self.bucket = self.storage.bucket(BUCKET_NAME)
        self.subscriber = pubsub_v1.SubscriberClient()
        self.subscription_path = self.subscriber.subscription_path(PROJECT_ID, SUBSCRIPTION_NAME)
        self._lock = threading.Lock()
        self._heartbeat_stop = threading.Event()
        self._active_shot: tuple[str, str, str] | None = None
        self._active_assembly_job: str | None = None
        self.worker_id = uuid.uuid4().hex


    def _heartbeat_loop(self, job_id: str) -> None:
        while not self._heartbeat_stop.wait(20):
            try:
                job = project_database.get_job(job_id)
                if not job:
                    return
                now = datetime.now(timezone.utc)
                started_at = datetime.fromisoformat(job.get("started_at") or job.get("created_at"))
                eta_anchor = datetime.fromisoformat(job.get("eta_updated_at") or job.get("updated_at") or job.get("created_at"))
                elapsed = int(max(0, (now - started_at).total_seconds()))
                delta = max(0, int((now - eta_anchor).total_seconds()))
                remaining = max(0, int(job.get("remaining_seconds", 0)) - delta)
                if self._active_shot:
                    project_database.renew_shot_lease(*self._active_shot, self.worker_id)
                if self._active_assembly_job == job_id:
                    project_database.renew_assembly_lease(job_id, self.worker_id)
                project_database.update_job(job_id, {
                    "heartbeat_at": now.isoformat(),
                    "eta_updated_at": now.isoformat(),
                    "elapsed_seconds": elapsed,
                    "remaining_seconds": remaining,
                })
            except Exception:
                LOG.exception("Could not update AI production heartbeat for %s", job_id)

    def _start_heartbeat(self, job_id: str) -> threading.Thread:
        self._heartbeat_stop.clear()
        thread = threading.Thread(target=self._heartbeat_loop, args=(job_id,), daemon=True)
        thread.start()
        return thread

    def load_model_files(self) -> None:
        generate = WAN_REPO_DIR / "generate.py"
        if not generate.is_file():
            raise FileNotFoundError(f"Wan2.2 source was not found at {generate}.")
        WAN_MODEL_DIR.mkdir(parents=True, exist_ok=True)
        ready_marker = WAN_MODEL_DIR / ".studiovoice-model-ready"
        if not ready_marker.is_file() or not any(WAN_MODEL_DIR.rglob("*.safetensors")):
            disk = shutil.disk_usage(WAN_MODEL_DIR)
            free_gb = disk.free / 1_000_000_000
            minimum_disk_gb = float(os.environ.get("STUDIOVOICE_WAN_MIN_MODEL_DISK_GB", "42"))
            if free_gb < minimum_disk_gb:
                raise RuntimeError(
                    f"Wan 2.2 needs about 34.2 GB of model files plus download/cache headroom; "
                    f"only {free_gb:.1f} GB is free at {WAN_MODEL_DIR}. Mount a persistent model disk "
                    f"with at least {minimum_disk_gb:.0f} GB free before starting the AI worker."
                )
            LOG.info("Verifying/downloading %s into persistent model directory %s", MODEL_ID, WAN_MODEL_DIR)
            snapshot_download(
                repo_id=MODEL_ID,
                local_dir=str(WAN_MODEL_DIR),
                token=os.environ.get("HF_TOKEN") or None,
            )
            if not any(WAN_MODEL_DIR.rglob("*.safetensors")):
                raise RuntimeError("Wan model download completed without any safetensors weights.")
            ready_marker.write_text(MODEL_ID + "\n", encoding="utf-8")
        LOG.info(
            "Wan worker ready: GPU=%s, VRAM=%.2f GB, model=%s",
            torch.cuda.get_device_name(0),
            self.gpu_memory_gb,
            MODEL_ID,
        )

    def _reference_image(self, uri: str, destination: Path) -> None:
        if not uri.startswith("gs://"):
            raise ValueError("Character reference must be a private Cloud Storage URI.")
        bucket_name, object_name = uri[5:].split("/", 1)
        if bucket_name != BUCKET_NAME or not object_name.startswith("studiovoice/users/"):
            raise ValueError("Character reference is outside the private StudioVoice bucket.")
        blob = self.bucket.blob(object_name)
        if not blob.exists():
            raise FileNotFoundError("Character reference image was not found.")
        blob.download_to_filename(str(destination))

    def process(self, event: dict[str, Any]) -> None:
        job_id = str(event.get("job_id", ""))
        if not job_id or event.get("job_type") != "video_generation":
            raise ValueError("Unsupported or malformed video-generation event.")
        owner_uid = str(event.get("owner_uid", ""))
        project_id = str(event.get("project_id", ""))
        if not owner_uid or not owner_uid.replace("-", "").replace("_", "").isalnum():
            raise ValueError("Video job is missing a valid owner UID.")
        if not project_id or not project_id.replace("-", "").replace("_", "").isalnum():
            raise ValueError("Video job is missing a valid project ID.")

        job_blob = self.bucket.blob(f"studiovoice/jobs/{job_id}.json")
        if not job_blob.exists():
            raise FileNotFoundError(f"Video job {job_id} was not found.")
        job = json.loads(job_blob.download_as_text())
        if job.get("owner_uid") != owner_uid or job.get("job_type") != "video_generation":
            raise ValueError("Video job ownership or type did not match the queue event.")
        if job.get("status") == "completed":
            return
        if job.get("status") == "failed":
            raise ValueError(job.get("error") or "Video job has already failed.")

        visual_style = str(event.get("visual_style", "realistic"))
        prompt = cinematic_prompt(str(event.get("prompt", "")), visual_style)
        duration = int(event.get("duration_seconds", 5))
        orientation = str(event.get("orientation", "landscape"))
        frames = frame_count(duration)
        size = video_size(orientation)
        reference_uri = event.get("reference_image_uri")
        seed = int.from_bytes(os.urandom(4), "big")
        update_media_job(job_id, {
            "status": "processing",
            "progress": 8,
            "started_at": utc_now(),
            "model": MODEL_ID,
            "error": None,
        })

        with tempfile.TemporaryDirectory(prefix=f"studiovoice-video-{job_id[:8]}-") as temp:
            temp_dir = Path(temp)
            output_path = temp_dir / f"studiovoice-{job_id}.mp4"
            command = [
                "python", str(WAN_REPO_DIR / "generate.py"),
                "--task", "ti2v-5B",
                "--size", size,
                "--frame_num", str(frames),
                "--ckpt_dir", str(WAN_MODEL_DIR),
                "--offload_model", "True",
                "--convert_model_dtype",
                "--t5_cpu",
                "--base_seed", str(seed),
                "--save_file", str(output_path),
                "--prompt", prompt,
            ]
            if reference_uri:
                image_path = temp_dir / "character-reference.png"
                self._reference_image(str(reference_uri), image_path)
                command.extend(["--image", str(image_path)])

            self._update_log_start(job_id, seed, prompt, size, frames)
            LOG.info("Running Wan video job %s (%ss, %s)", job_id, duration, size)
            with self._lock:
                result = subprocess.run(
                    command,
                    cwd=str(WAN_REPO_DIR),
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=int(os.environ.get("STUDIOVOICE_VIDEO_TIMEOUT", "14400")),
                )
            if result.returncode != 0:
                tail = (result.stderr or result.stdout or "Unknown Wan inference error")[-5000:]
                raise RuntimeError(f"Wan inference failed (exit {result.returncode}): {tail}")
            if not output_path.is_file() or output_path.stat().st_size < 1024:
                raise RuntimeError("Wan completed without producing a valid MP4 file.")

            asset = save_generated_media(
                owner_uid,
                project_id,
                output_path,
                filename=f"studiovoice-{job_id}.mp4",
                content_type="video/mp4",
                media_type="video",
                title=f"Cinematic scene ({visual_style})",
                metadata={
                    "kind": "wan_scene_video",
                    "job_id": job_id,
                    "model": MODEL_ID,
                    "visual_style": visual_style,
                    "duration_seconds": duration,
                    "orientation": orientation,
                    "width": 1280 if orientation == "landscape" else 704,
                    "height": 704 if orientation == "landscape" else 1280,
                    "fps": 24,
                    "seed": seed,
                    "prompt": prompt,
                    "character_id": (event.get("character") or {}).get("id"),
                },
            )
        update_media_job(job_id, {
            "status": "completed",
            "progress": 100,
            "assets": [{
                "asset_id": asset["asset_id"],
                "project_id": asset["project_id"],
                "gs_uri": asset["gs_uri"],
                "media_type": "video",
                "content_type": "video/mp4",
                "size_bytes": asset["size_bytes"],
            }],
            "completed_at": utc_now(),
            "error": None,
        })
        LOG.info("Video job %s saved as media asset %s", job_id, asset["asset_id"])

    def _update_log_start(self, job_id: str, seed: int, prompt: str, size: str, frames: int) -> None:
        update_media_job(job_id, {
            "progress": 12,
            "model": MODEL_ID,
            "seed": seed,
            "render": {"size": size, "frame_count": frames, "fps": 24, "prompt": prompt},
        })


    def _finalize_cancelled_production_shot(
        self, job_id: str, scene_id: str, shot_id: str
    ) -> bool:
        latest = project_database.get_job(job_id)
        if not latest or not latest.get("cancel_requested"):
            return False
        result = project_database.finalize_production_cancellation(
            job_id,
            scene_id=scene_id,
            shot_id=shot_id,
            worker_id=self.worker_id,
            stage_detail=(
                "AI Cinema production cancelled at a safe shot boundary. "
                "Completed checkpoints are preserved; the worker will process the next queued production."
            ),
        )
        LOG.info("AI Cinema cancellation finalized for %s (status=%s)", job_id, result.get("status"))
        return result.get("status") in {"cancelled", "completed", "failed", "superseded"}

    def process_production_shot(self, event: dict[str, Any]) -> None:
        job_id = str(event.get("job_id", ""))
        scene_id = str(event.get("scene_id", ""))
        shot_id = str(event.get("shot_id", ""))
        job = project_database.get_job(job_id)
        if not job or job.get("engine") != "ai" or job.get("job_type") != "movie_production":
            raise ValueError("AI movie production job was not found.")
        if job.get("status") in {"completed", "failed", "cancelled"}:
            return
        if job.get("cancel_requested"):
            project_database.finalize_production_cancellation(
                job_id,
                scene_id=scene_id,
                shot_id=shot_id,
                stage_detail=(
                    "AI Cinema production cancelled before this queued shot started. "
                    "The worker will continue with the next queued production."
                ),
            )
            return
        scene = next((item for item in project_database.list_scenes(job_id) if item["scene_id"] == scene_id), None)
        shots = project_database.list_shots(job_id, scene_id)
        shot = next((item for item in shots if item["shot_id"] == shot_id), None)
        if not scene or not shot:
            raise ValueError("AI storyboard scene or shot was not found.")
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

        started = __import__("time").monotonic()
        project_database.update_shot(job_id, scene_id, shot_id, {
            "status": "processing",
            "started_at": utc_now(),
            "worker": "wan2.2-gpu",
        })
        if not job.get("started_at"):
            started_at = utc_now()
            project_database.update_job(job_id, {
                "started_at": started_at,
                "eta_updated_at": started_at,
                "status": "processing",
                "current_stage": "rendering",
                "stage_detail": "Wan 2.2 AI Cinema worker started.",
            })

        visual_style = str(job.get("visual_style", "realistic"))
        export_profile = job.get("export_profile") or {}
        aspect_ratio = str(export_profile.get("aspect_ratio") or "16:9")
        prompt = build_ai_shot_prompt(job, scene, shot)
        duration = int(shot.get("duration_seconds", job.get("shot_duration_seconds", 8)))
        orientation = str(job.get("orientation", "landscape"))
        frames = frame_count(duration)
        size = video_size(orientation)
        seed = stable_shot_seed(job_id, scene_id, shot_id)
        reference_uri = select_character_reference(job, shot)

        with tempfile.TemporaryDirectory(prefix=f"studiovoice-ai-shot-{job_id[:8]}-") as temp:
            temp_dir = Path(temp)
            output_path = temp_dir / f"{shot_id}.mp4"
            scene_image_path = None

            if aspect_ratio in {"1.43", "1.90", "2.39"}:
                # Generate a protected standard frame first, then outpaint the missing
                # top/bottom (1.43) or side (1.90 / 2.39) scene content.
                standard_frame_path = temp_dir / f"{shot_id}-standard-16x9.png"
                expanded_frame_path = temp_dir / f"{shot_id}-expanded-{aspect_ratio}.png"
                background_path = None
                if job.get("background_uri"):
                    background_path = temp_dir / f"{shot_id}-uploaded-background"
                    self._reference_image(str(job["background_uri"]), background_path)
                frame_result = generate_scene_frame_variants(
                    prompt=build_ai_standard_frame_prompt(job, scene, shot),
                    aspect_ratio=aspect_ratio,
                    seed=seed,
                    standard_output=standard_frame_path,
                    expanded_output=expanded_frame_path,
                    source_image=background_path,
                )
                standard_record = save_intermediate_image(
                    job_id, scene_id, shot_id, "standard-16x9", standard_frame_path
                )
                expanded_variant = "expanded-" + aspect_ratio
                expanded_record = save_intermediate_image(
                    job_id, scene_id, shot_id, expanded_variant, expanded_frame_path
                )
                project_database.update_shot(job_id, scene_id, shot_id, {
                    "standard_frame_uri": standard_record["uri"],
                    "expanded_frame_uri": expanded_record["uri"],
                    "expanded_frame_aspect": aspect_ratio,
                    "scene_frame_generation": {
                        "source_aspect": "16:9",
                        "expanded_aspect": aspect_ratio,
                        "model": frame_result["model"],
                        "method": frame_result["method"],
                        "width": frame_result["expanded_width"],
                        "height": frame_result["expanded_height"],
                    },
                })
                # Wan TI2V image-to-video derives its output aspect from this
                # expanded image while using --size as the supported area tier.
                scene_image_path = expanded_frame_path
                reference_uri = None

            dialogue_text = str(shot.get("dialogue_text") or shot.get("narration_text") or "").strip()
            dialogue_cue = shot.get("dialogue_audio_cue")
            if dialogue_text and not dialogue_cue:
                if not os.environ.get("STUDIOVOICE_TTS_URL") or not os.environ.get("STUDIOVOICE_TTS_TOKEN"):
                    raise RuntimeError(
                        "AI Cinema dialogue requires STUDIOVOICE_TTS_URL and STUDIOVOICE_TTS_TOKEN "
                        "for the authenticated private speech service. Configure the internal TTS "
                        "service before running AI dialogue shots."
                    )
                speech_speaker = str(shot.get("speech_speaker") or shot.get("speaker") or "NARRATOR")
                language, voice_id = resolve_voice_assignment(
                    job.get("voice_assignments") or {}, speech_speaker, dialogue_text
                )
                tts_bytes = LocalTTSHTTP().synthesize(dialogue_text, language, voice_id)
                audio_path = temp_dir / f"{shot_id}-dialogue.wav"
                audio_path.write_bytes(tts_bytes)
                with wave.open(str(audio_path), "rb") as wav_file:
                    audio_duration = wav_file.getnframes() / float(wav_file.getframerate())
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
            command = [
                "python", str(WAN_REPO_DIR / "generate.py"),
                "--task", "ti2v-5B",
                "--size", size,
                "--frame_num", str(frames),
                "--ckpt_dir", str(WAN_MODEL_DIR),
                "--offload_model", "True",
                "--convert_model_dtype",
                "--t5_cpu",
                "--base_seed", str(seed),
                "--save_file", str(output_path),
                "--prompt", prompt,
            ]
            if scene_image_path is not None:
                command.extend(["--image", str(scene_image_path)])
            elif reference_uri:
                image_path = temp_dir / "shot-reference.png"
                self._reference_image(str(reference_uri), image_path)
                command.extend(["--image", str(image_path)])
            project_database.update_shot(job_id, scene_id, shot_id, {
                "seed": seed,
                "model": MODEL_ID,
                "prompt": prompt,
                "size": size,
                "frame_count": frames,
            })
            LOG.info("Wan shot %s / %s: %ss at %s", job_id, shot_id, duration, size)
            if self._finalize_cancelled_production_shot(job_id, scene_id, shot_id):
                return
            with self._lock:
                result = subprocess.run(
                    command,
                    cwd=str(WAN_REPO_DIR),
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=int(os.environ.get("STUDIOVOICE_VIDEO_TIMEOUT", "14400")),
                )
            if result.returncode != 0:
                tail = (result.stderr or result.stdout or "Unknown Wan inference error")[-5000:]
                raise RuntimeError(f"Wan inference failed (exit {result.returncode}): {tail}")
            if not output_path.is_file() or output_path.stat().st_size < 1024:
                raise RuntimeError("Wan completed without producing a valid scene clip.")
            # The current Wan shot finishes before cancellation is committed.
            # Do not upload a clip if the owner cancelled during inference.
            if self._finalize_cancelled_production_shot(job_id, scene_id, shot_id):
                return
            stored = save_intermediate_clip(job_id, scene_id, shot_id, output_path)

        complete_shot(
            job_id, scene_id, shot_id, stored["uri"],
            __import__("time").monotonic() - started, stored["size_bytes"],
            worker_id=self.worker_id,
        )

    def process_production_assembly(self, event: dict[str, Any]) -> None:
        job_id = str(event.get("job_id", ""))
        job = project_database.get_job(job_id)
        if not job or job.get("engine") != "ai":
            raise ValueError("AI production assembly job was not found.")
        if job.get("status") == "completed":
            return
        if job.get("cancel_requested"):
            advance_production(job_id)
            return
        claim = project_database.claim_assembly(job_id, self.worker_id)
        if claim in {"busy", "completed", "failed", "cancelled"}:
            return
        assemble_production(job_id)

    def callback(self, message) -> None:
        try:
            event = json.loads(message.data.decode("utf-8"))
            if event.get("engine") == "ai" and event.get("job_type") in {"production_shot", "production_assemble"}:
                job_id = str(event.get("job_id", ""))
                self._active_shot = (job_id, str(event.get("scene_id", "")), str(event.get("shot_id", ""))) if event.get("job_type") == "production_shot" else None
                self._active_assembly_job = job_id if event.get("job_type") == "production_assemble" else None
                heartbeat = self._start_heartbeat(job_id) if job_id else None
                try:
                    if event.get("job_type") == "production_shot":
                        self.process_production_shot(event)
                    else:
                        self.process_production_assembly(event)
                finally:
                    self._heartbeat_stop.set()
                    if heartbeat:
                        heartbeat.join(timeout=2)
                    self._active_shot = None
                    self._active_assembly_job = None
                message.ack()
                return
            if event.get("job_type") != "video_generation":
                message.ack()
                return
            self.process(event)
            message.ack()
        except Exception as exc:
            LOG.exception("Video generation message failed")
            try:
                failed_event = json.loads(message.data.decode("utf-8"))
                job_id = str(failed_event.get("job_id", ""))
                if job_id:
                    if failed_event.get("job_type") in {"production_shot", "production_assemble"}:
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
                    else:
                        update_media_job(job_id, {
                            "status": "failed",
                            "error": str(exc)[-2000:],
                        })
                message.ack()
            except Exception:
                LOG.exception("Could not persist video job failure; requesting retry")
                message.nack()

    def _recovery_loop(self) -> None:
        while True:
            __import__("time").sleep(60)
            try:
                count = recover_stale_productions("ai")
                if count:
                    LOG.warning("Requeued %s stale AI Cinema jobs", count)
            except Exception:
                LOG.exception("AI production recovery scan failed")
    def run(self) -> None:
        try:
            count = recover_stale_productions("ai", stale_after_seconds=180)
            if count:
                LOG.warning("Recovered %s AI Cinema jobs at startup", count)
        except Exception:
            LOG.exception("AI startup recovery failed")
        self.load_model_files()
        threading.Thread(target=self._recovery_loop, daemon=True).start()
        flow = pubsub_v1.types.FlowControl(max_messages=1, max_lease_duration=3_600)
        future = self.subscriber.subscribe(
            self.subscription_path,
            callback=self.callback,
            flow_control=flow,
        )
        LOG.info("Wan video worker subscribed to %s", self.subscription_path)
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
    WanVideoWorker().run()
