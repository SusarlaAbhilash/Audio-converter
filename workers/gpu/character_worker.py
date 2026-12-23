"""GCP Pub/Sub GPU worker for original FLUX cinematic character portraits.

Run this service on a private Compute Engine GPU VM with a service account that
can consume the configured Pub/Sub subscription and write to the private asset
bucket. It is not an internet-facing HTTP service.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
from datetime import datetime, timezone
from io import BytesIO
from typing import Any

import torch
from diffusers import FluxPipeline
from google.cloud import pubsub_v1, storage

LOG = logging.getLogger("studiovoice.character_worker")
MODEL_ID = os.environ.get("STUDIOVOICE_CHARACTER_MODEL", "black-forest-labs/FLUX.1-schnell")
BUCKET_NAME = os.environ["STUDIOVOICE_GCS_BUCKET"]
PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ["GCP_PROJECT_ID"]
SUBSCRIPTION_NAME = os.environ.get("STUDIOVOICE_MEDIA_SUBSCRIPTION", "studiovoice-media-worker")
ASSET_PREFIX = "studiovoice/users/"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_prompt(character: dict[str, Any], visual_style: str = "realistic") -> str:
    name = str(character.get("name", "Original Character")).strip()
    description = str(character.get("description", "")).strip()
    style_prompts = {
        "realistic": "Photorealistic live-action human casting portrait, realistic anatomy and skin texture, natural eyes, individual hair strands, believable wardrobe materials, cinematic 85mm portrait photography, restrained professional film lighting, shallow depth of field and sophisticated feature-film color grading.",
        "3d": "Premium 3D animated feature-film human character, expressive stylized anatomy, sculpted face, detailed physically based skin, hair and fabric shaders, cinematic global illumination, expressive eyes and polished studio animation quality.",
        "2d": "Original 2D hand-illustrated animated human character, refined character-design artwork, expressive linework, painterly shading, carefully designed color palette and wardrobe, high-end theatrical animation production art, clean silhouette and readable facial features.",
    }
    style = style_prompts.get(visual_style, style_prompts["realistic"])
    return (
        "Design an original fictional human character for a feature-film screenplay. "
        + style + " Head-and-shoulders portrait, neutral but emotionally expressive face, "
        "looking slightly toward camera, clear facial features, no text, no watermark, no logos. "
        f"Character name for internal reference: {name}. "
        f"Character design brief: {description}. "
        "Invent a new person; do not imitate an actor, celebrity, public figure or existing copyrighted character."
    )


class CharacterDesignWorker:
    def __init__(self) -> None:
        if not torch.cuda.is_available():
            raise RuntimeError("The character-design worker requires a CUDA-enabled GCP GPU VM.")
        self.storage = storage.Client(project=PROJECT_ID)
        self.bucket = self.storage.bucket(BUCKET_NAME)
        self.subscriber = pubsub_v1.SubscriberClient()
        self.subscription_path = self.subscriber.subscription_path(PROJECT_ID, SUBSCRIPTION_NAME)
        self.pipeline: FluxPipeline | None = None
        self._lock = threading.Lock()

    def load_model(self) -> None:
        token = os.environ.get("HF_TOKEN")
        properties = torch.cuda.get_device_properties(0)
        memory_gib = properties.total_memory / (1024 ** 3)
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        LOG.info("Loading %s on %s (%.1f GiB VRAM)", MODEL_ID, properties.name, memory_gib)
        self.pipeline = FluxPipeline.from_pretrained(
            MODEL_ID,
            torch_dtype=dtype,
            token=token,
        )
        if memory_gib < 40:
            self.pipeline.enable_model_cpu_offload()
        else:
            self.pipeline.to("cuda")
        self.pipeline.set_progress_bar_config(disable=True)
        LOG.info("Character design model loaded")

    def _read_job(self, job_id: str) -> dict[str, Any]:
        blob = self.bucket.blob(f"studiovoice/jobs/{job_id}.json")
        if not blob.exists():
            raise ValueError(f"Job metadata for {job_id} was not found.")
        return json.loads(blob.download_as_text())

    def _update_job(self, job_id: str, values: dict[str, Any]) -> None:
        allowed = {"status", "progress", "assets", "error", "started_at", "completed_at", "model"}
        if set(values) - allowed:
            raise ValueError("Invalid worker job update.")
        blob = self.bucket.blob(f"studiovoice/jobs/{job_id}.json")
        document = json.loads(blob.download_as_text())
        document.update(values)
        document["updated_at"] = utc_now()
        blob.upload_from_string(json.dumps(document, ensure_ascii=False), content_type="application/json")

    def process(self, event: dict[str, Any]) -> None:
        job_id = str(event.get("job_id", ""))
        if not job_id or event.get("job_type") != "character_design":
            raise ValueError("Unsupported or malformed media job.")
        document = self._read_job(job_id)
        if document.get("status") == "completed":
            return
        if document.get("status") == "failed":
            raise ValueError(document.get("error") or "This job was previously marked failed.")
        if self.pipeline is None:
            raise RuntimeError("FLUX pipeline is not loaded.")
        character = event.get("character") or document.get("character") or {}
        count = max(1, min(4, int(event.get("candidate_count", 4))))
        self._update_job(job_id, {
            "status": "processing",
            "progress": 5,
            "started_at": utc_now(),
            "model": MODEL_ID,
            "error": None,
        })
        assets: list[dict[str, Any]] = []
        visual_style = str(event.get("visual_style", document.get("visual_style", "realistic")))
        prompt = build_prompt(character, visual_style)
        with self._lock:
            for index in range(count):
                seed = int.from_bytes(os.urandom(4), "big")
                generator = torch.Generator(device="cpu").manual_seed(seed)
                result = self.pipeline(
                    prompt=prompt,
                    height=1024,
                    width=1024,
                    num_inference_steps=4,
                    guidance_scale=0.0,
                    generator=generator,
                )
                image = result.images[0]
                buffer = BytesIO()
                image.save(buffer, format="PNG", optimize=True)
                owner_uid = str(event.get("owner_uid", document.get("owner_uid", "")))
                if not owner_uid or not owner_uid.replace("-", "").replace("_", "").isalnum():
                    raise ValueError("Character job has no valid owner UID.")
                object_name = (
                    f"{ASSET_PREFIX}{owner_uid}/projects/{event.get('project_id', 'default')}/"
                    f"characters/{character.get('id', job_id)}/generation/{job_id}/candidate-{index + 1:02d}.png"
                )
                blob = self.bucket.blob(object_name)
                blob.upload_from_string(buffer.getvalue(), content_type="image/png")
                assets.append({
                    "name": f"Candidate {index + 1}",
                    "uri": f"gs://{BUCKET_NAME}/{object_name}",
                    "content_type": "image/png",
                    "width": image.width,
                    "height": image.height,
                    "seed": seed,
                    "prompt": prompt,
                })
                self._update_job(job_id, {
                    "status": "processing",
                    "progress": int(5 + ((index + 1) / count) * 90),
                    "assets": assets,
                })
        self._update_job(job_id, {
            "status": "completed",
            "progress": 100,
            "assets": assets,
            "completed_at": utc_now(),
            "error": None,
        })
        LOG.info("Completed character design job %s with %s candidates", job_id, len(assets))

    def callback(self, message) -> None:
        try:
            event = json.loads(message.data.decode("utf-8"))
            if event.get("job_type") != "character_design":
                message.ack()
                return
            self.process(event)
            message.ack()
        except Exception:
            LOG.exception("Character design message failed")
            # The job is marked failed so Pub/Sub redelivery does not spend GPU
            # time repeatedly on deterministic model or validation errors.
            try:
                event = json.loads(message.data.decode("utf-8"))
                job_id = str(event.get("job_id", ""))
                if job_id:
                    self._update_job(job_id, {
                        "status": "failed",
                        "error": "GPU worker failed. Inspect the worker logs for the full diagnostic.",
                    })
                message.ack()
            except Exception:
                LOG.exception("Could not persist failure state; requesting Pub/Sub retry")
                message.nack()

    def run(self) -> None:
        self.load_model()
        flow = pubsub_v1.types.FlowControl(max_messages=1, max_lease_duration=3600)
        future = self.subscriber.subscribe(
            self.subscription_path,
            callback=self.callback,
            flow_control=flow,
        )
        LOG.info("Subscribed to %s", self.subscription_path)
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
    CharacterDesignWorker().run()
