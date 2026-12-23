#!/usr/bin/env python3
"""Run real English and Telugu inference against a live Maya 2 Native server.

From the repository root:
  python tools/smoke_test_maya.py
  python tools/smoke_test_maya.py --base-url http://127.0.0.1:8080

This intentionally performs real GPU inference; it is not part of ordinary CI.
"""
from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.speech.maya_http import MAYA_SAMPLE_RATE, MayaHTTP  # noqa: E402


def validate_audio(path: Path, data: bytes) -> tuple[float, int]:
    path.write_bytes(data)
    try:
        with wave.open(str(path), "rb") as wav:
            if wav.getnchannels() != 1:
                raise RuntimeError(f"{path.name}: expected mono audio, got {wav.getnchannels()} channels")
            if wav.getsampwidth() != 2:
                raise RuntimeError(f"{path.name}: expected signed 16-bit PCM, got {wav.getsampwidth() * 8}-bit")
            if wav.getframerate() != MAYA_SAMPLE_RATE:
                raise RuntimeError(
                    f"{path.name}: expected {MAYA_SAMPLE_RATE} Hz, got {wav.getframerate()} Hz"
                )
            frame_count = wav.getnframes()
            frames = wav.readframes(frame_count)
    except (wave.Error, OSError) as exc:
        raise RuntimeError(f"{path.name}: generated file is not a readable WAV: {exc}") from exc

    if frame_count <= 0 or not frames:
        raise RuntimeError(f"{path.name}: generated audio is empty")
    if not any(frames):
        raise RuntimeError(f"{path.name}: generated PCM contains only zero-valued samples")
    duration = frame_count / MAYA_SAMPLE_RATE
    if duration <= 0.1:
        raise RuntimeError(f"{path.name}: audio duration is unexpectedly short ({duration:.3f}s)")
    return duration, len(data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=None,
        help="Maya server base URL (default: STUDIOVOICE_TTS_URL or http://127.0.0.1:8080)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "generated" / "acceptance",
        help="Directory for generated English and Telugu WAV samples",
    )
    parser.add_argument("--english-voice", default="Siddhant")
    parser.add_argument("--telugu-voice", default="Sreekar")
    args = parser.parse_args()

    client = MayaHTTP(base_url=args.base_url) if args.base_url else MayaHTTP()
    health = client.health()
    if not health.get("available"):
        print("FAIL: Maya server is not ready or unreachable.")
        print(health)
        print("Start it with ./start-model.sh and wait for GET /health to return HTTP 200.")
        return 2

    args.output_dir.mkdir(parents=True, exist_ok=True)
    samples = [
        (
            "en",
            args.english_voice,
            "Hello. This is the StudioVoice English speech acceptance test.",
            args.output_dir / "studiovoice-english-smoke.wav",
        ),
        (
            "te",
            args.telugu_voice,
            "నమస్కారం. ఇది స్టూడియో వాయిస్ తెలుగు ధ్వని పరీక్ష.",
            args.output_dir / "studiovoice-telugu-smoke.wav",
        ),
    ]

    failures = 0
    for language, voice, text, output_path in samples:
        try:
            audio = client.synthesize(text, language, voice)
            duration, size = validate_audio(output_path, audio)
            print(
                f"PASS {language.upper():>2} | voice={voice:<10} | "
                f"duration={duration:.2f}s | bytes={size} | {output_path}"
            )
        except Exception as exc:
            failures += 1
            print(f"FAIL {language.upper():>2} | voice={voice} | {exc}")

    if failures:
        print(f"\nAcceptance test failed: {failures} language(s) did not pass.")
        return 1

    print("\nBoth live inference checks passed. Listen to both files and verify voice quality,")
    print("pronunciation, natural pacing and character consistency before production use.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
