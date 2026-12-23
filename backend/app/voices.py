"""Mithi v1 Edge built-in synthetic voice inventory.

The model card documents these ten voices for English and all supported Indic
languages, including Telugu. StudioVoice exposes English and Telugu only.
"""
_LANGUAGES = ["en", "te"]

VOICES = [
    {"id": "Satvik", "name": "Satvik", "gender": "male", "description": "Mithi Edge male voice", "trained_languages": _LANGUAGES},
    {"id": "Anirban", "name": "Anirban", "gender": "male", "description": "Mithi Edge male voice", "trained_languages": _LANGUAGES},
    {"id": "Nakul", "name": "Nakul", "gender": "male", "description": "Mithi Edge male voice", "trained_languages": _LANGUAGES},
    {"id": "Vasant", "name": "Vasant", "gender": "male", "description": "Mithi Edge male voice", "trained_languages": _LANGUAGES},
    {"id": "Siddhant", "name": "Siddhant", "gender": "male", "description": "Mithi Edge male voice", "trained_languages": _LANGUAGES},
    {"id": "Charvi", "name": "Charvi", "gender": "female", "description": "Mithi Edge female voice", "trained_languages": _LANGUAGES},
    {"id": "Ahana", "name": "Ahana", "gender": "female", "description": "Mithi Edge female voice", "trained_languages": _LANGUAGES},
    {"id": "Vaidehi", "name": "Vaidehi", "gender": "female", "description": "Mithi Edge female voice", "trained_languages": _LANGUAGES},
    {"id": "Malini", "name": "Malini", "gender": "female", "description": "Mithi Edge female voice", "trained_languages": _LANGUAGES},
    {"id": "Jahnavi", "name": "Jahnavi", "gender": "female", "description": "Mithi Edge female voice", "trained_languages": _LANGUAGES},
]

SUPPORTED_LANGUAGES = {"as", "bn", "en", "gu", "hi", "kn", "ml", "mr", "or", "pa", "ta", "te"}


def list_voices(language: str | None = None, gender: str | None = None, allow_cross_language: bool = False):
    result = VOICES
    if gender and gender != "any":
        result = [voice for voice in result if voice["gender"] == gender]
    if language:
        result = [
            voice for voice in result
            if allow_cross_language or language in voice["trained_languages"]
        ]
    return [
        {
            **voice,
            "language_match": (
                "trained" if language and language in voice["trained_languages"]
                else "cross_lingual" if language
                else None
            ),
        }
        for voice in result
    ]


def get_voice(voice_id: str) -> dict | None:
    return next((voice for voice in VOICES if voice["id"].casefold() == voice_id.casefold()), None)
