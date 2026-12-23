from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_real_blender_cpu_scene_smoke(tmp_path):
    blender = shutil.which("blender")
    if not blender:
        pytest.skip("Blender is not installed in this test environment.")

    output = tmp_path / "frames"
    output.mkdir()
    config = tmp_path / "scene.json"
    config.write_text(json.dumps({
        "scene": {
            "scene_id": "smoke-scene",
            "scene_index": 1,
            "heading": "EXT. CITY STREET - NIGHT",
        },
        "shot": {
            "shot_id": "smoke-shot",
            "shot_type": "action_coverage",
            "speaker": "Ravi",
            "dialogue_text": "The bus is here.",
            "visual_direction": "Ravi walks toward the bus. A bus drives left to right through rain.",
            "delivery": "surprised",
            "prompt": "A cinematic city street in the rain.",
        },
        "duration_seconds": 5,
        "orientation": "landscape",
        "characters": [{
            "name": "Ravi",
            "description": "A young man with short dark hair and a blue jacket.",
            "model_path": "",
        }],
        "output_dir": str(output),
        "smoke_test": True,
    }), encoding="utf-8")

    script = Path(__file__).parents[1] / "workers" / "conventional" / "blender_scene.py"
    env = os.environ.copy()
    env["STUDIOVOICE_3D_SAMPLES"] = "4"
    env["STUDIOVOICE_3D_RESOLUTION_PERCENT"] = "100"
    env["STUDIOVOICE_BLENDER_CONFIG"] = str(config)
    result = subprocess.run(
        [
            blender, "--background", "--factory-startup", "--threads", "2",
            "--python-exit-code", "1", "--python", str(script),
        ],
        capture_output=True,
        text=True,
        timeout=240,
        env=env,
        check=False,
    )

    assert result.returncode == 0, (result.stdout + "\n" + result.stderr)[-12000:]
    frames = sorted(output.glob("frame_*.png"))
    assert len(frames) == 3, (result.stdout + "\\n" + result.stderr)[-12000:]
    assert all(frame.stat().st_size > 1024 for frame in frames)
