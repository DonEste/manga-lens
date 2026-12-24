"""Which language a page is written in, from the text the reader found. No model: scripts first, then frequent words.

Comic pages carry few words, all in capitals and sometimes without their accents, so the evidence of a whole page is
added up and :func:`page_language` answers ``""`` when it is not clear.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable

NAMES = {
    "ja": "Japanese", "zh": "Chinese", "ko": "Korean", "en": "English", "es": "Spanish", "pt": "Portuguese",
    "fr": "French", "de": "German", "it": "Italian",
}

_KANA = re.compile(r"[\u3041-\u3096\u30a1-\u30fa\u31f0-\u31ff\uff66-\uff9d]")
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_HANGUL = re.compile(r"[\uac00-\ud7a3\u1100-\u11ff\u3130-\u318f]")
_LATIN = re.compile(r"[A-Za-z\u00c0-\u024f]")
_WORD = re.compile(r"[a-z\u00df-\u024f]+(?:'[a-z\u00df-\u024f]+)?")

# Frequent words of comic dialogue. A word that several languages share counts less for each of them.
_WORDS = {
    "en": """the you and is it to of that this what i i'm i'll don't you're it's can't we he she they my your are was
        have has do did not no yes me him her for with be will would just know got here there who why how where when
        want go let's right okay hey sorry please never all about out up get like then than been one them us our if
        so but at on in as""",
    "es": """el la los las un una que de y es no sí si qué por para con mi tu su se lo le me te en del al está estás
        estoy eres soy pero como cómo ya muy más esto esta este eso ese aquí ahora yo tú él ella usted nos hay ser
        tengo tienes tiene quiero puedo vamos bien gracias nada todo cuando dónde quién porque sin también creo hasta
        ha he fue era""",
    "pt": """o a os as um uma que de e é não sim por para com meu minha seu sua se lhe me te em do da dos das no na ao
        está estou são você vocês mas como já muito mais isso isto esse essa este aqui agora eu ele ela nós foi ser
        tenho tem quero posso vamos bem obrigado obrigada nada tudo quando onde quem porque sem também até então pra
        vai vou né uma era""",
    "fr": """le la les un une des que qui de du et est ne pas non oui pour avec mon ma ton ta son sa se lui me te en au
        aux ce cette ça c'est j'ai je tu il elle nous vous ils on mais comme plus très bien ici là suis es sont était
        fait faire veux peux dois tout rien quand où quoi pourquoi sans aussi merci moi toi d'un qu'est l'a n'est
        y sur dans""",
    "de": """der die das den dem ein eine einen und ist nicht ich du er sie es wir ihr mir dir mich dich uns mein meine
        dein sein was wer wie wo warum wenn dann aber auch noch schon nur so zu mit von für auf in im an am bei nach
        aus hat habe hast haben war bin bist sind wird kann will muss ja nein danke bitte hier jetzt mal doch sich
        dass alles nichts""",
    "it": """il lo la i gli le un uno una che di e è non sì per con mio mia tuo tua suo sua si mi ti ci vi in del della
        dei al alla nel sono sei siamo ma come già molto più questo questa quello qui ora io lui lei noi voi ho hai ha
        abbiamo essere voglio posso andiamo bene grazie niente tutto quando dove chi perché senza anche cosa cos'è
        fatto ancora era""",
}
_LETTERS = {"es": "ñ¿¡", "pt": "ãõ", "fr": "œèêëîïûù", "de": "ßäö", "it": "òì"}


def _fold(word: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", word) if not unicodedata.combining(c))


def _weights() -> dict[str, dict[str, float]]:
    """word -> {language: weight}; words are stored without accents, because lettering often drops them."""
    owners: dict[str, set[str]] = {}
    for code, words in _WORDS.items():
        for w in words.split():
            owners.setdefault(_fold(w), set()).add(code)
    return {w: {c: 1 / len(codes) ** 1.5 for c in codes} for w, codes in owners.items()}


_WEIGHTS = _weights()


def script(text: str) -> str:
    """``"ja"``, ``"zh"``, ``"ko"``, ``"latin"`` or ``""`` (numbers and signs only) for one piece of text."""
    kana, han, hangul, latin = (len(r.findall(text)) for r in (_KANA, _HAN, _HANGUL, _LATIN))
    if not kana + han + hangul + latin:
        return ""
    if latin > 3 * (kana + han + hangul):
        return "latin"
    if hangul > kana + han:
        return "ko"
    return "ja" if kana else "zh" if han else "latin"


def latin_language(texts: Iterable[str]) -> str:
    """Language of texts in the Latin alphabet, or ``""`` when the evidence is thin."""
    scores: Counter[str] = Counter()
    for text in texts:
        low = unicodedata.normalize("NFC", text).lower().replace("’", "'")
        for w in _WORD.findall(low):
            for code, weight in _WEIGHTS.get(_fold(w), {}).items():
                scores[code] += weight
        for code, letters in _LETTERS.items():
            scores[code] += 0.7 * sum(low.count(c) for c in letters)
    if not scores:
        return ""
    ranked = scores.most_common(2)
    best, top = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0
    return best if top >= 1 and top >= 1.25 * second else ""


def text_languages(texts: list[str]) -> list[str]:
    """Language of every text (``""`` = unknown). Texts in the same script on a page share one language."""
    scripts = [script(t) for t in texts]
    kinds = Counter()
    for t, s in zip(texts, scripts):
        kinds[s] += len(t)
    latin = latin_language(t for t, s in zip(texts, scripts) if s == "latin")
    # A Japanese page has bubbles written only in kanji: they are not Chinese.
    han = "ja" if kinds["ja"] else "zh"
    return [latin if s == "latin" else han if s == "zh" else s for s in scripts]


def page_language(texts: list[str]) -> str:
    """The language most of the text on the page is written in, or ``""`` when it is not clear."""
    totals: Counter[str] = Counter()
    for t, code in zip(texts, text_languages(texts)):
        totals[code] += len(t)
    return totals.most_common(1)[0][0] if totals else ""
