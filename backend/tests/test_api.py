from fastapi.testclient import TestClient
from backend.app.main import app

client = TestClient(app)


def test_health_endpoint_is_responsive_even_without_local_model_server():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert "tts_available" in response.json()


def test_parse_endpoint_returns_character_map():
    response = client.post("/api/parse", json={"script": "KARTHIK\nHello.\n\nNILA\nHi."})
    assert response.status_code == 200
    assert set(response.json()["speakers"]) == {"KARTHIK", "NILA"}


def test_telugu_voice_filter_exposes_supported_local_female_voices():
    response = client.get("/api/voices?language=te&gender=female")
    assert response.status_code == 200
    voices = response.json()["voice_slots"]
    assert {voice["id"] for voice in voices} == {"Charvi", "Ahana", "Vaidehi", "Malini", "Jahnavi"}
    assert all(voice["gender"] == "female" and "te" in voice["trained_languages"] for voice in voices)


def test_render_rejects_missing_voice_assignment_before_tts_call():
    response = client.post("/api/render", json={"script": "KARTHIK\nHello.", "language": "te", "assignments": {}})
    assert response.status_code == 422
    assert "Assign a te voice" in response.json()["detail"]


def test_render_accepts_a_durable_background_audio_job(monkeypatch):
    import backend.app.main as main_module
    captured = {}

    def submit(**kwargs):
        captured.update(kwargs)
        return {
            "job_id": "durable-audio-job",
            "status": "queued",
            "project_id": kwargs["project_id"],
            "segments_total": 1,
            "cross_lingual_voices": [],
        }

    monkeypatch.setattr(main_module, "submit_audio_render", submit)
    response = client.post("/api/render", json={
        "script": "KARTHIK\nHello there.",
        "language": "en",
        "assignments": {"KARTHIK": {"gender": "male", "voices": {"en": "Siddhant"}}},
        "pause_ms": 0,
    })
    assert response.status_code == 202, response.text
    assert response.json()["job_id"] == "durable-audio-job"
    assert response.json()["status_url"] == "/api/audio-jobs/durable-audio-job"
    assert captured["script"] == "KARTHIK\nHello there."


def test_render_without_action_narration_does_not_require_narrator_voice(monkeypatch):
    import backend.app.main as main_module

    monkeypatch.setattr(main_module, "submit_audio_render", lambda **kwargs: {
        "job_id": "no-narrator-voice-job",
        "status": "queued",
        "project_id": kwargs["project_id"],
        "segments_total": 1,
        "cross_lingual_voices": [],
    })
    response = client.post("/api/render", json={
        "script": "A light flashes in the room.\n\nKARTHIK\nHello.",
        "language": "en",
        "include_narration": False,
        "assignments": {"KARTHIK": {"gender": "male", "voices": {"en": "Siddhant"}}}
    })
    assert response.status_code == 202, response.text
    assert response.json()["segments"] == 1


def test_render_rejects_male_voice_for_female_character():
    response = client.post("/api/render", json={
        "script": "NILA\nHello.",
        "language": "te",
        "assignments": {"NILA": {"gender": "female", "voices": {"te": "Siddhant"}}}
    })
    assert response.status_code == 422
    assert "is male, but NILA is configured as female" in response.json()["detail"]


def test_render_requires_explicit_gender_for_each_character():
    response = client.post("/api/render", json={
        "script": "KARTHIK\nHello.",
        "assignments": {"KARTHIK": {"voices": {"en": "Siddhant"}}}
    })
    assert response.status_code == 422
    assert "Choose male or female" in response.json()["detail"]


def test_render_does_not_reuse_narrator_voice_for_unassigned_character():
    response = client.post("/api/render", json={
        "script": "A warning light flashes.\n\nKARTHIK\nThe signal is back.",
        "language": "en",
        "assignments": {"NARRATOR": {"gender": "male", "voices": {"en": "Anirban"}}}
    })
    assert response.status_code == 422
    assert "Assign a en voice to KARTHIK" in response.json()["detail"]


