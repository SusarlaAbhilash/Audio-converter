#!/usr/bin/env python3
"""Download only the files required by the local Mithi v1 Edge CPU runtime."""
from __future__ import annotations

from pathlib import Path

from huggingface_hub import snapshot_download

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "models" / "mithi-v1-edge"
REPO_ID = "Oomni/mithi-v1-edge"


def main() -> int:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {REPO_ID} into {MODEL_DIR}")
    snapshot_download(
        repo_id=REPO_ID,
        local_dir=str(MODEL_DIR),
        allow_patterns=[
            "README.md",
            "LICENSE",
            "config.json",
            "run.py",
            "*.safetensors",
            "indic_encoder/**",
        ],
    )
    required = [
        MODEL_DIR / "run.py",
        MODEL_DIR / "config.json",
        MODEL_DIR / "decoder.safetensors",
        MODEL_DIR / "writer.safetensors",
        MODEL_DIR / "voices.safetensors",
        MODEL_DIR / "indic_encoder" / "model.safetensors",
        MODEL_DIR / "indic_encoder" / "spiece.model",
    ]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise SystemExit("Model download did not contain required files: " + ", ".join(missing))
    print("Mithi Edge model files are present.")
    print("The download is stored locally; subsequent synthesis does not require Hugging Face access.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
