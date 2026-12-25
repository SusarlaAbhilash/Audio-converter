from __future__ import annotations

import json

import pytest

from backend.app.cinema_director import (
    CinemaDirectorError,
    compile_shot_instruction,
    generate_scene_shot_directions,
    normalize_direction,
)


def _model_direction(shot_id: str, **overrides):
    value = {
        "shot_id": shot_id,
        "shot_size": "medium_close",
        "action": "The lead character turns toward the window.",
        "emotion": "uneasy",
        "blocking": "The character stays on the left third of frame.",
        "visual_direction": "A restrained medium close-up with a slow push-in.",
        "environment_detail": "Rain runs down the old window.",
        "camera": {
            "shot_size": "medium_close",
            "angle": "eye_level",
            "movement": "dolly_in",
            "lens_mm": 58,
        },
        "lighting": {
            "mood": "moonlight",
            "key_direction": "window_left",
            "color_temperature": "cool",
            "lighting_notes": "Soft blue moonlight and a dim warm practical.",
        },
        "props": ["old wooden window"],
        "ambience": ["heavy rain outside"],
        "continuity_notes": "Keep the same blue shirt and window position.",
    }
    value.update(overrides)
    return value


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return {
            "candidates": [{
                "content": {
                    "parts": [{"text": json.dumps(self.payload, ensure_ascii=False)}]
                }
            }]
        }


def test_normalize_direction_only_keeps_allowlisted_fields():
    result = normalize_direction({
        **_model_direction("shot-1"),
        "python_code": "import os; os.remove('/anything')",
        "camera": {"shot_size": "untrusted", "angle": "sideways", "movement": "teleport", "lens_mm": 500},
    })
    assert "python_code" not in result
    assert result["camera"]["shot_size"] == "medium"
    assert result["camera"]["angle"] == "eye_level"
    assert result["camera"]["movement"] == "dolly_in"
    assert result["camera"]["lens_mm"] == 135.0


def test_compile_shot_instruction_preserves_dialogue_and_adds_camera_contract():
    scene = {"heading": "INT. OLD HOUSE - NIGHT", "scene_text": "Rain falls outside."}
    shot = {
        "shot_id": "scene-1-shot-1",
        "dialogue_text": "అమ్మా, నువ్వు ఎక్కడ ఉన్నావు?",
        "visual_direction": "Ravi looks at the photograph.",
        "prompt": "Original screenplay shot.",
    }
    compiled = compile_shot_instruction(scene, shot, _model_direction("scene-1-shot-1"))
    assert compiled["dialogue_text"] == shot["dialogue_text"]
    assert compiled["director"]["camera"]["lens_mm"] == 58.0
    assert "58mm lens" in compiled["prompt"]
    assert "Rain runs down the old window." in compiled["visual_direction"]
    assert compiled["scene_context"] == "Rain falls outside."


def test_generate_scene_shot_directions_batches_shots_and_matches_ids(monkeypatch):
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        requested = json.loads(kwargs["json"]["contents"][0]["parts"][0]["text"].split("Input:\n", 1)[1])
        output = {
            "shots": [
                _model_direction(item["shot_id"], action="Performs the action for " + item["shot_id"])
                for item in requested["shots"]
            ]
        }
        return FakeResponse(output)

    monkeypatch.setattr("backend.app.cinema_director.httpx.post", fake_post)
    shots = [
        {"shot_id": f"shot-{i}", "shot_index": i, "visual_direction": f"Beat {i}"}
        for i in range(1, 10)
    ]
    result = generate_scene_shot_directions(
        "test-gemini-api-key",
        scene={"heading": "EXT. VILLAGE - NIGHT", "scene_text": "The village is quiet."},
        shots=shots,
    )
    assert len(calls) == 2
    assert set(result) == {f"shot-{i}" for i in range(1, 10)}
    assert all(result[f"shot-{i}"]["schema_version"] == 1 for i in range(1, 10))
    assert calls[0][1]["headers"]["x-goog-api-key"] == "test-gemini-api-key"
    assert calls[0][1]["json"]["generationConfig"]["responseMimeType"] == "application/json"


def test_generate_scene_shot_directions_rejects_missing_shot_ids(monkeypatch):
    def fake_post(_url, **_kwargs):
        return FakeResponse({"shots": [_model_direction("unexpected-shot")]})

    monkeypatch.setattr("backend.app.cinema_director.httpx.post", fake_post)
    with pytest.raises(CinemaDirectorError, match="incomplete or malformed"):
        generate_scene_shot_directions(
            "test-gemini-api-key",
            scene={"heading": "INT. ROOM - NIGHT"},
            shots=[{"shot_id": "expected-shot", "shot_index": 1}],
        )



def test_verify_director_connection_uses_production_structured_planner(monkeypatch):
    import backend.app.cinema_director as cinema_director

    captured = {}

    def fake_generate(api_key, *, scene, shots, character_profiles=None):
        captured.update({
            "api_key": api_key,
            "scene": scene,
            "shots": shots,
            "character_profiles": character_profiles,
        })
        return {"connection-check": _model_direction("connection-check")}

    monkeypatch.setattr(cinema_director, "generate_scene_shot_directions", fake_generate)
    result = cinema_director.verify_director_connection("test-gemini-key")

    assert result == {
        "connected": True,
        "provider": "Google Gemini",
        "model": cinema_director.director_model(),
    }
    assert captured["api_key"] == "test-gemini-key"
    assert len(captured["shots"]) == 1
    assert captured["shots"][0]["shot_id"] == "connection-check"
    assert captured["character_profiles"] == []


def test_generate_scene_shot_directions_retries_transient_503(monkeypatch):
    from types import SimpleNamespace
    attempts = {"count": 0}

    def fake_post(_url, **_kwargs):
        attempts["count"] += 1
        if attempts["count"] < 3:
            return SimpleNamespace(status_code=503, json=lambda: {})
        return FakeResponse({"shots": [_model_direction("shot-1")]})

    monkeypatch.setattr("backend.app.cinema_director.httpx.post", fake_post)
    monkeypatch.setattr("backend.app.cinema_director.time.sleep", lambda _s: None)
    result = generate_scene_shot_directions(
        "test-gemini-api-key",
        scene={"heading": "EXT. LIGHTHOUSE - NIGHT"},
        shots=[{"shot_id": "shot-1", "shot_index": 1}],
    )
    assert attempts["count"] == 3
    assert result["shot-1"]["schema_version"] == 1