def test_telugu_voice_is_supported_and_not_mislabelled_cross_lingual(monkeypatch):
    import backend.app.main as main_module

    monkeypatch.setattr(main_module, "submit_audio_render", lambda **kwargs: {
        "job_id": "telugu-audio-job",
        "status": "queued",
        "project_id": kwargs["project_id"],
        "segments_total": 1,
        "cross_lingual_voices": [],
    })
    response = client.post("/api/render", json={
        "script": "NILA\nనమస్కారం.",
        "language": "te",
        "assignments": {"NILA": {"gender": "female", "voices": {"te": "Vaidehi"}}},
        "pause_ms": 0
    })
    assert response.status_code == 202, response.text
    assert response.json()["cross_lingual_voices"] == []


def test_voice_preview_generates_audio_for_local_voice(monkeypatch):
    import io
    import wave
    import numpy as np
    import backend.app.main as main_module

    class FakeEngine:
        def __init__(self):
            self.calls = []
        def synthesize(self, text, language, voice):
            self.calls.append((text, language, voice))
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(24000)
                wav.writeframes(np.zeros(2400, dtype=np.int16).tobytes())
            return buffer.getvalue()

    fake = FakeEngine()
    monkeypatch.setattr(main_module, "engine", fake)
    response = client.post("/api/voices/preview", json={"voice_id": "Vaidehi", "language": "te", "text": "నమస్కారం, నేను నీలను."})
    assert response.status_code == 200, response.text
    assert response.json()["cross_lingual"] is False
    assert fake.calls[0] == ("నమస్కారం, నేను నీలను.", "te", "Vaidehi")
    audio = client.get(response.json()["file"])
    assert audio.status_code == 200
    assert audio.content[:4] == b"RIFF"


def test_voice_preview_rejects_unknown_voice():
    response = client.post("/api/voices/preview", json={"voice_id": "UnknownVoice", "language": "en"})
    assert response.status_code == 422


def test_voice_list_contains_only_ten_documented_local_voices():
    response = client.get("/api/voices?language=te&gender=female&allow_cross_language=true")
    assert response.status_code == 200
    voices = response.json()["voice_slots"]
    assert len(voices) == 5
    assert all(voice["language_match"] == "trained" for voice in voices)


