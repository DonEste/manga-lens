"""Spanish as a target language: prompt name, typography of the model output, syllabification, casing and glyphs."""
from __future__ import annotations

import re

NAME = "Spanish"
CODE = "es"

# Characters the typesetting font must be able to draw (checked by `manga-lens doctor`; missing ones are substituted).
REQUIRED_GLYPHS = "áéíóúüñ¿¡"

# Words that should not end a line (articles, prepositions, conjunctions, clitics).
SHORT_WORDS = frozenset({
    "el", "la", "los", "las", "un", "una", "de", "del", "a", "al", "y", "e", "o", "u", "en",
    "con", "por", "que", "se", "su", "mi", "tu", "lo", "le", "me", "te", "no", "es", "si", "ni",
})

_VOWELS = set("aeiouáéíóúüy")
_STRONG = set("aeoáéó")
_WEAK_ACCENTED = set("íú")
_INSEPARABLE_CLUSTERS = {a + b for a in "pbcfgk" for b in "lr"} | {"dr", "tr"}


def syllables(word: str) -> list[str]:
    p = word
    pl = p.lower()
    n = len(p)
    if n < 2 or not pl.isalpha():
        return [p]
    parts: list[list] = []
    i = 0
    while i < n:
        c = pl[i]
        if c == "y":
            is_vowel = i == n - 1
            parts.append([p[i], "v" if is_vowel else "c"])
        elif c in _VOWELS:
            if c == "u" and parts and parts[-1][1] == "c" and (
                pl[i - 1] == "q" or (pl[i - 1] == "g" and i + 1 < n and pl[i + 1] in "eié")
            ):
                parts[-1][0] += p[i]
            else:
                parts.append([p[i], "v"])
        elif pl[i:i + 2] in ("ch", "ll", "rr"):
            parts.append([p[i:i + 2], "c"])
            i += 1
        else:
            parts.append([p[i], "c"])
        i += 1

    nuclei: list[tuple[int, int]] = []
    i = 0
    while i < len(parts):
        if parts[i][1] == "v":
            j = i + 1
            while j < len(parts) and parts[j][1] == "v":
                a, b = parts[j - 1][0].lower(), parts[j][0].lower()
                hiatus = (
                    (a in _STRONG and b in _STRONG) or a in _WEAK_ACCENTED or b in _WEAK_ACCENTED or a == b
                )
                if hiatus:
                    break
                j += 1
            nuclei.append((i, j))
            i = j
        else:
            i += 1
    if len(nuclei) < 2:
        return [p]
    cuts = []
    for (_a0, a1), (b0, _b1) in zip(nuclei, nuclei[1:]):
        cons = parts[a1:b0]
        m = len(cons)
        if m == 0:
            cuts.append(b0)
        elif m == 1:
            cuts.append(a1)
        else:
            pair = (cons[-2][0][0] + cons[-1][0][0]).lower()
            cuts.append(b0 - 2 if pair in _INSEPARABLE_CLUSTERS else b0 - 1)
    res = []
    begin = 0
    for c in cuts + [len(parts)]:
        res.append("".join(u[0] for u in parts[begin:c]))
        begin = c
    return [s for s in res if s]


def postprocess(text: str) -> str:
    """Typography of the model's output: Japanese punctuation to ASCII, inverted question and exclamation marks."""
    t = text
    t = t.translate(str.maketrans({"ー": "—", "！": "!", "？": "?", "、": ",", "，": ",", "。": ".", "：": ":", "；": ";"}))
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)
    t = re.sub(r"([¿¡])\s+", r"\1", t)
    t = re.sub(r"([,;:])(?=[^\s\d,;:.!?\"')\]])", r"\1 ", t)
    t = re.sub(r"[,;:]+\s*(?=[!?])", "", t)           # "¡Lo digo,!" -> "¡Lo digo!"
    t = re.sub(r"[,;:¿¡\s]+$", "", t)
    t = re.sub(r"^[,;:\s]+", "", t)

    parts = re.findall(r"[^.!?…]*[.!?…]+|[^.!?…]+$", t)
    if len(parts) >= 1 and "".join(parts) == t:
        out = []
        for p in parts:
            out.append(_open_marks(p))
        t = "".join(out)
    t = re.sub(r"([¿¡])\1+", r"\1", t)
    return t.strip()


def _open_marks(p: str) -> str:
    s = p.lstrip()
    lead = p[: len(p) - len(s)]
    m = re.match(r"([\"'«“\-–—\s]*(?:\.\.\.|…)?\s*)(.*)$", s, re.S)
    pre, body = m.group(1), m.group(2)
    if not body:
        return p
    end = re.search(r"([!?]+)[\"'»”)\s]*$", body)
    if not end:
        return p
    closing = end.group(1)
    opening = re.match(r"[¿¡]+", body)
    if opening and not re.search(r"[¿¡]", body[opening.end():]):
        body = body[opening.end():]           # only leading marks: rebuild them to match the closing ones
    elif "¿" in body or "¡" in body:
        return p

    if len(closing) >= 2 and set(closing) == {"?", "!"}:
        ap = "¡¿"                              # one symmetric form for questions shouted: ¡¿...?!
        tail = re.search(r"[!?]+(?=[\"'»”)\s]*$)", body)
        body = body[:tail.start()] + "?!" + body[tail.end():]
    elif closing[-1] == "?" or ("?" in closing and "!" not in closing):
        ap = "¿"
    elif "!" in closing:
        ap = "¡"
    else:
        return p
    return lead + pre + ap + body


# Added to the "manga" prompt. Measured on 197 OpenMantra bubbles: these examples fixed cries read as words
# (いたっ as "there it is") and forms of address (店長 as "director").
PROMPT_NOTES = (
    "Spanish specifics:\n"
    "- Use neutral Latin American Spanish and Spanish punctuation: ¡...! and ¿...? (¡¿...?! for both). Keep \"...\" "
    "where the original trails off, and stutters like \"Q-qué\"."
)
JAPANESE_NOTES = (
    "- Interjections and cries: いたっ/痛っ = \"¡Ay!\", なっ = \"¡¿Qué?!\", えっ = \"¿Eh?\", うぅ = \"Uuh...\", "
    "ははっ = \"Ja, ja\".\n"
    "- 店長 is \"jefe\" when it is used to address someone; 先輩 is the person's name or \"senpai\"."
)


class Spanish:
    code = CODE
    name = NAME
    required_glyphs = REQUIRED_GLYPHS
    short_words = SHORT_WORDS
    prompt_notes = PROMPT_NOTES
    japanese_notes = JAPANESE_NOTES

    @staticmethod
    def postprocess(text: str) -> str:
        return postprocess(text)

    @staticmethod
    def upper(text: str) -> str:
        return text.upper()

    @staticmethod
    def syllables(word: str) -> list[str]:
        return syllables(word)


LANGUAGE = Spanish()
