"""Language-neutral cleaning of texts sent to the model and similarity helpers."""
from __future__ import annotations

import difflib
import re
import unicodedata

RE_CJK = re.compile(r"[\u3040-\u30fb\u30fd-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]")


RE_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def is_translatable(t: str) -> bool:
    return any(c.isalnum() for c in t)


def clean_input(t: str, maximum: int) -> str:
    t = RE_CONTROL_CHARS.sub(" ", t.replace("\r", " ").replace("\n", " "))
    t = re.sub(r"\s+", " ", t).strip()
    return t[:maximum]


def sentence_case(t: str, language: str = "") -> str:
    """Text lettered in capitals, as most comics are, in sentence case; anything else unchanged.

    Small models read "ESTAVA CHOVENDO" as if it were not ordinary text and leave words untranslated. Names lose their
    capital letter, which does not matter: the translation is lettered in capitals again.
    """
    letters = [c for c in t if c.isalpha()]
    upper = sum(c.isupper() for c in letters)
    if len(letters) < 2 or upper < 0.7 * len(letters) or RE_CJK.search(t):
        return t
    t = re.sub(r"(^|[.!?…]\s+|[¿¡\"«“])([^\W\d_])", lambda m: m[1] + m[2].upper(), t.lower())
    if language != "en":
        return t
    return re.sub(r"(?<![\w'])i(?=$|[\s,.!?…]|'(?:m|ll|ve|d)\b)", "I", t)


def mentions(text: str, term: str) -> bool:
    """Whether the glossary ``term`` appears in ``text``: as a whole word, in any case, for scripts that have both."""
    if RE_CJK.search(term):
        return term in text
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE) is not None


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]", "", s).strip()


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def estimate_tokens(s: str) -> int:
    source = len(RE_CJK.findall(s))
    return source + (len(s) - source) // 2 + 4
