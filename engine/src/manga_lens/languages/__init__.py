"""Target languages. The stages that depend on the language receive a ``Language``; every request can ask for another.

Adding a language: write an object that satisfies :class:`Language` (``western.py`` has a ready-made class for
languages written in the Latin alphabet, ``es.py`` is a complete example) and add its code to ``BUILTIN`` below, or
call :func:`register` from your own package. ``target_language = "<code>"`` in ``config.toml`` is the language used by
requests that name none. ``detect.py`` recognises the language a page is written in.

Optional strings with rules for the "manga" prompt, read with :func:`prompt_notes`: ``prompt_notes`` (punctuation,
register) and ``japanese_notes`` (how to render common Japanese interjections and forms of address).
"""
from __future__ import annotations

import importlib
from types import ModuleType
from typing import Protocol, runtime_checkable

from ..errors import ConfigError


@runtime_checkable
class Language(Protocol):
    code: str                       # short code used in config.toml, e.g. "es"
    name: str                       # English name used inside prompts, e.g. "Spanish"
    required_glyphs: str            # characters a typesetting font must be able to draw
    short_words: frozenset[str]     # lower-case words that should not end a line

    def postprocess(self, text: str) -> str:
        """Typography of the model's output (punctuation, quotation and inverted marks...)."""
        ...

    def upper(self, text: str) -> str:
        """Upper-casing for lettering (manga lettering is usually upper case)."""
        ...

    def syllables(self, word: str) -> list[str]:
        """Syllables of one word, used for hyphenation; ``[word]`` when it cannot be split."""
        ...


def prompt_notes(language: object, source: str = "ja") -> str:
    """The language's extra rules for the "manga" prompt when translating from ``source``, or "" when it has none."""
    names = ("prompt_notes", "japanese_notes") if source == "ja" else ("prompt_notes",)
    notes = (getattr(language, name, "") for name in names)
    return "\n".join(n for n in notes if isinstance(n, str) and n)


BUILTIN: dict[str, str] = {
    "de": "manga_lens.languages.western:GERMAN",
    "en": "manga_lens.languages.western:ENGLISH",
    "es": "manga_lens.languages.es:LANGUAGE",
    "fr": "manga_lens.languages.western:FRENCH",
    "it": "manga_lens.languages.western:ITALIAN",
    "pt": "manga_lens.languages.western:PORTUGUESE",
}
_registered: dict[str, Language] = {}


def register(language: Language) -> None:
    _registered[language.code] = language


def unregister(code: str) -> None:
    _registered.pop(code, None)


def available() -> list[str]:
    """Codes that can be asked for, sorted."""
    return sorted(set(BUILTIN) | set(_registered))


def get(code: str) -> Language:
    if code in _registered:
        return _registered[code]
    target = BUILTIN.get(code)
    if target is None:
        raise ConfigError(f"unknown target_language {code!r}; available: {', '.join(available())}")
    module_name, _, attr = target.partition(":")
    language = getattr(importlib.import_module(module_name), attr)
    if not isinstance(language, Language):
        raise ConfigError(f"language module {module_name!r} does not satisfy the Language protocol")
    return language


def modules(language: Language) -> list[ModuleType]:
    """Source modules that shape the output in any language (for fingerprints): the built-in ones and ``language``'s."""
    names = {target.partition(":")[0] for target in BUILTIN.values()} | {type(language).__module__, f"{__name__}.detect"}
    return [importlib.import_module(name) for name in sorted(names)]
