from fastapi.testclient import TestClient
from backend.app.main import app

client = TestClient(app)


def test_health_endpoint_is_responsive_even_without_model_server():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert "tts_available" in response.json()


def test_parse_endpoint_returns_character_map():
    response = client.post("/api/parse", json={"script": "KARTHIK\nHello.\n\nNILA\nHi."})
    assert response.status_code == 200
    assert set(response.json()["speakers"]) == {"KARTHIK", "NILA"}


def test_telugu_voice_filter_exposes_only_telugu_trained_voices():
    response = client.get("/api/voices?language=te&gender=female")
    assert response.status_code == 200
    voices = response.json()["voice_slots"]
    assert voices
    assert all(v["gender"] == "female" and "te" in v["trained_languages"] for v in voices)


def test_render_rejects_missing_voice_assignment_before_tts_call():
    response = client.post("/api/render", json={"script": "KARTHIK\nHello.", "language": "te", "assignments": {}})
    assert response.status_code == 422
    assert "Assign a te voice" in response.json()["detail"]


def test_render_creates_playable_wav_and_download_endpoint(monkeypatch):
    import io
    import wave
    import numpy as np
    import backend.app.main as main_module

    class FakeEngine:
        def synthesize(self, text, language, voice):
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(24000)
                wav.writeframes(np.zeros(2400, dtype=np.int16).tobytes())
            return buffer.getvalue()

    monkeypatch.setattr(main_module, "engine", FakeEngine())
    response = client.post("/api/render", json={
        "script": "KARTHIK\nHello there.",
        "language": "en",
        "assignments": {"KARTHIK": {"gender": "male", "voices": {"en": "Siddhant"}}},
        "pause_ms": 0,
    })
    assert response.status_code == 200, response.text
    job = response.json()
    audio = client.get(job["file"])
    assert audio.status_code == 200
    assert audio.headers["content-type"].startswith("audio/wav")
    assert audio.content[:4] == b"RIFF"


def test_render_without_action_narration_does_not_require_narrator_voice(monkeypatch):
    import io
    import wave
    import numpy as np
    import backend.app.main as main_module

    class FakeEngine:
        def synthesize(self, text, language, voice):
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(24000)
                wav.writeframes(np.zeros(2400, dtype=np.int16).tobytes())
            return buffer.getvalue()

    monkeypatch.setattr(main_module, "engine", FakeEngine())
    response = client.post("/api/render", json={
        "script": "A light flashes in the room.\n\nKARTHIK\nHello.",
        "language": "en",
        "include_narration": False,
        "assignments": {"KARTHIK": {"gender": "male", "voices": {"en": "Siddhant"}}}
    })
    assert response.status_code == 200, response.text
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
        "language": "en",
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


def test_telugu_cross_lingual_voice_is_allowed_and_reported(monkeypatch):
    import io
    import wave
    import numpy as np
    import backend.app.main as main_module

    class FakeEngine:
        def synthesize(self, text, language, voice):
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(24000)
                wav.writeframes(np.zeros(2400, dtype=np.int16).tobytes())
            return buffer.getvalue()

    monkeypatch.setattr(main_module, "engine", FakeEngine())
    response = client.post("/api/render", json={
        "script": "NILA\nనమస్కారం.",
        "language": "te",
        "assignments": {"NILA": {"gender": "female", "voices": {"te": "Nivedita"}}},
        "pause_ms": 0
    })
    assert response.status_code == 200, response.text
    assert response.json()["cross_lingual_voices"] == [{"speaker": "NILA", "voice": "Nivedita"}]


def test_voice_preview_generates_audio_and_flags_cross_lingual_voice(monkeypatch):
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
    response = client.post("/api/voices/preview", json={"voice_id": "Nivedita", "language": "te", "text": "నమస్కారం, నేను నీలను."})
    assert response.status_code == 200, response.text
    assert response.json()["cross_lingual"] is True
    assert fake.calls[0] == ("నమస్కారం, నేను నీలను.", "te", "Nivedita")
    audio = client.get(response.json()["file"])
    assert audio.status_code == 200
    assert audio.content[:4] == b"RIFF"


def test_voice_preview_rejects_unknown_voice():
    response = client.post("/api/voices/preview", json={"voice_id": "UnknownVoice", "language": "en"})
    assert response.status_code == 422


def test_voice_list_can_include_cross_lingual_voices_with_labels():
    response = client.get("/api/voices?language=te&gender=female&allow_cross_language=true")
    assert response.status_code == 200
    voices = response.json()["voice_slots"]
    nivedita = next(voice for voice in voices if voice["id"] == "Nivedita")
    vaidehi = next(voice for voice in voices if voice["id"] == "Vaidehi")
    assert nivedita["language_match"] == "cross_lingual"
    assert vaidehi["language_match"] == "trained"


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