def test_import_txt_preserves_telugu_unicode():
    response = client.post(
        "/api/import-script",
        files={"file": ("sample.txt", "KARTHIK\nనమస్కారం.".encode("utf-8"), "text/plain")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["text"] == "KARTHIK\nనమస్కారం."


def test_import_docx_preserves_telugu_paragraphs():
    import io
    from docx import Document

    document = Document()
    document.add_paragraph("KARTHIK")
    document.add_paragraph("నమస్కారం.")
    buffer = io.BytesIO()
    document.save(buffer)
    response = client.post(
        "/api/import-script",
        files={"file": ("story.docx", buffer.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["text"] == "KARTHIK\nనమస్కారం."


def test_import_rejects_unsupported_file_type():
    response = client.post(
        "/api/import-script",
        files={"file": ("story.pdf", b"%PDF-1.0", "application/pdf")},
    )
    assert response.status_code == 415


def test_sarvam_translation_key_settings_never_return_secret(monkeypatch):
    import backend.app.workspace as workspace

    saved = {}
    monkeypatch.setattr(workspace.project_database, "enabled", lambda: True)
    monkeypatch.setattr(
        workspace.project_database,
        "get_subtitle_translation_api_key",
        lambda uid: saved.get(uid),
    )
    monkeypatch.setattr(
        workspace.project_database,
        "set_subtitle_translation_api_key",
        lambda uid, value: saved.__setitem__(uid, value),
    )
    monkeypatch.setattr(
        workspace.project_database,
        "delete_subtitle_translation_api_key",
        lambda uid: saved.pop(uid, None),
    )

    secret = "manual-sarvam-test-key"
    saved_response = client.put(
        "/api/settings/subtitle-translation", json={"api_key": secret}
    )
    assert saved_response.status_code == 200, saved_response.text
    assert saved["studiovoice-test-user"] == secret
    assert secret not in saved_response.text

    status_response = client.get("/api/settings/subtitle-translation")
    assert status_response.status_code == 200, status_response.text
    assert status_response.json() == {"configured": True}
    assert secret not in status_response.text

    removed_response = client.delete("/api/settings/subtitle-translation")
    assert removed_response.status_code == 200, removed_response.text
    assert removed_response.json() == {"configured": False}



def test_cinema_director_settings_support_private_save_test_and_remove(monkeypatch):
    import backend.app.workspace as workspace
    import backend.app.cinema_director as cinema_director

    saved = {}
    monkeypatch.setattr(workspace.project_database, "enabled", lambda: True)
    monkeypatch.setattr(
        workspace.project_database,
        "get_cinema_director_api_key",
        lambda uid: saved.get(uid),
    )
    monkeypatch.setattr(
        workspace.project_database,
        "set_cinema_director_api_key",
        lambda uid, value: saved.__setitem__(uid, value),
    )
    monkeypatch.setattr(
        workspace.project_database,
        "delete_cinema_director_api_key",
        lambda uid: saved.pop(uid, None),
    )

    calls = []
    monkeypatch.setattr(
        cinema_director,
        "verify_director_connection",
        lambda key: calls.append(key) or {
            "connected": True,
            "provider": "Google Gemini",
            "model": "gemini-3.8-flash",
        },
    )

    secret = "manual-gemini-test-key"
    uid = "studiovoice-test-user"
    saved_response = client.put("/api/settings/cinema-director", json={"api_key": secret})
    assert saved_response.status_code == 200, saved_response.text
    assert saved[uid] == secret
    assert secret not in saved_response.text

    status_response = client.get("/api/settings/cinema-director")
    assert status_response.status_code == 200, status_response.text
    assert status_response.json() == {
        "configured": True,
        "provider": "Google Gemini",
        "model": "gemini-3.8-flash",
    }
    assert secret not in status_response.text

    test_response = client.post("/api/settings/cinema-director/test")
    assert test_response.status_code == 200, test_response.text
    assert test_response.json()["connected"] is True
    assert test_response.json()["model"] == "gemini-3.8-flash"
    assert secret not in test_response.text
    assert calls == [secret]

    removed_response = client.delete("/api/settings/cinema-director")
    assert removed_response.status_code == 200, removed_response.text
    assert removed_response.json() == {"configured": False}
    assert uid not in saved


def test_cinema_director_connection_test_requires_saved_key(monkeypatch):
    import backend.app.workspace as workspace

    monkeypatch.setattr(workspace.project_database, "enabled", lambda: True)
    monkeypatch.setattr(workspace.project_database, "get_cinema_director_api_key", lambda _uid: None)

    response = client.post("/api/settings/cinema-director/test")
    assert response.status_code == 409
    assert "Save a Gemini API key" in response.json()["detail"]


def test_cinema_director_connection_test_maps_invalid_key_without_leaking_secret(monkeypatch):
    import backend.app.workspace as workspace
    import backend.app.cinema_director as cinema_director

    secret = "manual-gemini-invalid-key"
    monkeypatch.setattr(workspace.project_database, "enabled", lambda: True)
    monkeypatch.setattr(workspace.project_database, "get_cinema_director_api_key", lambda _uid: secret)

    def reject_key(_key):
        from backend.app.cinema_director import CinemaDirectorError
        raise CinemaDirectorError("Gemini rejected the saved API key or its permissions.")

    monkeypatch.setattr(cinema_director, "verify_director_connection", reject_key)
    response = client.post("/api/settings/cinema-director/test")
    assert response.status_code == 401
    assert secret not in response.text
