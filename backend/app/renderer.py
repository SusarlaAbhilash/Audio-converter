"""Render parsed screenplay blocks with stable per-character voice mapping."""
from __future__ import annotations
import io
import wave
import numpy as np
from .lexicon import apply_lexicon
from .voices import get_voice
from .speech.maya_http import MayaHTTP


def _read_wav(data: bytes):
    with wave.open(io.BytesIO(data), "rb") as wav:
        params = wav.getparams()
        frames = wav.readframes(wav.getnframes())
    if params.nchannels != 1 or params.sampwidth not in (2, 4):
        raise ValueError("Audio must be mono PCM WAV (16-bit or 32-bit)")
    dtype = np.int16 if params.sampwidth == 2 else np.int32
    return params, np.frombuffer(frames, dtype=dtype).astype(np.float32)


def render_screenplay(parsed: dict, assignments: dict, language: str, engine: MayaHTTP, pause_ms: int = 450, include_narration: bool = True) -> bytes:
    if language not in {"en", "te"}:
        raise ValueError("language must be 'en' or 'te'")
    pause_ms = max(0, min(int(pause_ms), 3000))
    audio_parts: list[np.ndarray] = []
    base_params = None
    selected_segments = [segment for segment in parsed.get("segments", [])
                         if segment["kind"] not in {"scene_heading", "transition"}
                         and not (segment["kind"] == "narration" and not include_narration)
                         and segment.get("text", "").strip()]
    for segment_index, segment in enumerate(selected_segments):
        speaker = segment.get("speaker") or "NARRATOR"
        config = assignments.get(speaker) or {}
        language_voice = config.get("voices", {}).get(language) or config.get("voice_id")
        if not language_voice:
            raise ValueError(f"No {language} voice is assigned to {speaker}.")
        voice = get_voice(language_voice)
        if not voice:
            raise ValueError(f"Unknown voice '{language_voice}' assigned to {speaker}.")
        text = apply_lexicon(segment["text"], language).strip()
        if not text:
            continue
        wav_bytes = engine.synthesize(text, language, voice["id"])
        params, samples = _read_wav(wav_bytes)
        signature = (params.framerate, params.sampwidth, params.nchannels)
        if base_params is None:
            base_params = params
        elif signature != (base_params.framerate, base_params.sampwidth, base_params.nchannels):
            raise ValueError("Maya TTS returned inconsistent audio formats between dialogue blocks.")
        dtype = np.int16 if params.sampwidth == 2 else np.int32
        audio_parts.append(samples.astype(dtype))
        if pause_ms and segment_index < len(selected_segments) - 1:
            audio_parts.append(np.zeros(int(params.framerate * pause_ms / 1000), dtype=dtype))
    if not audio_parts or base_params is None:
        raise ValueError("No speech segments were available to render.")
    combined = np.concatenate(audio_parts)
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(base_params.sampwidth); wav.setframerate(base_params.framerate)
        wav.writeframes(combined.tobytes())
    return output.getvalue()
