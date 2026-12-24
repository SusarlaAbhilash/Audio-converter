"""Render parsed screenplay blocks with stable per-character voice mapping."""
from __future__ import annotations
import io
import re
import wave
from typing import Callable
import numpy as np
from .lexicon import apply_lexicon
from .voices import get_voice
from .speech.maya_http import MayaHTTP

# Mithi HTTP API accepts at most 4,000 characters per request. Leave a margin
# for normalisation and keep long scripts renderable as separate voice-consistent
# clauses rather than failing halfway through a feature-length screenplay.
MAX_TTS_CHARS = 3800
INTER_CHUNK_PAUSE_MS = 100


def _read_wav(data: bytes):
    with wave.open(io.BytesIO(data), "rb") as wav:
        params = wav.getparams()
        frames = wav.readframes(wav.getnframes())
    if params.nchannels != 1 or params.sampwidth not in (2, 4):
        raise ValueError("Audio must be mono PCM WAV (16-bit or 32-bit)")
    dtype = np.int16 if params.sampwidth == 2 else np.int32
    return params, np.frombuffer(frames, dtype=dtype).astype(np.float32)


def split_for_tts(text: str, max_chars: int = MAX_TTS_CHARS) -> list[str]:
    """Split long speech at sentence/paragraph/word boundaries without losing text."""
    if max_chars < 100:
        raise ValueError("max_chars must be at least 100")
    remaining = text.strip()
    chunks: list[str] = []
    while len(remaining) > max_chars:
        window = remaining[:max_chars + 1]
        sentence_breaks = list(re.finditer(r"[.!?।॥][\"')\]]*(?=\s|$)", window))
        newline_breaks = list(re.finditer(r"\n+", window))
        whitespace_breaks = list(re.finditer(r"\s+", window))
        if sentence_breaks:
            cut = sentence_breaks[-1].end()
        elif newline_breaks:
            cut = newline_breaks[-1].end()
        elif whitespace_breaks:
            cut = whitespace_breaks[-1].end()
        else:
            # Handle an unusually long unbroken token/URL safely.
            cut = max_chars
        piece = remaining[:cut].strip()
        if not piece:
            cut = max_chars
            piece = remaining[:cut].strip()
        chunks.append(piece)
        remaining = remaining[cut:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


class RenderCancelled(RuntimeError):
    """The user explicitly cancelled a durable Audio Studio render."""


def render_screenplay(
    parsed: dict,
    assignments: dict,
    language: str,
    engine: MayaHTTP,
    pause_ms: int = 450,
    include_narration: bool = True,
    progress_callback: Callable[[int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> bytes:
    if language not in {"en", "te"}:
        raise ValueError("language must be 'en' or 'te'")
    pause_ms = max(0, min(int(pause_ms), 3000))
    audio_parts: list[np.ndarray] = []
    base_params = None
    selected_segments = [
        segment for segment in parsed.get("segments", [])
        if segment["kind"] not in {"scene_heading", "transition"}
        and not (segment["kind"] == "narration" and not include_narration)
        and segment.get("text", "").strip()
    ]
    total_segments = len(selected_segments)
    for segment_index, segment in enumerate(selected_segments):
        if cancel_check and cancel_check():
            raise RenderCancelled("Audio render cancelled by the project owner.")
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
        chunks = split_for_tts(text)
        for chunk_index, chunk in enumerate(chunks):
            if cancel_check and cancel_check():
                raise RenderCancelled("Audio render cancelled by the project owner.")
            wav_bytes = engine.synthesize(chunk, language, voice["id"])
            params, samples = _read_wav(wav_bytes)
            signature = (params.framerate, params.sampwidth, params.nchannels)
            if base_params is None:
                base_params = params
            elif signature != (base_params.framerate, base_params.sampwidth, base_params.nchannels):
                raise ValueError("Mithi TTS returned inconsistent audio formats between dialogue blocks.")
            dtype = np.int16 if params.sampwidth == 2 else np.int32
            audio_parts.append(samples.astype(dtype))
            if chunk_index < len(chunks) - 1:
                gap_ms = INTER_CHUNK_PAUSE_MS
            elif segment_index < len(selected_segments) - 1:
                gap_ms = pause_ms
            else:
                gap_ms = 0
            if gap_ms:
                audio_parts.append(np.zeros(int(params.framerate * gap_ms / 1000), dtype=dtype))
        if progress_callback:
            progress_callback(segment_index + 1, total_segments)
    if cancel_check and cancel_check():
        raise RenderCancelled("Audio render cancelled by the project owner.")
    if not audio_parts or base_params is None:
        raise ValueError("No speech segments were available to render.")
    combined = np.concatenate(audio_parts)
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(base_params.sampwidth)
        wav.setframerate(base_params.framerate)
        wav.writeframes(combined.tobytes())
    return output.getvalue()
