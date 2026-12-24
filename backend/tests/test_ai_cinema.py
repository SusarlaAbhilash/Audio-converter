import pytest

from backend.app.speech.language import infer_speech_language
from backend.app.storyboard import build_storyboard
from workers.gpu.ai_cinema import (
    MIN_WAN_VRAM_GB,
    build_ai_expansion_prompt,
    build_ai_shot_prompt,
    resolve_voice_assignment,
    select_character_reference,
    stable_shot_seed,
    validate_wan_hardware,
)


def test_wan_preflight_requires_cuda_and_minimum_vram():
    with pytest.raises(RuntimeError, match="CUDA-enabled"):
        validate_wan_hardware(False, 0)
    with pytest.raises(RuntimeError, match="at least 24 GB"):
        validate_wan_hardware(True, 16 * 1_000_000_000)
    assert validate_wan_hardware(True, int(MIN_WAN_VRAM_GB * 1_000_000_000)) == pytest.approx(24.0)


def test_shot_seed_is_stable_and_changes_by_shot():
    first = stable_shot_seed("job-a", "scene-1", "shot-1")
    assert first == stable_shot_seed("job-a", "scene-1", "shot-1")
    assert first != stable_shot_seed("job-a", "scene-1", "shot-2")
    assert 0 <= first <= 0xFFFFFFFF


def test_language_detection_uses_telugu_script_not_names():
    assert infer_speech_language("The signal is coming back.") == "en"
    assert infer_speech_language("సిగ్నల్ తిరిగి వస్తోంది.") == "te"
    assert infer_speech_language("KARTHIK") == "en"


def test_voice_assignment_resolves_case_insensitively_by_script_language():
    assignments = {
        "Karthik": {"gender": "male", "voices": {"en": "Anirban", "te": "Satvik"}}
    }
    assert resolve_voice_assignment(assignments, "KARTHIK", "Hello there.") == ("en", "Anirban")
    assert resolve_voice_assignment(assignments, "Karthik", "నమస్కారం.") == ("te", "Satvik")
    with pytest.raises(ValueError, match="No TE voice"):
        resolve_voice_assignment({"Karthik": {"voices": {"en": "Anirban"}}}, "Karthik", "నమస్కారం.")


def test_character_reference_selection_prefers_speaker_then_named_reference():
    job = {
        "character_refs": {"KARTHIK": "gs://private/karthik.png", "NILA": "gs://private/nila.png"},
        "background_uri": "gs://private/background.png",
    }
    assert select_character_reference(job, {"speaker": "NILA"}) == "gs://private/nila.png"
    assert select_character_reference(job, {"prompt": "KARTHIK enters the room"}) == "gs://private/karthik.png"
    assert select_character_reference(job, {"prompt": "A ship crosses the harbor"}) == "gs://private/background.png"


def test_ai_prompt_contains_scene_shot_character_and_dialogue_context():
    prompt = build_ai_shot_prompt(
        {"visual_style": "realistic", "character_profiles": [{
            "name": "KARTHIK", "description": "Short dark hair and navy jacket."
        }]},
        {"heading": "INT. RADIO ROOM - NIGHT"},
        {"speaker": "KARTHIK", "visual_direction": "He turns toward the receiver.", "dialogue_text": "The signal is back."},
    )
    assert "RADIO ROOM" in prompt
    assert "Short dark hair" in prompt
    assert "The signal is back" in prompt
    assert "No subtitles" in prompt


def test_storyboard_retains_narration_text_for_ai_dialogue_generation():
    result = build_storyboard("INT. ROOM - NIGHT\n\nA light flickers.", shot_duration=5)
    narration = next(shot for scene in result["scenes"] for shot in scene["shots"] if shot.get("narration_text"))
    assert narration["speech_speaker"] == "NARRATOR"
    assert narration["narration_text"] == "A light flickers."


def test_92_scene_30_character_storyboard_is_bounded_and_complete():
    blocks = []
    for scene_index in range(1, 93):
        character_number = ((scene_index - 1) % 30) + 1
        blocks.append(
            f"INT. LOCATION {scene_index} - NIGHT\n\n"
            f"CHARACTER {character_number:02d}\n"
            f"The signal changes in scene {scene_index}."
        )
    script = "\n\n".join(blocks)
    result = build_storyboard(script, shot_duration=5, max_shots=1200)
    assert result["scene_count"] == 92
    assert result["shot_count"] == 184
    speakers = {
        shot["speaker"]
        for scene in result["scenes"]
        for shot in scene["shots"]
        if shot.get("speaker")
    }
    assert len(speakers) == 30



def test_cinemascope_expansion_prompt_preserves_16x9_and_extends_sides():
    prompt = build_ai_expansion_prompt(
        {"visual_style": "realistic"},
        {"heading": "EXT. OPEN FIELD - DAY"},
        {"visual_direction": "A person stands near a tree."},
        "2.39",
    )
    assert "16:9 source frame" in prompt
    assert "left and right" in prompt
    assert "Do not stretch" in prompt
