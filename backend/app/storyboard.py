"""Deterministic screenplay-to-storyboard breakdown for long-form productions."""
from __future__ import annotations

import math
import re
import uuid
from typing import Any

from .parser import parse_screenplay


class StoryboardError(ValueError):
    pass


def _words(text: str) -> list[str]:
    return re.findall(r"\S+", text.strip())


def _chunks(text: str, max_words: int, max_chars: int = 2400) -> list[str]:
    words = _words(text)
    result: list[str] = []
    current: list[str] = []
    current_chars = 0
    for word in words:
        parts = [word[i:i + max_chars] for i in range(0, len(word), max_chars)] if len(word) > max_chars else [word]
        for part in parts:
            extra = len(part) + (1 if current else 0)
            if current and (len(current) >= max_words or current_chars + extra > max_chars):
                result.append(" ".join(current))
                current = []
                current_chars = 0
                extra = len(part)
            current.append(part)
            current_chars += extra
    if current:
        result.append(" ".join(current))
    return result or [""]


def build_storyboard(script: str, shot_duration: int = 8, max_shots: int = 1200) -> dict[str, Any]:
    if shot_duration not in {5, 8, 10}:
        raise StoryboardError("Shot duration must be 5, 8 or 10 seconds.")
    if len(script) > 500_000:
        raise StoryboardError("Screenplay is larger than the supported 500,000-character limit.")

    parsed = parse_screenplay(script)
    scenes: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for segment in parsed["segments"]:
        if segment["kind"] == "scene_heading":
            if current:
                scenes.append(current)
            current = {
                "scene_id": f"scene-{len(scenes) + 1:04d}",
                "scene_index": len(scenes) + 1,
                "heading": segment["text"][:500],
                "segments": [],
            }
        elif segment["kind"] == "transition":
            continue
        else:
            if current is None:
                current = {
                    "scene_id": "scene-0001",
                    "scene_index": 1,
                    "heading": "UNTITLED SCENE",
                    "segments": [],
                }
            current["segments"].append(segment)
    if current:
        scenes.append(current)
    if not scenes:
        scenes = [{
            "scene_id": "scene-0001",
            "scene_index": 1,
            "heading": "UNTITLED SCENE",
            "segments": [],
        }]

    total_shots = 0
    for scene in scenes:
        shots: list[dict[str, Any]] = []
        scene_context = scene["heading"]
        establishing_text = next(
            (s["text"] for s in scene["segments"] if s["kind"] == "narration"),
            "",
        )
        establishing = (scene_context + ". " + " ".join(_words(establishing_text)[:34])).strip()
        shots.append({
            "shot_id": f"{scene['scene_id']}-shot-0001",
            "shot_index": 1,
            "shot_type": "establishing",
            "speaker": None,
            "dialogue_text": "",
            "visual_direction": establishing,
            "prompt": (
                f"Establish the location described by {scene_context}. "
                f"Visual action and atmosphere: {establishing_text[:500]}. "
                "Wide cinematic establishing shot, clear geography, deliberate camera movement."
            ),
            "duration_seconds": shot_duration,
            "status": "queued",
        })
        for segment in scene["segments"]:
            if segment["kind"] not in {"dialogue", "narration"}:
                continue
            chunk_size = 20 if segment["kind"] == "dialogue" else 30
            chunks = _chunks(segment["text"], chunk_size)
            for chunk_index, chunk in enumerate(chunks, start=1):
                shot_index = len(shots) + 1
                speaker = segment.get("speaker") if segment["kind"] == "dialogue" else None
                shot_type = "dialogue_closeup" if speaker else "action_coverage"
                shots.append({
                    "shot_id": f"{scene['scene_id']}-shot-{shot_index:04d}",
                    "shot_index": shot_index,
                    "shot_type": shot_type,
                    "speaker": speaker,
                    "dialogue_text": chunk if speaker else "",
                    "narration_text": chunk if segment["kind"] == "narration" else "",
                    "speech_speaker": speaker or ("NARRATOR" if segment["kind"] == "narration" else None),
                    "speech_kind": segment["kind"],
                    "delivery": str(segment.get("delivery") or "")[:160],
                    "cue": str(segment.get("cue") or "")[:80],
                    "visual_direction": chunk,
                    "prompt": (
                        f"Scene: {scene_context}. "
                        + (f"Show {speaker} delivering this line: " if speaker else "Show this action: ")
                        + chunk[:700]
                        + ". Feature-film composition, consistent screen direction, stable character appearance, "
                          "cinematic camera movement and natural lighting."
                    ),
                    "duration_seconds": shot_duration,
                    "status": "queued",
                })
        scene["shot_count"] = len(shots)
        scene["shots"] = shots
        scene["scene_text"] = "\n".join(
            s["text"] for s in scene["segments"] if s["kind"] in {"dialogue", "narration"}
        )
        total_shots += len(shots)
        del scene["segments"]
        if total_shots > max_shots:
            raise StoryboardError(
                f"This screenplay expands to more than {max_shots} shots. "
                "Split it into production parts or increase STUDIOVOICE_MAX_SHOTS."
            )

    return {
        "scenes": scenes,
        "scene_count": len(scenes),
        "shot_count": total_shots,
        "dialogue_count": parsed["dialogue_count"],
        "narration_count": parsed["narration_count"],
        "estimated_screen_time_seconds": total_shots * shot_duration,
    }
