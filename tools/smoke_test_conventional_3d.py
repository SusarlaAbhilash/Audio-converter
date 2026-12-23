"""Run a real headless Blender/EEVEE/H.264 render without GCP or project assets."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from workers.conventional.three_d_renderer import render_blender_3d_shot


def main() -> None:
    if not shutil.which(os.environ.get("STUDIOVOICE_BLENDER_BINARY", "blender")):
        raise SystemExit("Blender is not installed; install the Conventional Cinema worker runtime first.")
    if not shutil.which("ffprobe"):
        raise SystemExit("ffprobe is required for validating the rendered sample.")

    os.environ.setdefault("STUDIOVOICE_3D_RESOLUTION_PERCENT", "25")
    os.environ.setdefault("STUDIOVOICE_3D_EEVEE_SAMPLES", "8")
    os.environ.setdefault("STUDIOVOICE_3D_THREADS", "2")
    os.environ.setdefault("STUDIOVOICE_3D_SHOT_TIMEOUT", "1800")

    with tempfile.TemporaryDirectory(prefix="studiovoice-3d-smoke-") as directory:
        output = Path(directory) / "conventional-3d-smoke.mp4"
        render_blender_3d_shot(
            scene={
                "heading": "INT. CONTROL ROOM - NIGHT",
                "scene_text": "Rain falls outside. A warning light flashes beside the radio receiver.",
            },
            shot={
                "shot_type": "dialogue_closeup",
                "speaker": "NILA",
                "dialogue_text": "The signal is coming back. We need to move now.",
                "visual_direction": "NILA waves toward the door and speaks with urgency.",
            },
            orientation="landscape",
            duration_seconds=5,
            destination=output,
            actor_names=["KARTHIK", "NILA"],
            character_profiles={
                "NILA": {
                    "name": "NILA",
                    "character_id": "smoke-nila-001",
                    "description": "Long black hair, glasses, medium brown skin, blue jacket.",
                    "visual_style": "3d",
                }
            },
        )
        probe = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=codec_name,width,height,r_frame_rate",
                "-of", "json", str(output),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        streams = json.loads(probe.stdout).get("streams", [])
        if not streams:
            raise RuntimeError("Blender smoke render contains no video stream.")
        stream = streams[0]
        if stream.get("codec_name") != "h264":
            raise RuntimeError(f"Expected H.264 output, got {stream.get('codec_name')!r}.")
        if int(stream.get("width", 0)) < 160 or int(stream.get("height", 0)) < 90:
            raise RuntimeError(f"Rendered video dimensions are too small: {stream!r}.")
        if stream.get("r_frame_rate") != "24/1":
            raise RuntimeError(f"Expected 24 fps, got {stream.get('r_frame_rate')!r}.")
        if output.stat().st_size < 1024:
            raise RuntimeError("Rendered smoke MP4 is unexpectedly small.")
        print(json.dumps({
            "status": "passed",
            "renderer": "Blender EEVEE headless",
            "codec": stream["codec_name"],
            "width": stream["width"],
            "height": stream["height"],
            "fps": stream["r_frame_rate"],
            "bytes": output.stat().st_size,
        }, indent=2))


if __name__ == "__main__":
    main()
