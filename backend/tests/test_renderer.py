import io
import wave
import numpy as np
from backend.app.renderer import render_screenplay
from backend.app.parser import parse_screenplay


class FakeEngine:
    def __init__(self):
        self.calls = []
    def synthesize(self, text, language, voice):
        self.calls.append((text, language, voice))
        samples = np.full(2400, 1000, dtype=np.int16)
        out = io.BytesIO()
        with wave.open(out, "wb") as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(24000)
            wav.writeframes(samples.tobytes())
        return out.getvalue()


def test_render_routes_each_character_to_assigned_voice_and_stitches_wav():
    parsed = parse_screenplay("KARTHIK\nHello.\n\nNILA\nNamaste.")
    engine = FakeEngine()
    assignments = {
        "KARTHIK": {"voices": {"en": "Siddhant"}},
        "NILA": {"voices": {"en": "Vaidehi"}},
    }
    result = render_screenplay(parsed, assignments, "en", engine, pause_ms=100)
    assert [call[2] for call in engine.calls] == ["Siddhant", "Vaidehi"]
    with wave.open(io.BytesIO(result), "rb") as wav:
        assert wav.getframerate() == 24000
        assert wav.getnchannels() == 1
        assert wav.getnframes() == 7200


def test_renderer_rejects_unassigned_character():
    parsed = parse_screenplay("KARTHIK\nHello.")
    try:
        render_screenplay(parsed, {}, "te", FakeEngine())
    except ValueError as exc:
        assert "No te voice is assigned" in str(exc)
    else:
        raise AssertionError("Expected a missing voice assignment to fail")


def test_renderer_does_not_add_pause_after_final_speech_segment():
    parsed = parse_screenplay("KARTHIK\nOnly one line.")
    result = render_screenplay(
        parsed,
        {"KARTHIK": {"voices": {"en": "Siddhant"}}},
        "en",
        FakeEngine(),
        pause_ms=700,
    )
    with wave.open(io.BytesIO(result), "rb") as wav:
        assert wav.getnframes() == 2400


def test_long_dialogue_is_chunked_below_maya_request_limit():
    from backend.app.renderer import MAX_TTS_CHARS, split_for_tts

    class RecordingEngine(FakeEngine):
        def synthesize(self, text, language, voice):
            assert len(text) <= MAX_TTS_CHARS
            return super().synthesize(text, language, voice)

    long_text = ("Karthik looks at the signal. " * 400)
    chunks = split_for_tts(long_text)
    assert len(chunks) > 1
    assert all(0 < len(chunk) <= MAX_TTS_CHARS for chunk in chunks)
    assert " ".join(chunks).replace("  ", " ") == long_text.strip().replace("  ", " ")

    parsed = {"segments": [{"kind": "dialogue", "speaker": "KARTHIK", "text": long_text}]}
    engine = RecordingEngine()
    output = render_screenplay(
        parsed,
        {"KARTHIK": {"voices": {"en": "Siddhant"}}},
        "en",
        engine,
        pause_ms=0,
    )
    assert len(engine.calls) == len(chunks)
    assert all(call[1:] == ("en", "Siddhant") for call in engine.calls)
    with wave.open(io.BytesIO(output), "rb") as wav:
        expected_frames = len(chunks) * 2400 + (len(chunks) - 1) * 2400
        assert wav.getnframes() == expected_frames


def test_split_for_tts_handles_unbroken_long_tokens():
    from backend.app.renderer import split_for_tts
    chunks = split_for_tts("x" * 9000)
    assert [len(chunk) for chunk in chunks] == [3800, 3800, 1400]
    assert "".join(chunks) == "x" * 9000


def test_split_for_tts_keeps_telugu_script_content():
    from backend.app.renderer import split_for_tts
    text = "నమస్కారం. " * 800
    chunks = split_for_tts(text)
    assert all(len(chunk) <= 3800 for chunk in chunks)
    assert " ".join(chunks).replace("  ", " ") == text.strip().replace("  ", " ")
