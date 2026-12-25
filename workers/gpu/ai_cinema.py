"""Pure AI Cinema planning helpers; safe to import without CUDA/model packages."""
from __future__ import annotations

import hashlib
from typing import Any

from backend.app.speech.language import infer_speech_language

MIN_WAN_VRAM_GB = 24.0


def validate_wan_hardware(
    cuda_available: bool,
    total_memory_bytes: int = 0,
    minimum_vram_gb: float = MIN_WAN_VRAM_GB,
) -> float:
    """Fail early using decimal GB, matching GPU vendor specifications.

    CUDA reports bytes while NVIDIA model specifications advertise decimal GB.
    A 24 GB device is approximately 22.35 GiB, so comparing it to 24 GiB would
    incorrectly reject the cost-conscious minimum GPU.
    """
    if not cuda_available:
        raise RuntimeError("AI Cinema Wan 2.2 requires a CUDA-enabled GPU worker.")
    memory_gb = float(total_memory_bytes) / 1_000_000_000
    if memory_gb + 0.05 < float(minimum_vram_gb):
        raise RuntimeError(
            f"AI Cinema Wan 2.2 requires at least {minimum_vram_gb:.0f} GB GPU VRAM; "
            f"the selected GPU exposes {memory_gb:.2f} GB. Use a supported GPU or "
            "raise the configured minimum only after validating the model's memory needs."
        )
    return memory_gb

def stable_shot_seed(job_id: str, scene_id: str, shot_id: str) -> int:
    """Stable 32-bit seed so retries reproduce the same AI shot."""
    identity = ":".join((str(job_id), str(scene_id), str(shot_id))).encode("utf-8")
    return int.from_bytes(hashlib.sha256(identity).digest()[:4], "big")


def select_character_reference(job: dict[str, Any], shot: dict[str, Any]) -> str | None:
    """Prefer the speaking character's approved image, then referenced characters."""
    references = job.get("character_refs") or {}
    speaker = str(shot.get("speaker") or shot.get("speech_speaker") or "").strip().upper()
    if speaker and references.get(speaker):
        return str(references[speaker])
    searchable = " ".join((
        str(shot.get("prompt") or ""),
        str(shot.get("visual_direction") or ""),
        str(shot.get("dialogue_text") or ""),
        str(shot.get("narration_text") or ""),
    )).upper()
    matches = [name for name in references if name and str(name).upper() in searchable]
    if matches:
        return str(references[sorted(matches, key=len, reverse=True)[0]])
    return job.get("character_reference_uri") or job.get("background_uri")


