import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from workers.conventional import three_d_renderer


def test_blender_3d_renderer_passes_cast_scene_and_shot_configuration(tmp_path, monkeypatch):
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        config_path = Path(command[command.index("--config") + 1])
        captured["config"] = json.loads(config_path.read_text(encoding="utf-8"))
        Path(captured["config"]["destination"]).write_bytes(b"valid-test-mp4" * 100)
        return SimpleNamespace(returncode=0, stdout="render complete", stderr="")

    monkeypatch.setattr(three_d_renderer.shutil, "which", lambda name: "/usr/bin/blender")
    monkeypatch.setattr(three_d_renderer.subprocess, "run", fake_run)
    output = tmp_path / "shot.mp4"
    profiles = {
        "KARTHIK": {
            "name": "Karthik",
            "character_id": "character-1",
            "description": "short black hair, blue jacket, glasses",
        }
    }

    result = three_d_renderer.render_blender_3d_shot(
        scene={"heading": "INT. CONTROL ROOM - NIGHT", "speakers": ["KARTHIK", "NILA"]},
        shot={"shot_type": "dialogue_closeup", "speaker": "KARTHIK", "dialogue_text": "We have a signal."},
        orientation="landscape",
        duration_seconds=8,
        destination=output,
        character_profiles=profiles,
        actor_names=["KARTHIK", "NILA"],
        background_image="/tmp/verified-scene.png",
    )

    assert result == output
    assert output.is_file()
    assert captured["config"]["character_profiles"] == profiles
    assert captured["config"]["actor_names"] == ["KARTHIK"]
    assert captured["config"]["background_image"] == "/tmp/verified-scene.png"
    assert captured["config"]["duration_seconds"] == 8
    assert "--background" in captured["command"]
    assert "--python-exit-code" in captured["command"]
    assert captured["kwargs"]["timeout"] >= 120


def test_blender_3d_renderer_rejects_invalid_shot_contract(tmp_path):
    with pytest.raises(ValueError, match="orientation"):
        three_d_renderer.render_blender_3d_shot(
            scene={}, shot={}, orientation="square", duration_seconds=8,
            destination=tmp_path / "bad.mp4",
        )
    with pytest.raises(ValueError, match="duration"):
        three_d_renderer.render_blender_3d_shot(
            scene={}, shot={}, orientation="landscape", duration_seconds=6,
            destination=tmp_path / "bad.mp4",
        )


def test_blender_3d_renderer_surfaces_missing_blender_binary(tmp_path, monkeypatch):
    monkeypatch.setattr(three_d_renderer.shutil, "which", lambda name: None)
    monkeypatch.setenv("STUDIOVOICE_BLENDER_BINARY", "missing-blender-binary")
    with pytest.raises(RuntimeError, match="requires Blender"):
        three_d_renderer.render_blender_3d_shot(
            scene={}, shot={}, orientation="landscape", duration_seconds=5,
            destination=tmp_path / "missing.mp4",
        )


def test_conventional_renderer_dispatches_3d_style_to_blender(tmp_path, monkeypatch):
    from workers.conventional import renderer

    captured = {}

    def fake_blender(**kwargs):
        captured.update(kwargs)
        return Path(kwargs["destination"])

    monkeypatch.setattr(three_d_renderer, "render_blender_3d_shot", fake_blender)
    destination = tmp_path / "dispatch.mp4"
    result = renderer.render_conventional_shot(
        scene={"heading": "EXT. BEACH - SUNSET", "speakers": ["NILA"]},
        shot={"shot_type": "dialogue_closeup", "speaker": "NILA", "dialogue_text": "Look at the horizon."},
        visual_style="3d",
        orientation="landscape",
        duration_seconds=5,
        destination=destination,
        character_profiles={"NILA": {"character_id": "nila-1"}},
        actor_names=["NILA"],
        background_image="/tmp/scene.png",
    )

    assert result == destination
    assert captured["character_profiles"]["NILA"]["character_id"] == "nila-1"
    assert captured["actor_names"] == ["NILA"]
    assert captured["background_image"] == "/tmp/scene.png"
