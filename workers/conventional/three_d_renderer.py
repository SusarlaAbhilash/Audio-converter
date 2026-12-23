"""Subprocess wrapper for Blender-based Conventional Cinema 3D shots."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any


def blender_executable() -> str:
    configured = os.environ.get("STUDIOVOICE_BLENDER_BINARY", "blender").strip()
    resolved = shutil.which(configured)
    if resolved:
        return resolved
    candidate = Path(configured)
    if candidate.is_file():
        return str(candidate)
    raise RuntimeError(
        "Conventional Cinema 3D rendering requires Blender. "
        "Install Blender in the worker image or set STUDIOVOICE_BLENDER_BINARY."
    )


def render_blender_3d_shot(
    *,
    scene: dict[str, Any],
    shot: dict[str, Any],
    orientation: str,
    duration_seconds: int,
    destination: str | Path,
    character_profiles: dict[str, dict[str, Any]] | None = None,
    actor_names: list[str] | None = None,
    background_image: str | None = None,
) -> Path:
    if orientation not in {"landscape", "portrait"}:
        raise ValueError("3D shot orientation must be landscape or portrait.")
    if duration_seconds not in {5, 8, 10}:
        raise ValueError("3D shot duration must be 5, 8 or 10 seconds.")

    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).with_name("blender_scene.py")
    if not script.is_file():
        raise RuntimeError(f"Blender scene builder is missing: {script}")

    # The worker passes only verified, project-owned character metadata. No
    # browser-supplied paths or model URLs enter the Blender process.
    speaker = str(shot.get("speaker") or "").strip()
    names = [str(name).strip() for name in (actor_names or []) if str(name).strip()]
    if shot.get("shot_type") == "dialogue_closeup" and speaker:
        names = [speaker]
    else:
        if speaker and speaker not in names:
            names.insert(0, speaker)
        names = names[:4]
    config = {
        "scene": scene,
        "shot": shot,
        "orientation": orientation,
        "duration_seconds": duration_seconds,
        "destination": str(output.resolve()),
        "actor_names": names,
        "character_profiles": character_profiles or {},
        "background_image": background_image,
        "resolution_percentage": max(50, min(100, int(os.environ.get("STUDIOVOICE_3D_RESOLUTION_PERCENT", "100")))),
        "samples": max(8, min(96, int(os.environ.get("STUDIOVOICE_3D_EEVEE_SAMPLES", "24")))),
        "threads": max(1, min(16, int(os.environ.get("STUDIOVOICE_3D_THREADS", "4")))),
    }
    with tempfile.TemporaryDirectory(prefix="studiovoice-blender-") as temp:
        config_path = Path(temp) / "shot-config.json"
        config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
        command = [
            blender_executable(),
            "--background",
            "--factory-startup",
            "--threads", str(config["threads"]),
            "--python-exit-code", "1",
            "--python", str(script),
            "--",
            "--config", str(config_path),
        ]
        timeout = int(os.environ.get("STUDIOVOICE_3D_SHOT_TIMEOUT", "3600"))
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=max(120, min(timeout, 14400)),
            check=False,
        )
        if result.returncode != 0:
            diagnostic = (result.stderr or result.stdout or "Blender exited without diagnostics")[-6000:]
            raise RuntimeError(f"Blender 3D shot render failed ({result.returncode}): {diagnostic}")
        if not output.is_file() or output.stat().st_size < 1024:
            raise RuntimeError(
                "Blender exited successfully but did not create the expected MP4. "
                + (result.stdout or result.stderr)[-3000:]
            )
    return output
