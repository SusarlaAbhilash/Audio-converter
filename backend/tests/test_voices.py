from backend.app.voices import get_voice, list_voices


def test_telugu_voice_filter_keeps_trained_voices():
    voices = list_voices("te")
    assert voices
    assert all("te" in voice["trained_languages"] for voice in voices)
    assert get_voice("Vaidehi")["gender"] == "female"
    assert get_voice("Siddhant")["gender"] == "male"


def test_unknown_voice_returns_none():
    assert get_voice("not-a-real-voice") is None
