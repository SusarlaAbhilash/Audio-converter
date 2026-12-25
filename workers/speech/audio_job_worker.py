"""Durable Pub/Sub consumer for Audio Studio screenplay WAV renders."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from google.cloud import pubsub_v1

from backend.app import project_database, user_storage
from backend.app.audio_jobs import _publish
from backend.app.parser import parse_screenplay
from backend.app.renderer import RenderCancelled, render_screenplay
from backend.app.speech.maya_http import LocalTTSHTTP

LOG = logging.getLogger("studiovoice.audio_worker")
PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ["GCP_PROJECT_ID"]
SUBSCRIPTION_NAME = os.environ.get("STUDIOVOICE_AUDIO_SUBSCRIPTION", "studiovoice-audio-worker")
MAX_ATTEMPTS = max(1, int(os.environ.get("STUDIOVOICE_AUDIO_MAX_ATTEMPTS", "5")))
STALE_SECONDS = max(60, int(os.environ.get("STUDIOVOICE_AUDIO_STALE_SECONDS", "180")))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _age_seconds(value: str | None) -> float:
    try:
        return max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(str(value))).total_seconds())
    except (TypeError, ValueError):
        return STALE_SECONDS + 1


class AudioRenderWorker:
    def __init__(self) -> None:
        self.subscriber = pubsub_v1.SubscriberClient()
        self.subscription_path = self.subscriber.subscription_path(PROJECT_ID, SUBSCRIPTION_NAME)
        self.worker_id = uuid.uuid4().hex
        self._heartbeat_stop = threading.Event()
        self.engine = LocalTTSHTTP(
            base_url="http://127.0.0.1:8080",
            timeout_seconds=float(os.environ.get("STUDIOVOICE_TTS_TIMEOUT", "600")),
            auth_token=os.environ.get("STUDIOVOICE_TTS_TOKEN", ""),
        )

    def _heartbeat(self, job_id: str) -> None:
        while not self._heartbeat_stop.wait(20):
            try:
                project_database.renew_audio_render_lease(job_id, self.worker_id)
                project_database.update_job(job_id, {
                    "heartbeat_at": _now(),
                    "stage_detail": "Audio Studio worker is generating the screenplay WAV.",
                })
            except Exception:
                LOG.exception("Could not renew Audio Studio heartbeat for %s", job_id)

    def _cancel_requested(self, job_id: str) -> bool:
        job = project_database.get_job(job_id)
        return bool(job and job.get("cancel_requested"))

    def _mark_cancelled(self, job_id: str) -> None:
        current = project_database.get_job(job_id) or {}
        project_database.update_job(job_id, {
            "status": "cancelled",
            "current_stage": "cancelled",
            "progress": min(99, int(current.get("progress", 0))),
            "lease_owner": None,
            "lease_expires_at": None,
            "completed_at": _now(),
            "stage_detail": "Audio task stopped after the owner's manual cancellation request.",
        })

    def process(self, job_id: str) -> None:
        job = project_database.get_job(job_id)
        if not job or job.get("job_type") != "audio_render":
            raise ValueError("Audio Studio render job was not found.")
        claim = project_database.claim_audio_render_job(job_id, self.worker_id)
        if claim in {"busy", "completed", "failed", "cancelled"}:
            if claim == "cancelled" and job.get("cancel_requested"):
                self._mark_cancelled(job_id)
            return
        if claim != "claimed":
            return
        # Load the immutable screenplay only after this worker owns the lease.
        script_text = project_database.get_job_script(job_id)

        self._heartbeat_stop.clear()
        heartbeat = threading.Thread(target=self._heartbeat, args=(job_id,), daemon=True)
        heartbeat.start()
        try:
            job = project_database.get_job(job_id) or job
            job["script"] = script_text
            if job.get("cancel_requested"):
                self._mark_cancelled(job_id)
                return

            parsed = parse_screenplay(script_text)

            def progress(completed: int, total: int) -> None:
                project_database.update_job(job_id, {
                    "progress": min(95, 5 + int(90 * completed / max(1, total))),
                    "current_stage": "rendering",
                    "stage_detail": f"Generated speech for {completed} of {total} screenplay segments.",
                })

            audio_bytes = render_screenplay(
                parsed,
                job.get("assignments") or {},
                str(job["language"]),
                self.engine,
                int(job.get("pause_ms", 450)),
                bool(job.get("include_narration", True)),
                progress_callback=progress,
                cancel_check=lambda: self._cancel_requested(job_id),
            )
            if self._cancel_requested(job_id):
                self._mark_cancelled(job_id)
                return

            import tempfile
            with tempfile.TemporaryDirectory(prefix=f"studiovoice-audio-{job_id[:8]}-") as directory:
                path = Path(directory) / f"studiovoice-{job_id}-{job['language']}.wav"
                path.write_bytes(audio_bytes)
                record = user_storage.save_generated_media(
                    job["owner_uid"],
                    job["project_id"],
                    path,
                    filename=f"studiovoice-{job['language']}-{job_id[:8]}.wav",
                    content_type="audio/wav",
                    media_type="audio",
                    title=f"Screenplay narration ({str(job['language']).upper()})",
                    metadata={
                        "kind": "screenplay_narration",
                        "job_id": job_id,
                        "language": job["language"],
                        "segments": int(job["segments_total"]),
                        "created_by": "Audio Studio",
                    },
                    script_text=job["script"],
                )

            project_database.update_job(job_id, {
                "status": "completed",
                "progress": 100,
                "current_stage": "completed",
                "output_asset_id": record["asset_id"],
                "assets": [{
                    "asset_id": record["asset_id"],
                    "project_id": record["project_id"],
                    "media_type": "audio",
                    "title": record["title"],
                    "size_bytes": record["size_bytes"],
                }],
                "lease_owner": None,
                "lease_expires_at": None,
                "completed_at": _now(),
                "stage_detail": "WAV generated and saved permanently to the Audio Library.",
            })
        except RenderCancelled:
            self._mark_cancelled(job_id)
        finally:
            self._heartbeat_stop.set()
            heartbeat.join(timeout=3)
            project_database.release_audio_render_lease(job_id, self.worker_id)

    def _fail_or_retry(self, job_id: str, error: Exception) -> None:
        job = project_database.get_job(job_id)
        if not job or job.get("status") in {"completed", "cancelled"}:
            return
        attempts = int(job.get("attempt_count", 0))
        message = str(error)[-2000:]
        if attempts < MAX_ATTEMPTS:
            project_database.update_job(job_id, {
                "status": "queued",
                "current_stage": "retrying",
                "progress": int(job.get("progress", 0)),
                "error": message,
                "last_error": message,
                "lease_owner": None,
                "lease_expires_at": None,
                "queue_published_at": _now(),
                "stage_detail": f"Audio task failed. Retrying from the saved request ({attempts}/{MAX_ATTEMPTS}).",
            })
            _publish(job_id)
        else:
            project_database.update_job(job_id, {
                "status": "failed",
                "current_stage": "failed",
                "error": str(error)[-4000:],
                "lease_owner": None,
                "lease_expires_at": None,
                "stage_detail": f"Audio task reached its {MAX_ATTEMPTS}-attempt retry limit.",
            })

    def callback(self, message) -> None:
        try:
            event = json.loads(message.data.decode("utf-8"))
            if event.get("job_type") != "audio_render":
                message.ack()
                return
            job_id = str(event.get("job_id", ""))
            if not job_id:
                message.ack()
                return
            try:
                self.process(job_id)
                message.ack()
            except Exception as exc:
                LOG.exception("Audio Studio task failed: %s", job_id)
                try:
                    self._fail_or_retry(job_id, exc)
                    message.ack()
                except Exception:
                    LOG.exception("Could not persist Audio Studio failure; requesting redelivery")
                    message.nack()
        except Exception:
            LOG.exception("Could not decode Audio Studio Pub/Sub event")
            message.nack()

    def recover_stale_jobs(self) -> int:
        recovered = 0
        for job in project_database.list_active_jobs("audio_render"):
            status = job.get("status")
            if status == "processing":
                anchor = job.get("heartbeat_at") or job.get("updated_at") or job.get("created_at")
            else:
                anchor = job.get("queue_published_at") or job.get("updated_at") or job.get("created_at")
            if _age_seconds(anchor) < STALE_SECONDS:
                continue
            if bool(job.get("cancel_requested")):
                project_database.update_job(job["job_id"], {
                    "status": "cancelled",
                    "current_stage": "cancelled",
                    "lease_owner": None,
                    "lease_expires_at": None,
                    "stage_detail": "Audio task cancelled manually by the project owner.",
                })
                continue
            attempts = int(job.get("attempt_count", 0))
            if status == "processing":
                project_database.release_audio_render_lease(job["job_id"])
            if status == "processing" and attempts >= MAX_ATTEMPTS:
                project_database.update_job(job["job_id"], {
                    "status": "failed",
                    "current_stage": "failed",
                    "lease_owner": None,
                    "lease_expires_at": None,
                    "error": "Audio worker heartbeat expired after the retry limit.",
                    "stage_detail": "Audio task stopped after repeated worker interruption.",
                })
                continue
            project_database.update_job(job["job_id"], {
                "status": "queued",
                "current_stage": "recovering",
                "lease_owner": None,
                "lease_expires_at": None,
                "queue_published_at": _now(),
                "stage_detail": "Worker heartbeat stopped. Re-queuing the saved Audio Studio task.",
            })
            _publish(job["job_id"])
            recovered += 1
        return recovered

    def _recovery_loop(self) -> None:
        while True:
            time.sleep(60)
            try:
                count = self.recover_stale_jobs()
                if count:
                    LOG.warning("Re-published %s Audio Studio task(s)", count)
            except Exception:
                LOG.exception("Audio Studio recovery scan failed")

    def run(self) -> None:
        if not project_database.enabled():
            raise RuntimeError("Audio Studio queue worker requires Firestore.")
        recovered = self.recover_stale_jobs()
        if recovered:
            LOG.warning("Recovered %s Audio Studio job(s) at startup", recovered)
        threading.Thread(target=self._recovery_loop, daemon=True).start()
        flow = pubsub_v1.types.FlowControl(max_messages=1, max_lease_duration=3600)
        future = self.subscriber.subscribe(self.subscription_path, callback=self.callback, flow_control=flow)
        LOG.info("Audio Studio queue worker subscribed to %s", self.subscription_path)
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
    AudioRenderWorker().run()
