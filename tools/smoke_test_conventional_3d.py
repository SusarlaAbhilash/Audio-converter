"""Exercise the complete Blender -> PNG sequence -> H.264 MP4 path."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from workers.conventional.blender_engine import render_conventional_3d_shot


def main() -> None:
    if not shutil.which(os.environ.get("STUDIOVOICE_BLENDER_BIN", "blender")):
        raise SystemExit("Blender is not installed.")
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise SystemExit("FFmpeg and FFprobe are required.")

    os.environ.setdefault("STUDIOVOICE_3D_RESOLUTION_PERCENT", "25")
    os.environ.setdefault("STUDIOVOICE_3D_SAMPLES", "4")
    os.environ.setdefault("STUDIOVOICE_BLENDER_THREADS", "2")

    with tempfile.TemporaryDirectory(prefix="studiovoice-3d-mp4-smoke-") as folder:
        output = Path(folder) / "conventional-3d-smoke.mp4"
        render_conventional_3d_shot(
            scene={
                "scene_id": "smoke-scene",
                "scene_index": 1,
                "heading": "EXT. CITY STREET - NIGHT",
            },
            shot={
                "shot_id": "smoke-shot",
                "shot_type": "action_coverage",
                "speaker": "NILA",
                "dialogue_text": "The bus is here. We need to move.",
                "delivery": "urgent",
                "visual_direction": "NILA walks toward a bus as it drives from left to right through rain.",
                "prompt": "Cinematic city street, wet asphalt, dramatic practical lights.",
            },
            visual_style="3d",
            orientation="landscape",
            duration_seconds=5,
            destination=output,
            characters=[{
                "name": "NILA",
                "description": "Long dark hair, medium brown skin, blue jacket.",
                "model_path": "",
            }],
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
            raise RuntimeError("The rendered MP4 has no video stream.")
        stream = streams[0]
        if stream.get("codec_name") != "h264":
            raise RuntimeError(f"Expected H.264 MP4, got {stream.get('codec_name')!r}.")
        if stream.get("r_frame_rate") != "24/1":
            raise RuntimeError(f"Expected 24 fps, got {stream.get('r_frame_rate')!r}.")
        if int(stream.get("width", 0)) != 320 or int(stream.get("height", 0)) != 180:
            raise RuntimeError(f"Expected 320x180 smoke dimensions, got {stream!r}.")
        if output.stat().st_size < 4096:
            raise RuntimeError("The rendered MP4 is unexpectedly small.")
        print(json.dumps({
            "status": "passed",
            "renderer": "Blender Cycles CPU",
            "codec": stream["codec_name"],
            "resolution": f"{stream['width']}x{stream['height']}",
            "fps": stream["r_frame_rate"],
            "bytes": output.stat().st_size,
        }, indent=2))


if __name__ == "__main__":
    main()
