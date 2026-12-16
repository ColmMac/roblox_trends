"""Text normalisation shared by the loop classifier and theme extraction."""

import re
import unicodedata

_CURLY_APOSTROPHES = str.maketrans({"‘": "'", "’": "'"})
_URL = re.compile(r"https?://\S+")
_POSSESSIVE = re.compile(r"'(?=s\b)")
_DISALLOWED = re.compile(r"[^a-z0-9+\s]")


def normalize(text: str | None) -> str:
    """Lowercase ASCII words separated by single spaces; '' for None."""
    if not text:
        return ""
    result = unicodedata.normalize("NFKC", text).lower().translate(_CURLY_APOSTROPHES)
    result = _POSSESSIVE.sub("", _URL.sub(" ", result))
    return " ".join(_DISALLOWED.sub(" ", result).split())


def singularize(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word
