from backend.app.voices import get_voice, list_voices


def test_telugu_voice_filter_keeps_trained_voices():
    voices = list_voices("te")
    assert voices
    assert all("te" in voice["trained_languages"] for voice in voices)
    assert get_voice("Vaidehi")["gender"] == "female"
    assert get_voice("Siddhant")["gender"] == "male"


def test_unknown_voice_returns_none():
    assert get_voice("not-a-real-voice") is None


def test_training_language_coverage_and_cross_lingual_listing():
    from backend.app.voices import list_voices
    native = list_voices("te", gender="female")
    all_female = list_voices("te", gender="female", allow_cross_language=True)
    assert any(v["id"] == "Vaidehi" for v in native)
    assert not any(v["id"] == "Nivedita" for v in native)
    assert any(v["id"] == "Nivedita" for v in all_female)
    assert any(v["id"] == "Nivedita" and v["language_match"] == "cross_lingual" for v in all_female)


def test_voice_coverage_matches_published_training_languages():
    from backend.app.voices import get_voice
    assert "te" in get_voice("Siddhant")["trained_languages"]
    assert "ta" in get_voice("Anirban")["trained_languages"]
    assert "pa" not in get_voice("Jahnavi")["trained_languages"]
    assert "te" not in get_voice("Nivedita")["trained_languages"]
