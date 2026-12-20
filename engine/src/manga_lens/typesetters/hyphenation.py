"""Hyphenation points: groups the syllables of a word (given by the target language) into pieces of two letters or more."""
from __future__ import annotations

from collections.abc import Callable


def hyphen_pieces(word: str, syllables: Callable[[str], list[str]]) -> list[str]:
    pieces: list[str] = []
    acc = ""
    for s in syllables(word):
        acc += s
        if len(acc) >= 2:
            pieces.append(acc)
            acc = ""
    if acc:
        if pieces:
            pieces[-1] += acc
        else:
            pieces.append(acc)
    return pieces
