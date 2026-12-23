"""Wan 2.2 TI2V-5B GCP video generation worker.

Consumes the video-specific Pub/Sub subscription, runs text-to-video or
image-to-video using the official Wan2.2 generate.py entrypoint, and stores the
finished MP4 in the user's private project library.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import torch
from google.cloud import pubsub_v1, storage
from huggingface_hub import snapshot_download

from backend.app.media_jobs import update_media_job
from backend.app.user_storage import save_generated_media

LOG = logging.getLogger("studiovoice.video_worker")
MODEL_ID = "Wan-AI/Wan2.2-TI2V-5B"
PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ["GCP_PROJECT_ID"]
BUCKET_NAME = os.environ["STUDIOVOICE_GCS_BUCKET"]
SUBSCRIPTION_NAME = os.environ.get("STUDIOVOICE_VIDEO_SUBSCRIPTION", "studiovoice-video-worker")
WAN_REPO_DIR = Path(os.environ.get("WAN_REPO_DIR", "/opt/Wan2.2"))
WAN_MODEL_DIR = Path(os.environ.get("WAN_MODEL_DIR", "/models/Wan2.2-TI2V-5B"))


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
        if not torch.cuda.is_available():
            raise RuntimeError("Wan video generation requires a CUDA-enabled GCP GPU VM.")
        self.storage = storage.Client(project=PROJECT_ID)
        self.bucket = self.storage.bucket(BUCKET_NAME)
        self.subscriber = pubsub_v1.SubscriberClient()
        self.subscription_path = self.subscriber.subscription_path(PROJECT_ID, SUBSCRIPTION_NAME)
        self._lock = threading.Lock()

    def load_model_files(self) -> None:
        generate = WAN_REPO_DIR / "generate.py"
        if not generate.is_file():
            raise FileNotFoundError(f"Wan2.2 source was not found at {generate}.")
        WAN_MODEL_DIR.mkdir(parents=True, exist_ok=True)
        required = WAN_MODEL_DIR / "diffusion_pytorch_model.safetensors"
        if not required.exists():
            LOG.info("Downloading %s to persistent model directory %s", MODEL_ID, WAN_MODEL_DIR)
            snapshot_download(
                repo_id=MODEL_ID,
                local_dir=str(WAN_MODEL_DIR),
                token=os.environ.get("HF_TOKEN") or None,
            )
        LOG.info(
            "Wan worker ready: GPU=%s, VRAM=%.1f GiB, model=%s",
            torch.cuda.get_device_name(0),
            torch.cuda.get_device_properties(0).total_memory / (1024 ** 3),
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

    def callback(self, message) -> None:
        try:
            event = json.loads(message.data.decode("utf-8"))
            if event.get("job_type") != "video_generation":
                message.ack()
                return
            self.process(event)
            message.ack()
        except Exception as exc:
            LOG.exception("Video generation message failed")
            try:
                event = json.loads(message.data.decode("utf-8"))
                job_id = str(event.get("job_id", ""))
                if job_id:
                    update_media_job(job_id, {
                        "status": "failed",
                        "error": str(exc)[-2000:],
                    })
                message.ack()
            except Exception:
                LOG.exception("Could not persist video job failure; requesting retry")
                message.nack()

    def run(self) -> None:
        self.load_model_files()
        flow = pubsub_v1.types.FlowControl(max_messages=1, max_lease_duration=14_400)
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
