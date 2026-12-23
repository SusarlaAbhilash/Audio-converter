"""Lightweight language detection for screenplay dialogue routing."""
from __future__ import annotations


def infer_speech_language(text: str) -> str:
    """Return Telugu when Telugu-script letters are present; otherwise English.

    The current StudioVoice speech workflow supports English and Telugu. This
    deliberately avoids guessing language from names or transliterated text.
    """
    value = str(text or "")
    return "te" if any("\u0c00" <= char <= "\u0c7f" for char in value) else "en"
