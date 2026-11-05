"""Language of a question, so that the answer is written in it.

py3langid, as in Lancy 0.x: its model ships inside the package, so nothing is
downloaded at runtime. It names the language of all 202 golden questions
correctly (German, English, French, Italian; most under one line), so there is
no minimum length for a question.
"""

from functools import lru_cache

_NAMES = {
    "de": "German",
    "en": "English",
    "fr": "French",
    "it": "Italian",
    "es": "Spanish",
    "pt": "Portuguese",
    "nl": "Dutch",
    "sv": "Swedish",
    "no": "Norwegian",
    "da": "Danish",
    "fi": "Finnish",
    "pl": "Polish",
    "cs": "Czech",
    "ru": "Russian",
    "tr": "Turkish",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
}


@lru_cache(maxsize=1)
def _identifier():
    from py3langid.langid import MODEL_FILE, LanguageIdentifier

    # `from_model_file` resolves the name against the package directory, where
    # the bundled model lives.
    return LanguageIdentifier.from_model_file(MODEL_FILE)


def detect(text: str) -> str:
    """ISO 639-1 code of the language `text` is written in."""
    code, _ = _identifier().classify(" ".join(text.split()))
    return str(code)


def named(code: str) -> bool:
    """Whether the prompts name this language (a short question can be
    detected as one they do not, such as Luxembourgish for German)."""
    return code in _NAMES


def name(code: str) -> str:
    """English name of a language code, for prompts; the code itself when it has none here."""
    return _NAMES.get(code, code)
