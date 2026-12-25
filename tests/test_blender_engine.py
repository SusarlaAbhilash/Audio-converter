from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from workers.conventional.blender_engine import (
    BlenderRenderError,
    build_scene_payload,
    render_conventional_3d_shot,
)


def sample_kwargs(tmp_path: Path):
    return {
        "scene": {"scene_id": "scene-0001", "scene_index": 1, "heading": "INT. RADIO ROOM - NIGHT"},
        "shot": {
            "shot_id": "scene-0001-shot-0002",
            "shot_type": "dialogue_closeup",
            "speaker": "Ravi",
            "dialogue_text": "We need to leave now.",
            "visual_direction": "Ravi turns toward the door.",
            "prompt": "Cinematic close-up, warm practical light.",
        },
        "visual_style": "3d",
        "orientation": "landscape",
        "duration_seconds": 5,
        "destination": tmp_path / "shot.mp4",
    }


def test_build_scene_payload_preserves_scene_and_character_metadata(tmp_path):
    kwargs = sample_kwargs(tmp_path)
    payload = build_scene_payload(
        scene=kwargs["scene"],
        shot=kwargs["shot"],
        visual_style=kwargs["visual_style"],
        orientation=kwargs["orientation"],
        duration_seconds=kwargs["duration_seconds"],
        aspect_ratio="2.39",
        characters=[{
            "name": "Ravi",
            "description": "Adult man, dark hair, navy jacket.",
            "model_path": str(tmp_path / "ravi.glb"),
        }],
    )
    assert payload["fps"] == 24
    assert payload["duration_seconds"] == 5
    assert payload["shot"]["speaker"] == "Ravi"
    assert payload["characters"][0]["model_path"].endswith("ravi.glb")
    assert payload["aspect_ratio"] == "2.39"
    native_payload = build_scene_payload(
        scene=kwargs["scene"],
        shot=kwargs["shot"],
        visual_style=kwargs["visual_style"],
        orientation=kwargs["orientation"],
        duration_seconds=kwargs["duration_seconds"],
        render_width=1920,
        render_height=804,
    )
    assert native_payload["render_width"] == 1920
    assert native_payload["render_height"] == 804


@pytest.mark.parametrize(
    "field,value",
    [("visual_style", "2d"), ("orientation", "square"), ("duration_seconds", 7)],
)
def test_build_scene_payload_rejects_unsupported_configuration(tmp_path, field, value):
    kwargs = sample_kwargs(tmp_path)
    kwargs[field] = value
    with pytest.raises(ValueError):
        build_scene_payload(
            scene=kwargs["scene"],
            shot=kwargs["shot"],
            visual_style=kwargs["visual_style"],
            orientation=kwargs["orientation"],
            duration_seconds=kwargs["duration_seconds"],
        )


def test_render_requires_blender_binary(monkeypatch, tmp_path):
    kwargs = sample_kwargs(tmp_path)
    monkeypatch.delenv("STUDIOVOICE_BLENDER_BIN", raising=False)
    monkeypatch.setattr("workers.conventional.blender_engine.shutil.which", lambda _: None)
    with pytest.raises(BlenderRenderError, match="requires Blender"):
        render_conventional_3d_shot(**kwargs)


def test_render_runs_blender_and_encodes_expected_frame_count(monkeypatch, tmp_path):
    kwargs = sample_kwargs(tmp_path)
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if "--python" in command:
            config_path = Path(kwargs["env"]["STUDIOVOICE_BLENDER_CONFIG"])
            config = json.loads(config_path.read_text(encoding="utf-8"))
            frame_dir = Path(config["output_dir"])
            for number in range(1, config["duration_seconds"] * 24 + 1):
                (frame_dir / f"frame_{number:05d}.png").write_bytes(b"png")
        else:
            Path(command[-1]).write_bytes(b"x" * 8192)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setenv("STUDIOVOICE_BLENDER_BIN", "/usr/bin/blender")
    monkeypatch.setattr("workers.conventional.blender_engine.subprocess.run", fake_run)
    result = render_conventional_3d_shot(**kwargs)

    assert result.is_file()
    assert result.stat().st_size == 8192
    assert len(calls) == 2
    assert "--background" in calls[0]
    assert calls[1][0] == "ffmpeg"


@pytest.mark.parametrize(
    "width,height",
    [(1919, 1080), (8194, 2160), (4096, 4096)],
)
def test_build_scene_payload_rejects_unsafe_native_render_dimensions(tmp_path, width, height):
    kwargs = sample_kwargs(tmp_path)
    with pytest.raises(ValueError):
        build_scene_payload(
            scene=kwargs["scene"],
            shot=kwargs["shot"],
            visual_style=kwargs["visual_style"],
            orientation=kwargs["orientation"],
            duration_seconds=kwargs["duration_seconds"],
            render_width=width,
            render_height=height,
        )
