"""Multilingual subtitle translation and SRT generation for movie productions."""
from __future__ import annotations
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable
import httpx
from .speech.language import infer_speech_language

SUBTITLE_LANGUAGES = (
    {"code": "en-IN", "label": "English", "track_language": "eng"},
    {"code": "as-IN", "label": "Assamese", "track_language": "asm"},
    {"code": "bn-IN", "label": "Bengali", "track_language": "ben"},
    {"code": "brx-IN", "label": "Bodo", "track_language": "brx"},
    {"code": "doi-IN", "label": "Dogri", "track_language": "doi"},
    {"code": "gu-IN", "label": "Gujarati", "track_language": "guj"},
    {"code": "hi-IN", "label": "Hindi", "track_language": "hin"},
    {"code": "kn-IN", "label": "Kannada", "track_language": "kan"},
    {"code": "ks-IN", "label": "Kashmiri", "track_language": "kas"},
    {"code": "kok-IN", "label": "Konkani", "track_language": "kok"},
    {"code": "mai-IN", "label": "Maithili", "track_language": "mai"},
    {"code": "ml-IN", "label": "Malayalam", "track_language": "mal"},
    {"code": "mni-IN", "label": "Manipuri (Meiteilon)", "track_language": "mni"},
    {"code": "mr-IN", "label": "Marathi", "track_language": "mar"},
    {"code": "ne-IN", "label": "Nepali", "track_language": "nep"},
    {"code": "od-IN", "label": "Odia", "track_language": "ori"},
    {"code": "pa-IN", "label": "Punjabi", "track_language": "pan"},
    {"code": "sa-IN", "label": "Sanskrit", "track_language": "san"},
    {"code": "sat-IN", "label": "Santali", "track_language": "sat"},
    {"code": "sd-IN", "label": "Sindhi", "track_language": "snd"},
    {"code": "ta-IN", "label": "Tamil", "track_language": "tam"},
    {"code": "te-IN", "label": "Telugu", "track_language": "tel"},
    {"code": "ur-IN", "label": "Urdu", "track_language": "urd"},
)
DEFAULT_SUBTITLE_LANGUAGES = ("en-IN", "te-IN")
LANGUAGE_BY_CODE = {item["code"]: item for item in SUBTITLE_LANGUAGES}
_API_URL = "https://api.sarvam.ai/translate"
_MAX_INPUT_CHARACTERS = 1900

def normalize_subtitle_languages(
    values: list[str] | tuple[str, ...],
    *,
    allow_empty: bool = False,
) -> list[str]:
    if not isinstance(values, (list, tuple)):
        raise ValueError("Select at least one subtitle language.")
    if not values:
        if allow_empty:
            return []
        raise ValueError("Select at least one subtitle language.")
    if len(values) > len(SUBTITLE_LANGUAGES):
        raise ValueError("Choose no more than 23 subtitle languages.")
    result: list[str] = []
    for value in values:
        code = str(value or "").strip()
        if code not in LANGUAGE_BY_CODE:
            raise ValueError(f"Unsupported subtitle language: {code or '(empty)'}.")
        if code not in result:
            result.append(code)
    return result

def subtitle_language(code: str) -> dict[str, str]:
    try:
        return LANGUAGE_BY_CODE[code]
    except KeyError as exc:
        raise ValueError(f"Unsupported subtitle language: {code}.") from exc

def _split_for_translation(text: str, limit: int = _MAX_INPUT_CHARACTERS) -> list[str]:
    normalized = " ".join(str(text or "").split())
    if len(normalized) <= limit:
        return [normalized] if normalized else []
    chunks: list[str] = []
    current = ""
    for word in normalized.split(" "):
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > limit:
            chunks.append(current)
            current = word
        else:
            current = candidate
        while len(current) > limit:
            chunks.append(current[:limit])
            current = current[limit:]
    if current:
        chunks.append(current)
    return chunks

