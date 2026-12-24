from backend.app import subtitles


def test_subtitle_catalog_includes_english_and_all_22_scheduled_languages():
    assert len(subtitles.SUBTITLE_LANGUAGES) == 23
    assert {"en-IN", "te-IN", "as-IN", "brx-IN", "sat-IN", "ur-IN"} <= set(subtitles.LANGUAGE_BY_CODE)


def test_normalize_subtitle_languages_deduplicates_and_preserves_order():
    assert subtitles.normalize_subtitle_languages(["te-IN", "en-IN", "te-IN"]) == ["te-IN", "en-IN"]


def test_normalize_subtitle_languages_rejects_unknown_or_empty_values():
    for value in ([], ["xx-IN"]):
        try:
            subtitles.normalize_subtitle_languages(value)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid subtitle language selection was accepted")


def test_build_srt_keeps_source_language_and_uses_timeline_offsets():
    shots = [{"duration_seconds": 8, "timeline_start_seconds": 10,
              "dialogue_text": "నమస్కారం", "dialogue_audio_cue": {"duration_seconds": 2}}]
    result = subtitles.build_srt_content(shots, "te-IN")
    assert "00:00:10,250 --> 00:00:12,250" in result
    assert "నమస్కారం" in result


def test_build_srt_translates_english_cues_to_telugu():
    calls = []
    def fake_translate(text, source, target):
        calls.append((text, source, target))
        return "సంకేతం తిరిగి వచ్చింది."
    result = subtitles.build_srt_content(
        [{"duration_seconds": 8, "dialogue_text": "The signal is back."}], "te-IN", fake_translate)
    assert "సంకేతం తిరిగి వచ్చింది." in result
    assert calls == [("The signal is back.", "en-IN", "te-IN")]


def test_build_srt_does_not_translate_matching_source_language():
    calls = []
    result = subtitles.build_srt_content(
        [{"duration_seconds": 8, "dialogue_text": "This is an English line."}],
        "en-IN", translator=lambda *args: calls.append(args))
    assert "This is an English line." in result
    assert calls == []


def test_translation_api_uses_all_language_model_and_api_key(monkeypatch):
    class FakeResponse:
        def raise_for_status(self): return None
        def json(self): return {"translated_text": "నమస్తే"}
    captured = {}
    def fake_post(url, **kwargs):
        captured.update({"url": url, **kwargs})
        return FakeResponse()
    monkeypatch.setenv("STUDIOVOICE_SUBTITLE_TRANSLATION_API_KEY", "test-key")
    monkeypatch.setattr(subtitles.httpx, "post", fake_post)
    assert subtitles.translate_subtitle_text("Hello", "en-IN", "te-IN") == "నమస్తే"
    assert captured["url"] == "https://api.sarvam.ai/translate"
    assert captured["headers"]["api-subscription-key"] == "test-key"
    assert captured["json"]["model"] == "sarvam-translate:v1"
    assert captured["json"]["target_language_code"] == "te-IN"


def test_translate_splits_text_to_provider_character_limit(monkeypatch):
    received = []
    monkeypatch.setenv("STUDIOVOICE_SUBTITLE_TRANSLATION_API_KEY", "test-key")
    def fake_piece(text, source, target, key):
        received.append(text)
        return text
    monkeypatch.setattr(subtitles, "_translate_piece", fake_piece)
    result = subtitles.translate_subtitle_text("word " * 900, "en-IN", "hi-IN")
    assert len(received) > 1
    assert all(len(part) <= subtitles._MAX_INPUT_CHARACTERS for part in received)
    assert result


def test_translation_api_accepts_manually_supplied_key_without_environment(monkeypatch):
    class FakeResponse:
        def raise_for_status(self): return None
        def json(self): return {"translated_text": "నమస్తే"}

    captured = {}
    def fake_post(url, **kwargs):
        captured.update({"url": url, **kwargs})
        return FakeResponse()

    monkeypatch.delenv("STUDIOVOICE_SUBTITLE_TRANSLATION_API_KEY", raising=False)
    monkeypatch.setattr(subtitles.httpx, "post", fake_post)
    assert subtitles.translate_subtitle_text(
        "Hello", "en-IN", "te-IN", api_key="manual-key"
    ) == "నమస్తే"
    assert captured["headers"]["api-subscription-key"] == "manual-key"
