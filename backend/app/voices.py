"""Maya 2 Native built-in synthetic voice inventory.

Training-language coverage is copied from the published model card. Every named
voice can be requested in all supported languages; requests outside the listed
training languages are cross-lingual and may sound less native.
"""
VOICES = [
    {"id":"Ahana","name":"Ahana","gender":"female","description":"Young, bright, youthful","trained_languages":["bn","en","gu","hi","kn","ml","mr","or","pa","ta","te"]},
    {"id":"Vaidehi","name":"Vaidehi","gender":"female","description":"Adult, calm, gentle","trained_languages":["bn","en","gu","hi","kn","ml","mr","or","pa","ta","te"]},
    {"id":"Malini","name":"Malini","gender":"female","description":"Mature, steady narrator","trained_languages":["bn","en","gu","hi","kn","ml","mr","or","pa","ta","te"]},
    {"id":"Charvi","name":"Charvi","gender":"female","description":"Young, energetic, upbeat","trained_languages":["bn","en","gu","hi","kn","ml","mr","or","pa","ta","te"]},
    {"id":"Jahnavi","name":"Jahnavi","gender":"female","description":"Adult, warm, friendly","trained_languages":["bn","en","gu","hi","kn","ml","mr","or","ta","te"]},
    {"id":"Anirban","name":"Anirban","gender":"male","description":"Adult, steady narrator","trained_languages":["bn","en","gu","hi","kn","ml","mr","or","pa","ta","te"]},
    {"id":"Nakul","name":"Nakul","gender":"male","description":"Young, bright, youthful","trained_languages":["bn","en","gu","hi","kn","ml","mr","or","pa","ta","te"]},
    {"id":"Vasant","name":"Vasant","gender":"male","description":"Mature, steady narrator","trained_languages":["bn","en","gu","hi","kn","ml","mr","or","ta","te"]},
    {"id":"Siddhant","name":"Siddhant","gender":"male","description":"Adult, clear, professional","trained_languages":["bn","en","gu","hi","kn","ml","mr","or","pa","ta","te"]},
    {"id":"Satvik","name":"Satvik","gender":"male","description":"Young, warm, friendly","trained_languages":["bn","en","gu","hi","kn","ml","mr","or","pa","ta","te"]},
    {"id":"Abhay","name":"Abhay","gender":"male","description":"Natural conversational style","trained_languages":["en","hi"]},
    {"id":"Nivedita","name":"Nivedita","gender":"female","description":"Natural conversational style","trained_languages":["en","hi"]},
    {"id":"Ishwari","name":"Ishwari","gender":"female","description":"Natural conversational style","trained_languages":["hi"]},
    {"id":"Ritvik","name":"Ritvik","gender":"male","description":"Natural conversational style","trained_languages":["hi"]},
    {"id":"Vrinda","name":"Vrinda","gender":"female","description":"Natural conversational style","trained_languages":["hi"]},
    {"id":"Sreekar","name":"Sreekar","gender":"male","description":"Natural conversational style","trained_languages":["en","hi","te"]},
    {"id":"Kayal","name":"Kayal","gender":"female","description":"Natural conversational style","trained_languages":["en","ta"]},
    {"id":"Shaunak","name":"Shaunak","gender":"male","description":"Young, natural conversational style","trained_languages":["en","hi"]},
    {"id":"Akshat","name":"Akshat","gender":"male","description":"Natural conversational style","trained_languages":["en","hi"]},
    {"id":"Tanushree","name":"Tanushree","gender":"female","description":"Natural conversational style","trained_languages":["en","hi"]},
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
