"""English, Portuguese, French, German and Italian as target languages. Spanish has its own module (``es.py``)."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

_CJK_MARKS = str.maketrans({"ー": "—", "！": "!", "？": "?", "、": ",", "，": ",", "。": ".", "：": ":", "；": ";",
                            "「": '"', "」": '"', "『": '"', "』": '"', "\u00a0": " ", "\u202f": " "})


def tidy(text: str, spaced_marks: bool = False) -> str:
    """Typography shared by these languages. ``spaced_marks``: French writes a space before ! ? : and ;."""
    t = text.translate(_CJK_MARKS).replace("¿", "").replace("¡", "")
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)
    t = re.sub(r"([,;:])(?=[^\s\d,;:.!?\"')\]])", r"\1 ", t)
    t = re.sub(r"[,;:]+\s*(?=[!?])", "", t)
    t = re.sub(r"!+\?+", "?!", t)
    t = re.sub(r"[,;:\s]+$", "", t)
    t = re.sub(r"^[,;:\s]+", "", t)
    if spaced_marks:
        t = re.sub(r"(?<=[^\s.!?…])([!?]+)", r" \1", t)
        t = re.sub(r"(?<=[^\s\d])([:;])(?=\s)", r" \1", t)
    return t


def split_syllables(word: str, vowels: str, digraphs: tuple[str, ...] = (), clusters: frozenset[str] = frozenset(),
                    tail: int = 2) -> list[str]:
    """Syllables by the rule these languages share: one consonant goes with the next vowel, several are divided before
    the last one or before a group that can start a word. Neighbouring vowels are never separated.

    ``tail`` is the fewest letters that may be carried over to the next line.
    """
    low = word.lower()
    if len(word) < 4 or not low.isalpha() or len(low) != len(word):
        return [word]
    units: list[tuple[int, int, bool]] = []            # (start, end, is a vowel)
    i = 0
    while i < len(low):
        size = next((len(d) for d in digraphs if low.startswith(d, i)), 1)
        units.append((i, i + size, size == 1 and low[i] in vowels))
        i += size
    cuts = []
    nuclei = [k for k, u in enumerate(units) if u[2]]
    for a, b in zip(nuclei, nuclei[1:]):
        if b == a + 1:
            continue
        first = b - 1                                  # first consonant that goes with the next vowel
        while first - 1 > a and low[units[first - 1][0]:units[first][1]] in clusters:
            first -= 1
        cuts.append(units[first][0])
    cuts = [c for c in cuts if c >= 2 and len(word) - c >= tail]
    return [word[a:b] for a, b in zip([0, *cuts], [*cuts, len(word)])]


_LIQUIDS = frozenset(a + b for a in "pbcfgtdv" for b in "lr") - {"dl", "tl"}
_ITALIAN = _LIQUIDS | frozenset("s" + c for c in "bcdfglmnpqrtv") | {"sch", "sgh"}


@dataclass(frozen=True)
class WesternLanguage:
    code: str
    name: str
    required_glyphs: str
    short_words: frozenset[str]
    prompt_notes: str
    split: Callable[[str], list[str]] = lambda word: [word]
    spaced_marks: bool = False

    def postprocess(self, text: str) -> str:
        return tidy(text, self.spaced_marks)

    def upper(self, text: str) -> str:
        return text.upper()

    def syllables(self, word: str) -> list[str]:
        return self.split(word)


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# English is not hyphenated: its rules depend on the origin of each word and a wrong break is hard to read.
ENGLISH = WesternLanguage(
    "en", "English", "", _words("a an the of to in on at by for and or but if is it i my your his her our no so as"),
    "English specifics:\n- Write everyday spoken English with contractions (I'm, don't, you're).\n"
    "- Keep \"...\" where the original trails off, and stutters like \"W-what\".")

PORTUGUESE = WesternLanguage(
    "pt", "Brazilian Portuguese", "áâãàçéêíóôõú",
    _words("o a os as um uma de do da dos das em no na nos nas e ou que se com por para pra ao à é eu te me não"),
    "Portuguese specifics:\n- Use everyday Brazilian Portuguese; address people as \"você\".\n"
    "- Keep \"...\" where the original trails off, and stutters like \"O-o quê\".",
    lambda w: split_syllables(w, "aáâãàeéêiíoóôõuúü", ("ch", "lh", "nh"), _LIQUIDS))

FRENCH = WesternLanguage(
    "fr", "French", "àâçèéêëîïôùûüœ",
    _words("le la les un une des de du au aux et ou à en y je tu il on ne se me te ce sa son ma mon ta ton que qui si est"),
    "French specifics:\n- Use spoken French; choose \"tu\" or \"vous\" by how close the speakers are.\n"
    "- Keep \"...\" where the original trails off, and stutters like \"Q-quoi\".",
    lambda w: split_syllables(w, "aàâeèéêëiîïoôuùûüyœ", ("ch", "ph", "th", "gn", "qu"), _LIQUIDS, tail=4),
    spaced_marks=True)

GERMAN = WesternLanguage(
    "de", "German", "äöüß",
    _words("der die das den dem ein eine einen zu in im an am auf und oder ist ich du er sie es wir ihr nicht so mit von"),
    "German specifics:\n- Use spoken German; choose \"du\" or \"Sie\" by how close the speakers are.\n"
    "- Keep \"...\" where the original trails off, and stutters like \"W-was\".",
    lambda w: split_syllables(w, "aäeioöuüy", ("sch", "ch", "ck", "ph", "th", "qu"), tail=3))

ITALIAN = WesternLanguage(
    "it", "Italian", "àèéìòù",
    _words("il lo la i gli le un uno una di a da in con su per tra e o che si mi ti ci vi non è al del nel se io tu"),
    "Italian specifics:\n- Use spoken Italian; choose \"tu\" or \"Lei\" by how close the speakers are.\n"
    "- Keep \"...\" where the original trails off, and stutters like \"C-cosa\".",
    lambda w: split_syllables(w, "aàeèéiìoòuù", ("ch", "gh", "gn", "gl", "qu"), _ITALIAN))
