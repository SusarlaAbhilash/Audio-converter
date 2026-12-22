from backend.app.lexicon import apply_lexicon, entries, upsert


def test_seed_contains_english_and_telugu_entries():
    assert any(row["term"] == "Karthik" and row["language"] == "en" for row in entries("en"))
    assert any(row["term"] == "Karthik" and row["language"] == "te" for row in entries("te"))


def test_user_pronunciation_override_is_applied():
    upsert("TestHeroXYZ", "en", "TEST hee-roh")
    assert apply_lexicon("TestHeroXYZ arrives.", "en").startswith("TEST hee-roh")
