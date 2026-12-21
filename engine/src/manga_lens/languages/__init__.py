"""Target languages. One module per language; the stages that depend on the language receive a ``Language``.

Adding a language: create ``languages/<code>.py`` with a class that satisfies :class:`Language` and a module-level
``LANGUAGE`` instance, then add the code to ``BUILTIN`` below (or call :func:`register` from your own package).
Select it with ``target_language = "<code>"`` at the top of ``config.toml``.

Optional: a ``prompt_notes`` string with rules for the "manga" prompt (punctuation, how to render common
interjections and forms of address in that language). Use :func:`prompt_notes` to read it.
"""
from __future__ import annotations

import importlib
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


def prompt_notes(language: object) -> str:
    """The language's extra rules for the "manga" prompt, or "" when it has none."""
    notes = getattr(language, "prompt_notes", "")
    return notes if isinstance(notes, str) else ""


BUILTIN: dict[str, str] = {"es": "manga_lens.languages.es:LANGUAGE"}
_registered: dict[str, Language] = {}


def register(language: Language) -> None:
    _registered[language.code] = language


def unregister(code: str) -> None:
    _registered.pop(code, None)


def get(code: str) -> Language:
    if code in _registered:
        return _registered[code]
    target = BUILTIN.get(code)
    if target is None:
        known = ", ".join(sorted(set(BUILTIN) | set(_registered)))
        raise ConfigError(f"unknown target_language {code!r}; available: {known}")
    module_name, _, attr = target.partition(":")
    language = getattr(importlib.import_module(module_name), attr)
    if not isinstance(language, Language):
        raise ConfigError(f"language module {module_name!r} does not satisfy the Language protocol")
    return language
