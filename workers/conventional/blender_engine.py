"""Headless Blender renderer for deterministic Conventional Cinema 3D shots.

The worker owns job orchestration and GCS access. This module only serializes a
validated scene payload, runs Blender in an isolated process, and encodes frames.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any


class BlenderRenderError(RuntimeError):
    """Raised when the 3D scene cannot be rendered or encoded."""


def _safe_text(value: Any, limit: int = 4000) -> str:
    return str(value or "").replace("\x00", "")[:limit]


def build_scene_payload(
    *,
    scene: dict[str, Any],
    shot: dict[str, Any],
    visual_style: str,
    orientation: str,
    duration_seconds: int,
    characters: list[dict[str, Any]] | None = None,
    background_image: str | None = None,
    aspect_ratio: str = "16:9",
    render_width: int | None = None,
    render_height: int | None = None,
) -> dict[str, Any]:
    if visual_style != "3d":
        raise ValueError("The Blender renderer is only used for 3D Conventional Cinema.")
    if orientation not in {"landscape", "portrait"}:
        raise ValueError("Orientation must be landscape or portrait.")
    if aspect_ratio not in {"1.43", "1.90", "2.39", "16:9", "9:16"}:
        raise ValueError("Unsupported Conventional Cinema aspect ratio.")
    if duration_seconds not in {5, 8, 10}:
        raise ValueError("Shot duration must be 5, 8 or 10 seconds.")
    if (render_width is None) != (render_height is None):
        raise ValueError("Both render_width and render_height must be supplied together.")
    if render_width is not None:
        render_width = int(render_width)
        render_height = int(render_height)
        if render_width < 320 or render_height < 320 or render_width > 8192 or render_height > 8192:
            raise ValueError("Render dimensions must be between 320 and 8192 pixels.")
        if render_width * render_height > 17_000_000:
            raise ValueError("Render dimensions exceed the 17-megapixel per-frame safety limit.")
        if render_width % 2 or render_height % 2:
            raise ValueError("Render dimensions must be even numbers for H.264-compatible output.")

    clean_characters = []
    for item in (characters or [])[:12]:
        if not isinstance(item, dict):
            continue
        clean_characters.append({
            "name": _safe_text(item.get("name"), 80) or "Character",
            "description": _safe_text(item.get("description"), 1200),
            "model_path": _safe_text(item.get("model_path"), 1000),
        })
    return {
        "scene": {
            "heading": _safe_text(scene.get("heading"), 500) or "UNTITLED SCENE",
            "scene_id": _safe_text(scene.get("scene_id"), 80),
            "scene_index": int(scene.get("scene_index") or 1),
        },
        "shot": {
            "shot_id": _safe_text(shot.get("shot_id"), 100),
            "shot_type": _safe_text(shot.get("shot_type"), 60) or "action_coverage",
            "speaker": _safe_text(shot.get("speaker"), 80),
            "dialogue_text": _safe_text(shot.get("dialogue_text"), 2400),
            "delivery": _safe_text(shot.get("delivery"), 160),
            "cue": _safe_text(shot.get("cue"), 80),
            "visual_direction": _safe_text(shot.get("visual_direction"), 4000),
            "prompt": _safe_text(shot.get("prompt"), 3000),
            "director": shot.get("director") if isinstance(shot.get("director"), dict) else {},
        },
        "visual_style": visual_style,
        "orientation": orientation,
        "aspect_ratio": aspect_ratio,
        "render_width": render_width,
        "render_height": render_height,
        "duration_seconds": duration_seconds,
        "fps": 24,
        "characters": clean_characters,
        "background_image": _safe_text(background_image, 1000),
    }


def render_conventional_3d_shot(
    *,
    scene: dict[str, Any],
    shot: dict[str, Any],
    visual_style: str,
    orientation: str,
    duration_seconds: int,
    destination: str | Path,
    characters: list[dict[str, Any]] | None = None,
    background_image: str | None = None,
    aspect_ratio: str = "16:9",
    render_width: int | None = None,
    render_height: int | None = None,
) -> Path:
    """Render an actual 3D scene with Blender, then encode its image sequence."""
    blender = os.environ.get("STUDIOVOICE_BLENDER_BIN") or shutil.which("blender")
    if not blender:
        raise BlenderRenderError(
            "Conventional Cinema 3D requires Blender on the worker image. "
            "Deploy the updated workers/conventional/Dockerfile."
        )

    payload = build_scene_payload(
        scene=scene,
        shot=shot,
        visual_style=visual_style,
        orientation=orientation,
        duration_seconds=duration_seconds,
        characters=characters,
        background_image=background_image,
        aspect_ratio=aspect_ratio,
        render_width=render_width,
        render_height=render_height,
    )
    output = Path(destination).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).with_name("blender_scene.py")
    if not script.is_file():
        raise BlenderRenderError("The Blender scene script is missing from the worker image.")

    with tempfile.TemporaryDirectory(prefix="studiovoice-blender-") as temp:
        work = Path(temp)
        config = work / "scene.json"
        frames = work / "frames"
        frames.mkdir()
        config.write_text(json.dumps({
            **payload,
            "output_dir": str(frames),
        }, ensure_ascii=False), encoding="utf-8")

        command = [
            str(blender),
            "--background",
            "--factory-startup",
            "--threads",
            str(max(1, min(32, int(os.environ.get("STUDIOVOICE_BLENDER_THREADS", str(os.cpu_count() or 2)))))),
            "--python-exit-code",
            "1",
            "--python",
            str(script),
        ]
        timeout = min(2700, max(900, duration_seconds * 240))
        blender_env = os.environ.copy()
        blender_env["STUDIOVOICE_BLENDER_CONFIG"] = str(config)
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=timeout,
                check=False, env=blender_env,
            )
        except subprocess.TimeoutExpired as exc:
            raise BlenderRenderError(
                f"Blender exceeded the {timeout}-second shot-render limit."
            ) from exc
        if result.returncode != 0:
            details = (result.stderr or result.stdout or "No Blender diagnostics.")[-6000:]
            raise BlenderRenderError("Blender 3D render failed: " + details)

        expected_frames = duration_seconds * 24
        frame_paths = sorted(frames.glob("frame_*.png"))
        if len(frame_paths) != expected_frames:
            raise BlenderRenderError(
                f"Blender produced {len(frame_paths)} frames; expected {expected_frames}. "
                + (result.stdout or result.stderr or "")[-2000:]
            )

        encode = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-framerate", "24",
            "-i", str(frames / "frame_%05d.png"),
            "-frames:v", str(expected_frames),
            "-an", "-c:v", "libx264", "-preset",
            os.environ.get("STUDIOVOICE_3D_X264_PRESET", "veryfast"),
            "-crf", os.environ.get("STUDIOVOICE_3D_CRF", "20"),
            "-pix_fmt", "yuv420p", "-r", "24",
            "-movflags", "+faststart",
            str(output),
        ]
        try:
            encoded = subprocess.run(
                encode, capture_output=True, text=True, timeout=1800, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise BlenderRenderError("FFmpeg timed out while encoding the 3D shot.") from exc
        if encoded.returncode != 0:
            raise BlenderRenderError(
                "Could not encode the Blender image sequence: "
                + (encoded.stderr or encoded.stdout)[-4000:]
            )

    if not output.is_file() or output.stat().st_size < 4096:
        raise BlenderRenderError("The Blender renderer did not create a valid MP4.")
    return output