def _translate_piece(text: str, source_code: str, target_code: str, api_key: str) -> str:
    payload = {"input": text, "source_language_code": source_code,
               "target_language_code": target_code, "model": "sarvam-translate:v1",
               "mode": "formal", "numerals_format": "international"}
    headers = {"api-subscription-key": api_key, "Content-Type": "application/json"}
    last_error: Exception | None = None
    for attempt in range(4):
        try:
            response = httpx.post(_API_URL, headers=headers, json=payload, timeout=60.0)
            response.raise_for_status()
            translated = str(response.json().get("translated_text") or "").strip()
            if not translated:
                raise RuntimeError("Subtitle translation service returned an empty translation.")
            return translated
        except httpx.HTTPStatusError as exc:
            last_error = exc
            if exc.response.status_code not in {429, 500, 502, 503, 504} or attempt == 3:
                break
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = exc
            if attempt == 3:
                break
        time.sleep(min(2 ** attempt, 8))
    raise RuntimeError(f"Subtitle translation failed ({last_error}).") from last_error

def translate_subtitle_text(
    text: str, source_code: str, target_code: str, api_key: str | None = None
) -> str:
    source = source_code if source_code.endswith("-IN") else f"{source_code}-IN"
    target = subtitle_language(target_code)["code"]
    if source == target:
        return text.strip()
    resolved_key = str(api_key or os.environ.get("STUDIOVOICE_SUBTITLE_TRANSLATION_API_KEY", "")).strip()
    if not resolved_key:
        raise RuntimeError(
            "Add your Sarvam Translate API key in StudioVoice → Video Studio → Multilingual Subtitles."
        )
    return " ".join(
        _translate_piece(part, source, target, resolved_key)
        for part in _split_for_translation(text)
    )

def _stamp(seconds: float) -> str:
    total_ms = int(max(0, seconds) * 1000)
    hours, remain = divmod(total_ms, 3_600_000)
    minutes, remain = divmod(remain, 60_000)
    secs, millis = divmod(remain, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"

def build_srt_content(
    shots: list[dict],
    target_code: str,
    translator: Callable[[str, str, str], str] | None = None,
    *,
    api_key: str | None = None,
) -> str:
    language = subtitle_language(target_code)
    if translator is None:
        def translate(text: str, source: str, target: str) -> str:
            return translate_subtitle_text(text, source, target, api_key=api_key)
    else:
        translate = translator
    cues: list[dict[str, object]] = []
    clock = 0.0
    for shot in shots:
        duration = float(shot.get("duration_seconds", 8))
        text = str(shot.get("dialogue_text") or shot.get("narration_text") or "").strip()
        if text:
            source_code = "te-IN" if infer_speech_language(text) == "te" else "en-IN"
            audio_cue = shot.get("dialogue_audio_cue") or {}
            timeline_start = float(shot.get("timeline_start_seconds", clock))
            start = timeline_start + 0.25
            cue_duration = float(audio_cue.get("duration_seconds") or max(0.5, duration - 0.4))
            end = min(timeline_start + duration - 0.15, start + max(0.5, cue_duration))
            cues.append({"start": start, "end": max(timeline_start + 0.5, end),
                         "text": text.replace("-->", "—"), "source": source_code})
        clock += duration
    unique = {(str(c["source"]), language["code"], str(c["text"])) for c in cues
              if c["source"] != language["code"]}
    translated: dict[tuple[str, str, str], str] = {}
    if unique:
        max_workers = max(1, min(8, int(os.environ.get("STUDIOVOICE_SUBTITLE_TRANSLATION_CONCURRENCY", "4"))))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {key: executor.submit(translate, key[2], key[0], key[1]) for key in unique}
            for key, future in futures.items():
                translated[key] = future.result()
    entries: list[str] = []
    for index, cue in enumerate(cues, start=1):
        source, text = str(cue["source"]), str(cue["text"])
        if source != language["code"]:
            text = translated[(source, language["code"], text)]
        entries.extend([str(index),
                        f"{_stamp(float(cue['start']))} --> {_stamp(float(cue['end']))}",
                        text, ""])
    return "\n".join(entries)
