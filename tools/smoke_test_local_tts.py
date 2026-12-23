#!/usr/bin/env python3
"""Run real bilingual, multi-character acceptance renders through the StudioVoice API.

Start the local CPU model model server and StudioVoice API first, then run from the repository root:
  python tools/smoke_test_local_tts.py
  python tools/smoke_test_local_tts.py --app-url http://127.0.0.1:8000

This intentionally performs real GPU inference; it is not part of ordinary CI.
"""
from __future__ import annotations

import argparse
import wave
from pathlib import Path

import httpx

SAMPLE_RATE = 24_000


def validate_audio(path: Path, data: bytes) -> tuple[float, int]:
    if not data:
        raise RuntimeError(f"{path.name}: API returned an empty audio body")
    path.write_bytes(data)
    try:
        with wave.open(str(path), "rb") as wav:
            if wav.getnchannels() != 1:
                raise RuntimeError(f"{path.name}: expected mono audio, got {wav.getnchannels()} channels")
            if wav.getsampwidth() != 2:
                raise RuntimeError(f"{path.name}: expected signed 16-bit PCM, got {wav.getsampwidth() * 8}-bit")
            if wav.getframerate() != SAMPLE_RATE:
                raise RuntimeError(f"{path.name}: expected {SAMPLE_RATE} Hz, got {wav.getframerate()} Hz")
            frame_count = wav.getnframes()
            frames = wav.readframes(frame_count)
    except (wave.Error, OSError) as exc:
        raise RuntimeError(f"{path.name}: generated file is not a readable WAV: {exc}") from exc

    if frame_count <= 0 or not frames:
        raise RuntimeError(f"{path.name}: generated audio is empty")
    if not any(frames):
        raise RuntimeError(f"{path.name}: generated PCM contains only zero-valued samples")
    duration = frame_count / SAMPLE_RATE
    if duration <= 0.1:
        raise RuntimeError(f"{path.name}: audio duration is unexpectedly short ({duration:.3f}s)")
    return duration, len(data)


def response_error(response: httpx.Response) -> str:
    try:
        body = response.json()
        return str(body.get("detail") or body)
    except ValueError:
        return response.text[:500]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-url", default="http://127.0.0.1:8000",
                        help="StudioVoice API base URL (default: http://127.0.0.1:8000)")
    parser.add_argument("--output-dir", type=Path,
                        default=Path(__file__).resolve().parents[1] / "generated" / "acceptance",
                        help="Directory for generated English and Telugu WAV samples")
    parser.add_argument("--male-voice", default="Siddhant")
    parser.add_argument("--female-voice", default="Vaidehi")
    parser.add_argument("--timeout", type=float, default=600,
                        help="Per-request timeout in seconds (default: 600)")
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    assignments = {
        "KARTHIK": {"gender": "male", "voices": {"en": args.male_voice, "te": args.male_voice}},
        "NILA": {"gender": "female", "voices": {"en": args.female_voice, "te": args.female_voice}},
    }
    scenes = [
        (
            "en",
            "KARTHIK\nThe signal is coming back.\n\nNILA\nDo not touch that panel.",
            args.output_dir / "studiovoice-english-character-scene.wav",
        ),
        (
            "te",
            "KARTHIK\nసిగ్నల్ మళ్లీ వస్తోంది.\n\nNILA\nఆ ప్యానెల్‌ను తాకవద్దు.",
            args.output_dir / "studiovoice-telugu-character-scene.wav",
        ),
    ]

    failures = 0
    try:
        with httpx.Client(base_url=args.app_url.rstrip("/"), timeout=args.timeout) as client:
            try:
                health = client.get("/api/health", timeout=10)
                health.raise_for_status()
                status = health.json()
            except Exception as exc:
                print(f"FAIL API health | Cannot reach StudioVoice at {args.app_url}: {exc}")
                return 2

            if not status.get("tts_available"):
                print("FAIL model readiness | StudioVoice API is running but local CPU model TTS is not ready.")
                print(status.get("tts", {}))
                print("Start ./start-model.sh and wait until the model health endpoint returns HTTP 200.")
                return 2

            for language, screenplay, output_path in scenes:
                try:
                    response = client.post(
                        "/api/render",
                        json={
                            "script": screenplay,
                            "assignments": assignments,
                            "language": language,
                            "pause_ms": 250,
                            "include_narration": False,
                        },
                    )
                    if response.is_error:
                        raise RuntimeError(f"render API HTTP {response.status_code}: {response_error(response)}")
                    result = response.json()
                    if result.get("segments") != 2:
                        raise RuntimeError(
                            f"expected 2 character dialogue segments, got {result.get('segments')}"
                        )
                    audio_response = client.get(result["file"])
                    if audio_response.is_error:
                        raise RuntimeError(
                            f"audio download HTTP {audio_response.status_code}: {response_error(audio_response)}"
                        )
                    duration, size = validate_audio(output_path, audio_response.content)
                    print(
                        f"PASS {language.upper():>2} | {result['segments']} character segments | "
                        f"male={args.male_voice} female={args.female_voice} | "
                        f"{duration:.2f}s | {size} bytes | {output_path}"
                    )
                except Exception as exc:
                    failures += 1
                    print(f"FAIL {language.upper():>2} | {exc}")
    except httpx.RequestError as exc:
        print(f"FAIL API request | {exc}")
        return 2

    if failures:
        print(f"\nAcceptance test failed: {failures} language render(s) did not pass.")
        return 1

    print("\nBoth live bilingual multi-character renders passed structural checks.")
    print("Listen to the WAVs and verify Telugu diction, natural pacing, emotional delivery,")
    print("character separation and voice consistency before approving film use.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