def build_ai_shot_prompt(
    job: dict[str, Any], scene: dict[str, Any], shot: dict[str, Any]
) -> str:
    """Build a shot prompt with screenplay context and the saved character bible."""
    style = str(job.get("visual_style", "realistic"))
    style_guidance = {
        "realistic": "Photorealistic live-action feature-film cinematography, natural anatomy, skin and fabric textures, physically plausible motion, cinematic lenses and nuanced film lighting.",
        "3d": "High-end 3D animated feature-film visuals, coherent stylized human anatomy, detailed physically based materials and cinematic global illumination.",
        "2d": "High-end 2D theatrical animation, expressive hand-illustrated characters, painterly backgrounds and consistent linework.",
    }.get(style)
    if not style_guidance:
        raise ValueError(f"Unsupported AI Cinema visual style: {style}")

    profiles = job.get("character_profiles") or []
    speaker = str(shot.get("speaker") or shot.get("speech_speaker") or "").strip().upper()
    heading = str(scene.get("heading") or "").strip()
    direction = str(shot.get("visual_direction") or shot.get("prompt") or "").strip()
    dialogue = str(shot.get("dialogue_text") or shot.get("narration_text") or "").strip()
    searchable = " ".join((heading, direction, dialogue)).upper()
    relevant_profiles = [
        item for item in profiles
        if str(item.get("name") or "").strip()
        and (
            str(item.get("name") or "").strip().upper() == speaker
            or str(item.get("name") or "").strip().upper() in searchable
        )
    ][:4]
    character_context = " ".join(
        f"Approved character identity for {item.get('name')}: "
        f"{str(item.get('description') or '').strip()[:450]}. "
        "Preserve the same face, hair, build and wardrobe cues; do not redesign this character."
        for item in relevant_profiles
    )
    delivery = str(shot.get("delivery") or shot.get("cue") or "").strip()
    export_profile = job.get("export_profile") or {}
    target_aspect = str(export_profile.get("aspect_ratio") or "16:9")
    framing_guidance = (
        "Compose for a final " + target_aspect + " cinema frame. Keep faces, hands and story-critical action "
        "within a generous central safe area; avoid putting important details at extreme frame edges. "
        "The final master may be fitted or centre-cropped; never stretch the image."
    )
    parts = [
        style_guidance,
        framing_guidance,
        "Create one coherent feature-film shot with stable screen direction, natural motion and consistent scene geography.",
        f"Scene and time: {heading}." if heading else "",
        f"Shot direction: {direction[:1600]}." if direction else "",
        character_context,
        f"Performance delivery: {delivery}." if delivery else "",
        f"Spoken-line context (do not render text on screen): {dialogue[:900]}." if dialogue else "",
        "No subtitles, captions, titles, logos, watermarks or legible text in the generated image.",
    ]
    return " ".join(part for part in parts if part).strip()[:5000]


def resolve_voice_assignment(
    assignments: dict[str, Any], speaker: str, text: str
) -> tuple[str, str]:
    """Resolve a saved Audio Studio assignment for one dialogue/narration shot."""
    language = infer_speech_language(text)
    key = str(speaker or "NARRATOR").strip().upper()
    assignment = next((
        value for name, value in (assignments or {}).items()
        if str(name).strip().upper() == key
    ), None)
    voice = ((assignment or {}).get("voices") or {}).get(language)
    if not voice:
        raise ValueError(
            f"No {language.upper()} voice is assigned to {key}. Assign this character's "
            f"{language.upper()} voice in Audio Studio before starting AI Cinema."
        )
    return language, str(voice)


def build_ai_standard_frame_prompt(
    job: dict[str, Any], scene: dict[str, Any], shot: dict[str, Any]
) -> str:
    """Describe the 16:9 base composition before any large-format expansion."""
    standard_job = dict(job)
    profile = dict(job.get("export_profile") or {})
    profile["aspect_ratio"] = "16:9"
    standard_job["export_profile"] = profile
    return (
        build_ai_shot_prompt(standard_job, scene, shot)
        + " Establish one coherent 16:9 standard-screen source frame. Compose the complete "
          "central action and all characters inside this 16:9 view; avoid clipping heads, "
          "hands or story-critical objects. This is the protected source composition for "
          "a later large-format expansion."
    )


def build_ai_expansion_prompt(
    job: dict[str, Any], scene: dict[str, Any], shot: dict[str, Any], aspect_ratio: str
) -> str:
    """Instruct the outpainting model to extend only the canvas outside the 16:9 source."""
    if aspect_ratio == "1.43":
        direction = "vertically above and below the 16:9 source frame"
    elif aspect_ratio in {"1.90", "2.39"}:
        direction = "horizontally to the left and right of the 16:9 source frame"
    else:
        raise ValueError("Expanded cinema framing must be 1.43:1, 1.90:1 or 2.39:1.")
    return (
        build_ai_standard_frame_prompt(job, scene, shot)
        + " Extend the exact same scene " + direction + ". Add plausible new scenery and "
          "environmental details that continue the original location, lighting, weather, "
          "perspective and color grade. Keep the source frame's characters, objects and "
          "camera instant unchanged. Do not stretch, duplicate subjects, add borders or "
          "introduce captions, titles or text."
    )
