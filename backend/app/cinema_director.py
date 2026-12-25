"""AI Director for deterministic, safe shot planning."""
from __future__ import annotations
import json
import os
import re
import time
from typing import Any
import httpx

class CinemaDirectorError(RuntimeError):
    pass

SHOT_SIZES = {"extreme_wide", "wide", "medium", "medium_close", "close_up", "extreme_close", "over_shoulder", "insert", "two_shot"}
CAMERA_ANGLES = {"eye_level", "low_angle", "high_angle", "overhead", "dutch", "pov"}
CAMERA_MOVEMENTS = {"static", "dolly_in", "dolly_out", "pan_left", "pan_right", "tilt_up", "tilt_down", "tracking", "orbit", "handheld"}
LIGHTING_MOODS = {"natural", "warm_interior", "moonlight", "noir", "golden_hour", "storm", "candlelight", "high_key", "low_key"}

def director_model() -> str:
    model = str(os.environ.get("STUDIOVOICE_DIRECTOR_MODEL", "gemini-3.8-flash")).strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", model):
        raise CinemaDirectorError("Invalid STUDIOVOICE_DIRECTOR_MODEL.")
    return model

def _text(value: Any, limit: int, fallback: str = "") -> str:
    value = str(value or "").replace("\x00", "").strip()
    return value[:limit] if value else fallback

def _choice(value: Any, allowed: set[str], fallback: str) -> str:
    candidate = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return candidate if candidate in allowed else fallback

def _text_list(value: Any, count: int = 8, item_limit: int = 100) -> list[str]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:count]:
        clean = _text(item, item_limit)
        if clean and clean not in result:
            result.append(clean)
    return result

