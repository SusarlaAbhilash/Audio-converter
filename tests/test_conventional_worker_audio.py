from __future__ import annotations

import os
import sys
import types
import wave
from pathlib import Path

os.environ.setdefault("GOOGLE_CLOUD_PROJECT", "test-project")
os.environ.setdefault("GCP_PROJECT_ID", "test-project")

if "google.cloud" not in sys.modules:
    try:
        import google.cloud  # noqa: F401
    except ModuleNotFoundError:
        google_mod = sys.modules.setdefault("google", types.ModuleType("google"))
        cloud_mod = types.ModuleType("google.cloud")
        cloud_mod.pubsub_v1 = types.SimpleNamespace(
            SubscriberClient=lambda: types.SimpleNamespace(
                subscription_path=lambda p, s: f"projects/{p}/subscriptions/{s}"
            ),
            PublisherClient=lambda: types.SimpleNamespace(),
        )
        cloud_mod.storage = types.SimpleNamespace(Client=lambda: types.SimpleNamespace())
        cloud_mod.firestore = types.SimpleNamespace(Client=lambda **kw: types.SimpleNamespace())
        google_mod.cloud = cloud_mod
        sys.modules["google.cloud"] = cloud_mod
        sys.modules["google.cloud.pubsub_v1"] = cloud_mod.pubsub_v1
        sys.modules["google.cloud.storage"] = cloud_mod.storage
        sys.modules["google.cloud.firestore"] = cloud_mod.firestore

from workers.conventional import worker as conventional_worker


def test_write_pcm_wav_wraps_raw_pcm(tmp_path: Path) -> None:
    sample_rate = 24000
    pcm = b"\x01\x00" * sample_rate  # 1.0 second of 16-bit mono PCM
    dest = tmp_path / "out.wav"
    duration = conventional_worker._write_pcm_wav(pcm, dest, sample_rate=sample_rate)
    assert abs(duration - 1.0) < 0.01
    with wave.open(str(dest), "rb") as wav_file:
        assert wav_file.getnchannels() == 1
        assert wav_file.getsampwidth() == 2
        assert wav_file.getframerate() == sample_rate
        assert wav_file.getnframes() == sample_rate


def test_conventional_worker_routes_realistic_to_3d_and_synthesizes_dialogue(
    monkeypatch, tmp_path: Path
) -> None:
    called: dict[str, object] = {}
    monkeypatch.setenv("STUDIOVOICE_TTS_URL", "http://10.160.0.3:8080")
    monkeypatch.setenv("STUDIOVOICE_TTS_TOKEN", "test-token")

    monkeypatch.setattr(
        conventional_worker.pubsub_v1,
        "SubscriberClient",
        lambda: type("FakeSub", (), {"subscription_path": lambda self, p, s: f"projects/{p}/subscriptions/{s}"})(),
    )
    instance = conventional_worker.ConventionalCinemaWorker()

    job_doc = {
        "job_id": "job-1",
        "engine": "conventional",
        "job_type": "movie_production",
        "visual_style": "realistic",
        "orientation": "landscape",
        "shot_duration_seconds": 4,
        "export_profile": {"aspect_ratio": "16:9"},
        "character_profiles": [{"name": "KARTHIK"}],
        "voice_assignments": {"KARTHIK": {"voices": {"en": "Anirban", "te": "Satvik"}}},
    }
    scene_doc = {"scene_id": "scene-1", "title": "INT. CONTROL ROOM - NIGHT"}
    shot_doc = {
        "shot_id": "shot-1",
        "shot_type": "dialogue_closeup",
        "speaker": "KARTHIK",
        "dialogue_text": "The receiver just woke up.",
        "timeline_start_seconds": 0.0,
    }

    monkeypatch.setattr(conventional_worker.project_database, "get_job", lambda jid: dict(job_doc))
    monkeypatch.setattr(conventional_worker.project_database, "list_scenes", lambda jid: [dict(scene_doc)])
    monkeypatch.setattr(conventional_worker.project_database, "list_shots", lambda jid, sid: [dict(shot_doc)])
    monkeypatch.setattr(
        conventional_worker.project_database,
        "claim_shot",
        lambda jid, sid, shid, wid: {"claimed": True},
    )
    monkeypatch.setattr(
        conventional_worker.project_database,
        "update_job",
        lambda jid, patch: None,
    )
    monkeypatch.setattr(
        conventional_worker.project_database,
        "update_shot",
        lambda jid, sid, shid, patch: called.setdefault("shot_patch", {}).update(patch),
    )

    def fake_3d(**kwargs):
        called["3d_kwargs"] = kwargs
        Path(kwargs["destination"]).write_bytes(b"fake-mp4")
        return Path(kwargs["destination"])

    monkeypatch.setattr(conventional_worker, "render_conventional_3d_shot", fake_3d)
    monkeypatch.setattr(
        conventional_worker,
        "render_conventional_shot",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("2D fallback should not run for realistic")),
    )

    class FakeTTS:
        def synthesize(self, text: str, language: str, voice: str) -> bytes:
            called["tts"] = (text, language, voice)
            return b"\x10\x00" * 12000  # 0.5 s at 24 kHz

    monkeypatch.setattr(conventional_worker, "LocalTTSHTTP", FakeTTS)
    monkeypatch.setattr(
        conventional_worker,
        "save_intermediate_audio",
        lambda jid, sid, shid, path: {"uri": "gs://bucket/dialogue.wav", "size_bytes": Path(path).stat().st_size},
    )
    monkeypatch.setattr(
        conventional_worker,
        "save_intermediate_clip",
        lambda jid, sid, shid, path: {"uri": "gs://bucket/clip.mp4", "size_bytes": Path(path).stat().st_size},
    )
    monkeypatch.setattr(
        conventional_worker,
        "complete_shot",
        lambda *args, **kwargs: called.setdefault("completed", True),
    )

    instance.process_shot({"job_id": "job-1", "scene_id": "scene-1", "shot_id": "shot-1"})

    assert called["3d_kwargs"]["visual_style"] == "3d"
    assert called["tts"] == ("The receiver just woke up.", "en", "Anirban")
    assert called["shot_patch"]["speech_language"] == "en"
    assert called["shot_patch"]["speech_voice"] == "Anirban"
    assert called["shot_patch"]["dialogue_audio_cue"]["gs_uri"] == "gs://bucket/dialogue.wav"
    assert abs(called["shot_patch"]["dialogue_audio_cue"]["duration_seconds"] - 0.5) < 0.01
    assert called["completed"] is True


def test_resolve_dialogue_voice_telugu_fallback() -> None:
    language, voice = conventional_worker._resolve_dialogue_voice({}, "NILA", "నమస్తే")
    assert language == "te"
    assert voice in conventional_worker._DEFAULT_DIALOGUE_VOICES
