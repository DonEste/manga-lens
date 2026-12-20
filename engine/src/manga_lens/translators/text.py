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


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]", "", s).strip()


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def estimate_tokens(s: str) -> int:
    source = len(RE_CJK.findall(s))
    return source + (len(s) - source) // 2 + 4
