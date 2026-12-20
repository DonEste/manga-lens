"""Shared test helpers: synthetic images and font selection that works on any machine."""
from __future__ import annotations

import os

import numpy as np

from manga_lens.errors import FontNotFoundError
from manga_lens.typesetters.config import TypesetterConfig
from manga_lens.typesetters.fonts import resolve_fonts

SPANISH_CHARS = "áéíóúüñÁÉÍÓÚÜÑ¿¡…—«»"


def real_font_available() -> bool:
    if os.environ.get("MANGA_LENS_TEST_BUILTIN_FONT") == "1":     # simulate a machine without system fonts
        return False
    try:
        resolve_fonts(TypesetterConfig())
        return True
    except FontNotFoundError:
        return False


def real_font_config() -> TypesetterConfig:
    """The default font chain when the machine has a suitable font, Pillow's bundled one otherwise."""
    return TypesetterConfig() if real_font_available() else TypesetterConfig(font="builtin")


def blank_page(width: int = 830, height: int = 1170, value: int = 255) -> np.ndarray:
    return np.full((height, width, 3), value, np.uint8)


def in_ci() -> bool:
    return bool(os.environ.get("CI"))


def join_lines(lines: list[str]) -> str:
    """Inverse of line breaking: rejoin hyphenated lines into the original text."""
    out = ""
    for i, ln in enumerate(lines):
        last = i == len(lines) - 1
        if not last and ln.endswith("-"):
            out += ln[:-1]
        else:
            out += ln + ("" if last else " ")
    return out
