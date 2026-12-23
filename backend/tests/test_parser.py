from backend.app.parser import parse_screenplay


def test_standard_character_cues_and_narration():
    result = parse_screenplay("""INT. ROOM - NIGHT

A light flashes.

KARTHIK
(quietly)
The signal is back.

NILA
Don't move.
""")
    assert set(result["speakers"]) == {"KARTHIK", "NILA", "NARRATOR"}
    dialogue = [s for s in result["segments"] if s["kind"] == "dialogue"]
    assert dialogue[0]["speaker"] == "KARTHIK"
    assert dialogue[0]["delivery"] == "quietly"
    assert dialogue[1]["speaker"] == "NILA"


def test_inline_character_cue():
    result = parse_screenplay("KARTHIK: Hello there.\nNILA: I heard you.")
    dialogue = [s for s in result["segments"] if s["kind"] == "dialogue"]
    assert [s["speaker"] for s in dialogue] == ["KARTHIK", "NILA"]


def test_voiceover_suffix_is_metadata_not_identity():
    result = parse_screenplay("DEVENDRA (V.O.)\nYou have no idea.")
    dialogue = [s for s in result["segments"] if s["kind"] == "dialogue"]
    assert result["speakers"] == ["DEVENDRA"]
    assert dialogue[0]["cue"] == "V.O."


def test_telugu_character_names_are_supported():
    result = parse_screenplay("కార్తిక్\nసిగ్నల్ మళ్లీ వస్తోంది.\n\nనీల\nఆ ప్యానెల్‌ను తాకొద్దు.")
    dialogue = [s for s in result["segments"] if s["kind"] == "dialogue"]
    assert [s["speaker"] for s in dialogue] == ["కార్తిక్", "నీల"]


def test_scene_headings_and_transitions():
    result = parse_screenplay("INT. ROOM - NIGHT\n\nKARTHIK\nHello.\n\nCUT TO BLACK.")
    assert any(s["kind"] == "scene_heading" for s in result["segments"])
    assert any(s["kind"] == "transition" for s in result["segments"])


def test_uppercase_action_sentence_is_not_detected_as_character():
    result = parse_screenplay("THE DOOR SLAMS SHUT AS LIGHTS FLASH\n\nKARTHIK\nI heard it.")
    assert "THE DOOR SLAMS SHUT AS LIGHTS FLASH" not in result["speakers"]
    assert "KARTHIK" in result["speakers"]


def test_title_case_english_action_is_not_detected_as_character():
    result = parse_screenplay("The door opens slowly\nKARTHIK\nWho is there?")
    assert "The door opens slowly" not in result["speakers"]
    assert "KARTHIK" in result["speakers"]


def test_blank_line_ends_character_dialogue_before_action_narration():
    result = parse_screenplay(
        "KARTHIK\nThe signal is back.\n\nHe turns to the monitor.\n\nNILA\nWhat happened?"
    )
    dialogue = [s for s in result["segments"] if s["kind"] == "dialogue"]
    narration = [s for s in result["segments"] if s["kind"] == "narration"]
    assert [s["speaker"] for s in dialogue] == ["KARTHIK", "NILA"]
    assert narration[0]["speaker"] == "NARRATOR"
    assert narration[0]["text"] == "He turns to the monitor."
