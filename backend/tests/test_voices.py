from backend.app.voices import get_voice, list_voices


def test_telugu_voice_filter_returns_all_supported_female_voices():
    voices = list_voices("te", gender="female")
    assert {voice["id"] for voice in voices} == {"Charvi", "Ahana", "Vaidehi", "Malini", "Jahnavi"}
    assert all("te" in voice["trained_languages"] for voice in voices)


def test_voice_inventory_matches_mithi_edge_documented_voices():
    voices = list_voices()
    assert len(voices) == 10
    assert sum(v["gender"] == "male" for v in voices) == 5
    assert sum(v["gender"] == "female" for v in voices) == 5
    assert {v["id"] for v in voices} == {
        "Satvik", "Anirban", "Nakul", "Vasant", "Siddhant",
        "Charvi", "Ahana", "Vaidehi", "Malini", "Jahnavi",
    }
    assert all({"en", "te"}.issubset(v["trained_languages"]) for v in voices)


def test_voice_lookup_is_case_insensitive_and_rejects_unknown_voice():
    assert get_voice("vaidehi")["gender"] == "female"
    assert get_voice("SIDDHANT")["gender"] == "male"
    assert get_voice("Sreekar") is None
    assert get_voice("not-a-real-voice") is None


def test_english_and_telugu_are_both_native_for_every_local_voice():
    for voice in list_voices():
        assert "en" in voice["trained_languages"]
        assert "te" in voice["trained_languages"]
        assert voice["language_match"] is None