def normalize_direction(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise CinemaDirectorError("AI Director returned an invalid shot instruction.")
    camera = raw.get("camera") if isinstance(raw.get("camera"), dict) else {}
    lighting = raw.get("lighting") if isinstance(raw.get("lighting"), dict) else {}
    try:
        lens = float(camera.get("lens_mm", 50))
    except (TypeError, ValueError):
        lens = 50.0
    lens = max(18.0, min(135.0, lens))
    return {
        "schema_version": 1,
        "shot_size": _choice(raw.get("shot_size"), SHOT_SIZES, "medium"),
        "action": _text(raw.get("action"), 1000),
        "emotion": _text(raw.get("emotion"), 300),
        "blocking": _text(raw.get("blocking"), 1000),
        "visual_direction": _text(raw.get("visual_direction"), 1600),
        "environment_detail": _text(raw.get("environment_detail"), 800),
        "camera": {
            "shot_size": _choice(camera.get("shot_size") or raw.get("shot_size"), SHOT_SIZES, "medium"),
            "angle": _choice(camera.get("angle"), CAMERA_ANGLES, "eye_level"),
            "movement": _choice(camera.get("movement"), CAMERA_MOVEMENTS, "dolly_in"),
            "lens_mm": lens,
        },
        "lighting": {
            "mood": _choice(lighting.get("mood"), LIGHTING_MOODS, "natural"),
            "key_direction": _text(lighting.get("key_direction"), 60, "front_left"),
            "color_temperature": _choice(lighting.get("color_temperature"), {"warm", "neutral", "cool", "mixed"}, "neutral"),
            "lighting_notes": _text(lighting.get("lighting_notes"), 400),
        },
        "props": _text_list(raw.get("props")),
        "ambience": _text_list(raw.get("ambience")),
        "continuity_notes": _text(raw.get("continuity_notes"), 600),
    }

def _post_gemini(
    endpoint: str,
    key: str,
    body: dict[str, Any],
    *,
    timeout: httpx.Timeout,
    context: str,
) -> dict[str, Any]:
    """Call Gemini generateContent with bounded retry on transient 503/429 errors."""
    last_error = "AI Director could not reach the Gemini service."
    for attempt in range(4):
        try:
            response = httpx.post(
                endpoint,
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                json=body,
                timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            last_error = (
                "AI Director timed out while planning a scene batch."
                if context == "scene"
                else "AI Director timed out while planning this shot."
            )
            if attempt < 3:
                time.sleep(min(8.0, 2.0 ** attempt))
                continue
            raise CinemaDirectorError(last_error) from exc
        except httpx.HTTPError as exc:
            last_error = "AI Director could not reach the Gemini service."
            if attempt < 3:
                time.sleep(min(8.0, 2.0 ** attempt))
                continue
            raise CinemaDirectorError(last_error) from exc

        if response.status_code < 400:
            return response.json()

        if response.status_code == 429:
            last_error = (
                "Gemini rate limit or quota reached while planning the scene."
                if context == "scene"
                else "Gemini rate limit or quota reached."
            )
        elif response.status_code in {401, 403}:
            raise CinemaDirectorError("Gemini rejected the saved API key or its permissions.")
        elif response.status_code == 404:
            raise CinemaDirectorError("Configured Gemini model is unavailable. Check STUDIOVOICE_DIRECTOR_MODEL.")
        else:
            last_error = (
                f"Gemini returned HTTP {response.status_code} while planning the scene."
                if context == "scene"
                else f"Gemini returned HTTP {response.status_code}."
            )
        if response.status_code in {429, 502, 503, 504} and attempt < 3:
            time.sleep(min(8.0, 2.0 ** attempt))
            continue
        raise CinemaDirectorError(last_error)
    raise CinemaDirectorError(last_error)


def generate_shot_direction(api_key: str, *, scene: dict[str, Any], shot: dict[str, Any],
                             character_profiles: list[dict[str, Any]] | None = None,
                             previous_shot: dict[str, Any] | None = None,
                             next_shot: dict[str, Any] | None = None) -> dict[str, Any]:
    key = str(api_key or "").strip()
    if len(key) < 8 or len(key) > 512:
        raise CinemaDirectorError("A valid Gemini API key is required for AI Director mode.")
    payload = {
        "scene_heading": _text(scene.get("heading"), 500, "UNTITLED SCENE"),
        "scene_context": _text(scene.get("scene_text"), 6000),
        "current_shot": {
            "shot_id": _text(shot.get("shot_id"), 100),
            "shot_index": int(shot.get("shot_index") or 1),
            "shot_type": _text(shot.get("shot_type"), 60),
            "visual_direction": _text(shot.get("visual_direction"), 2000),
            "dialogue": _text(shot.get("dialogue_text") or shot.get("narration_text"), 1800),
            "speaker": _text(shot.get("speaker"), 80),
            "delivery": _text(shot.get("delivery"), 160),
            "cue": _text(shot.get("cue"), 80),
        },
        "characters": [
            {"name": _text(item.get("name"), 80), "description": _text(item.get("description"), 700)}
            for item in (character_profiles or [])[:12] if isinstance(item, dict)
        ],
        "previous_shot": {
            "visual_direction": _text((previous_shot or {}).get("visual_direction"), 500),
            "continuity_notes": _text(((previous_shot or {}).get("director") or {}).get("continuity_notes"), 300),
        },
        "next_shot": {"visual_direction": _text((next_shot or {}).get("visual_direction"), 500)},
    }
    prompt = (
        "You are the film director and cinematographer for a coherent live-action-style 3D film. "
        "Plan exactly the current shot, respecting the screenplay and continuity. Do not invent a new "
        "character, location, prop, action, or dialogue that conflicts with the screenplay. Choose a "
        "camera size, angle, movement, lens, lighting mood, actor action, emotion and blocking. "
        "The scene is built by a deterministic Blender compiler using reusable 3D assets. "
        "Return ONLY JSON with fields shot_size, action, emotion, blocking, visual_direction, "
        "environment_detail, camera {shot_size, angle, movement, lens_mm}, lighting "
        "{mood, key_direction, color_temperature, lighting_notes}, props (string array), "
        "ambience (string array), continuity_notes. "
        "Allowed shot_size: extreme_wide, wide, medium, medium_close, close_up, extreme_close, "
        "over_shoulder, insert, two_shot. Allowed angle: eye_level, low_angle, high_angle, overhead, dutch, pov. "
        "Allowed movement: static, dolly_in, dolly_out, pan_left, pan_right, tilt_up, tilt_down, tracking, orbit, handheld. "
        "Allowed lighting: natural, warm_interior, moonlight, noir, golden_hour, storm, candlelight, high_key, low_key. "
        "Use visual direction, not code. Keep original dialogue unchanged. Data:\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    model = director_model()
    endpoint = "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent"
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.35, "maxOutputTokens": 1800, "responseMimeType": "application/json"},
    }
    try:
        response_data = _post_gemini(
            endpoint, key, body, timeout=httpx.Timeout(55.0, connect=10.0), context="shot"
        )
        candidates = response_data.get("candidates") or []
        parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
        model_text = "\n".join(str(part.get("text") or "") for part in parts if isinstance(part, dict)).strip()
        if not model_text:
            raise ValueError("empty model response")
        decoded = json.loads(model_text)
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise CinemaDirectorError("AI Director returned malformed JSON. No unvalidated code was executed.") from exc
    return normalize_direction(decoded)

def generate_scene_shot_directions(
    api_key: str,
    *,
    scene: dict[str, Any],
    shots: list[dict[str, Any]],
    character_profiles: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Plan a scene in small batches so a ten-minute sequence does not need one model call per shot."""
    key = str(api_key or "").strip()
    if len(key) < 8 or len(key) > 512:
        raise CinemaDirectorError("A valid Gemini API key is required for AI Director mode.")
    ordered = sorted(
        [item for item in shots if isinstance(item, dict)],
        key=lambda item: int(item.get("shot_index") or 0),
    )
    result: dict[str, dict[str, Any]] = {}
    for offset in range(0, len(ordered), 8):
        batch = ordered[offset:offset + 8]
        shot_inputs = []
        for index, item in enumerate(batch):
            shot_inputs.append({
                "shot_id": _text(item.get("shot_id"), 100),
                "shot_index": int(item.get("shot_index") or 1),
                "shot_type": _text(item.get("shot_type"), 60),
                "visual_direction": _text(item.get("visual_direction"), 1200),
                "dialogue": _text(item.get("dialogue_text") or item.get("narration_text"), 1200),
                "speaker": _text(item.get("speaker"), 80),
                "delivery": _text(item.get("delivery"), 120),
                "cue": _text(item.get("cue"), 80),
                "previous_beat": _text(ordered[offset + index - 1].get("visual_direction"), 300) if offset + index > 0 else "",
                "next_beat": _text(ordered[offset + index + 1].get("visual_direction"), 300) if offset + index + 1 < len(ordered) else "",
            })
        payload = {
            "scene_heading": _text(scene.get("heading"), 500, "UNTITLED SCENE"),
            "scene_context": _text(scene.get("scene_text"), 5000),
            "characters": [
                {"name": _text(item.get("name"), 80), "description": _text(item.get("description"), 500)}
                for item in (character_profiles or [])[:12] if isinstance(item, dict)
            ],
            "shots": shot_inputs,
        }
        prompt = (
            "You are a film director and cinematographer planning one coherent live-action-style 3D scene. "
            "Return one direction for EVERY supplied shot and preserve every shot_id exactly once. "
            "Keep character identity, geography, costume and screen direction consistent across the list. "
            "Respect the screenplay; do not add conflicting events or change dialogue. Give shots varied "
            "but motivated coverage, appropriate camera size/angle/movement/lens, lighting mood, action, "
            "emotion, blocking, environment details, practical props and continuity notes. "
            "Return ONLY a JSON object shaped as {shots:[{shot_id,shot_size,action,emotion,blocking,"
            "visual_direction,environment_detail,camera:{shot_size,angle,movement,lens_mm},"
            "lighting:{mood,key_direction,color_temperature,lighting_notes},props,ambience,continuity_notes}]}. "
            "Allowed shot sizes: extreme_wide, wide, medium, medium_close, close_up, extreme_close, "
            "over_shoulder, insert, two_shot. Allowed angles: eye_level, low_angle, high_angle, overhead, dutch, pov. "
            "Allowed movements: static, dolly_in, dolly_out, pan_left, pan_right, tilt_up, tilt_down, tracking, orbit, handheld. "
            "Allowed lighting moods: natural, warm_interior, moonlight, noir, golden_hour, storm, candlelight, high_key, low_key. "
            "All output fields are descriptive instructions, never code. Input:\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        model = director_model()
        endpoint = "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent"
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.35,
                "maxOutputTokens": 6000,
                "responseMimeType": "application/json",
            },
        }
        try:
            response_data = _post_gemini(
                endpoint, key, body, timeout=httpx.Timeout(85.0, connect=10.0), context="scene"
            )
            candidates = response_data.get("candidates") or []
            parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            model_text = "\n".join(
                str(part.get("text") or "") for part in parts if isinstance(part, dict)
            ).strip()
            decoded = json.loads(model_text) if model_text else {}
            returned = decoded.get("shots") if isinstance(decoded, dict) else None
            if not isinstance(returned, list):
                raise ValueError("missing shots array")
            expected_ids = {str(item.get("shot_id")) for item in batch}
            batch_result: dict[str, dict[str, Any]] = {}
            for item in returned:
                if not isinstance(item, dict):
                    continue
                shot_id = str(item.get("shot_id") or "")
                if shot_id not in expected_ids or shot_id in batch_result:
                    continue
                batch_result[shot_id] = normalize_direction(item)
            if set(batch_result) != expected_ids:
                missing = sorted(expected_ids - set(batch_result))
                raise ValueError("missing shot directions: " + ", ".join(missing))
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            raise CinemaDirectorError(
                "AI Director returned an incomplete or malformed scene plan. No shots in this batch were changed."
            ) from exc
        result.update(batch_result)
    return result


def compile_shot_instruction(scene: dict[str, Any], shot: dict[str, Any],
                             direction: dict[str, Any]) -> dict[str, Any]:
    validated = normalize_direction(direction)
    compiled = dict(shot)
    compiled["director"] = validated
    parts = [validated.get("visual_direction"), validated.get("action"), validated.get("emotion"),
             validated.get("blocking"), validated.get("environment_detail")]
    parts.extend(validated.get("props") or [])
    parts.extend(validated.get("ambience") or [])
    compiled["visual_direction"] = " ".join(part for part in parts if part)[:4000]
    compiled["prompt"] = (
        _text(shot.get("prompt"), 1800) + " Cinematography: " + validated["shot_size"] + ", "
        + validated["camera"]["angle"] + ", " + validated["camera"]["movement"] + ", "
        + str(round(validated["camera"]["lens_mm"])) + "mm lens. Lighting: "
        + validated["lighting"]["mood"] + ". Continuity: " + validated["continuity_notes"]
    )[:3000]
    compiled["scene_context"] = _text(scene.get("scene_text"), 6000)
    return compiled


def verify_director_connection(api_key: str) -> dict[str, Any]:
    """Verify saved credentials and the configured model using production shot planning."""
    planned = generate_scene_shot_directions(
        api_key,
        scene={
            "heading": "STUDIOVOICE AI DIRECTOR CONNECTION CHECK",
            "scene_text": "A quiet, empty cinema stage. This is a connection check, not a production scene.",
        },
        shots=[{
            "shot_id": "connection-check",
            "shot_index": 1,
            "shot_type": "wide",
            "visual_direction": "A simple wide establishing view of an empty cinema stage.",
        }],
        character_profiles=[],
    )
    if set(planned) != {"connection-check"}:
        raise CinemaDirectorError("Gemini connection check returned an incomplete shot plan.")
    return {
        "connected": True,
        "provider": "Google Gemini",
        "model": director_model(),
    }
