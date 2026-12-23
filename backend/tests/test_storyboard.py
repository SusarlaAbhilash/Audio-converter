import pytest

from backend.app.storyboard import StoryboardError, build_storyboard


def test_storyboard_breaks_screenplay_into_scenes_and_character_shots():
    script = '''
INT. COASTAL CONTROL ROOM - NIGHT

The radio receiver crackles. A red warning lamp pulses.

KARTHIK
(quietly)
The signal is coming back. Someone is transmitting from the old lighthouse.

NILA
Do not answer it. We have no idea who is listening.

EXT. OLD LIGHTHOUSE - NIGHT

Rain sweeps across the empty shoreline.
'''
    result = build_storyboard(script, shot_duration=8)
    assert result["scene_count"] == 2
    assert result["shot_count"] >= 4
    assert result["estimated_screen_time_seconds"] == result["shot_count"] * 8
    first_scene = result["scenes"][0]
    assert first_scene["heading"].startswith("INT.")
    assert any(shot["speaker"] == "KARTHIK" for shot in first_scene["shots"])
    assert any(shot["speaker"] == "NILA" for shot in first_scene["shots"])
    assert all(shot["status"] == "queued" for scene in result["scenes"] for shot in scene["shots"])


def test_storyboard_rejects_unbounded_shot_explosion():
    script = "INT. ROOM - NIGHT\n\n" + "KARTHIK\n" + ("word " * 300)
    with pytest.raises(StoryboardError, match="more than 1 shots"):
        build_storyboard(script, shot_duration=5, max_shots=1)


def test_storyboard_supports_telugu_script_text():
    script = "EXT. COAST - NIGHT\n\nకార్తిక్\nసిగ్నల్ తిరిగి వస్తోంది.\n"
    result = build_storyboard(script)
    assert result["scene_count"] == 1
    assert any("సిగ్నల్" in shot["dialogue_text"] for shot in result["scenes"][0]["shots"])


def test_storyboard_bounds_very_long_words_for_firestore_documents():
    long_word = "క" * 9000
    script = "INT. ROOM - NIGHT\n\nKARTHIK\n" + long_word
    result = build_storyboard(script, shot_duration=5)
    dialogue_shots = [shot for shot in result["scenes"][0]["shots"] if shot["dialogue_text"]]
    assert len(dialogue_shots) > 1
    assert all(len(shot["dialogue_text"]) <= 2400 for shot in dialogue_shots)
    assert "".join(shot["dialogue_text"].replace(" ", "") for shot in dialogue_shots) == long_word



def test_storyboard_preserves_dialogue_delivery_parentheticals_for_3d_acting():
    script = "INT. CONTROL ROOM - NIGHT\n\nKARTHIK\n(angrily, pointing toward the door)\nWe need to leave now.\n"
    result = build_storyboard(script)
    dialogue = next(
        shot for shot in result["scenes"][0]["shots"]
        if shot["speaker"] == "KARTHIK"
    )
    assert dialogue["delivery"] == "angrily, pointing toward the door"
    assert dialogue["dialogue_text"] == "We need to leave now."
