"""Shared data classes and the protocols every pipeline stage implements.

Images are ``np.ndarray`` uint8 RGB of shape (height, width, 3). Masks are uint8 (height, width) holding 0 or 255.
Coordinates are pixels of the original image with the origin at the top left.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

import numpy as np

from .languages import Language


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    width: int
    height: int


@dataclass
class Block:
    """One piece of text on the page. Each stage fills in its own fields."""

    box: Box                          # box of the original text
    bubble: Box | None = None         # box of the speech bubble holding it, if any
    # Bubble mask cropped to `bubble`: shape (bubble.height, bubble.width), origin (bubble.x, bubble.y).
    # Typesetters also accept full-page masks, for compatibility.
    bubble_mask: np.ndarray | None = None
    vertical: bool = True
    source: str = ""                  # recognised text
    target: str = ""                  # translation; empty means "leave the original untouched"


@dataclass
class Detection:
    blocks: list[Block]               # in manga reading order (right to left, top to bottom)
    text_mask: np.ndarray             # glyphs to erase


def _never_cancelled() -> bool:
    return False


@dataclass
class Context:
    """What a translator may use besides the texts of the current page."""

    pages: list[list[tuple[str, str]]] = field(default_factory=list)   # earlier pages, oldest first: [(source, target)]
    glossary: dict[str, str] = field(default_factory=dict)             # source term -> required rendering
    target: str = ""                  # code of the language to translate into; "" = the configured target_language
    source: str = "ja"                # code of the page's language (languages/detect.py); "" = not recognised
    # Polled by slow translators: when it returns True they stop early and raise Cancelled.
    cancelled: Callable[[], bool] = _never_cancelled


@dataclass
class TypesetResult:
    image: np.ndarray
    overflowed: int = 0               # blocks that did not fit their bubble
    shrunk: int = 0                   # blocks drawn below the minimum legible size
    fonts: int = 1                    # distinct fonts used (must stay 1 per page)


class Cancelled(Exception):
    """The request was cancelled between two stages."""


OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass
class Check:
    """One line of ``manga-lens doctor``."""

    name: str
    status: str                       # OK, WARN or FAIL
    detail: str


@runtime_checkable
class Stage(Protocol):
    """Lifecycle shared by all stages.

    Optional hooks (looked up with ``getattr``): ``diagnose() -> list[Check]`` adds lines to ``manga-lens doctor``;
    ``missing_runtime -> str | None`` names a ``[runtime.*]`` entry of models.toml that `setup` must fetch;
    ``extra_models -> tuple[str, ...]`` are models the stage uses besides the one in its ``model`` setting.

    ``fingerprint`` is a string that changes whenever the stage's output could change (model revision, settings,
    its own code). The pipeline version, and with it the cache key, is derived from the fingerprints.
    """

    @property
    def fingerprint(self) -> str: ...

    def load(self) -> None: ...

    def close(self) -> None: ...


@runtime_checkable
class Detector(Stage, Protocol):
    def detect(self, image: np.ndarray) -> Detection: ...

    def text_mask(self, blocks: list[Block], shape: tuple[int, int],
                  subset: list[int] | None = None) -> np.ndarray:
        """Mask (0/255) of the glyphs of ``blocks``, or only of the indices in ``subset``."""
        ...


@runtime_checkable
class Reader(Stage, Protocol):
    def read(self, image: np.ndarray, blocks: list[Block]) -> list[str]:
        """Recognise the text of every block and store it in ``block.source``."""
        ...


@runtime_checkable
class Translator(Stage, Protocol):
    def translate(self, texts: list[str], context: Context) -> list[str]:
        """Same length and order as ``texts``; an empty string means "leave the original"."""
        ...


@runtime_checkable
class Eraser(Stage, Protocol):
    def erase(self, image: np.ndarray, mask: np.ndarray) -> np.ndarray: ...


@runtime_checkable
class Typesetter(Stage, Protocol):
    def compose(self, clean: np.ndarray, blocks: list[Block], language: Language | None = None) -> TypesetResult:
        """Letter ``block.target`` in every block. ``language``: the target language; None = the configured one."""
        ...


STAGE_PROTOCOLS: dict[str, type] = {
    "detector": Detector, "reader": Reader, "translator": Translator, "eraser": Eraser, "typesetter": Typesetter,
}


class Engine(Protocol):
    """What the HTTP server uses. ``cancelled()`` is polled between stages; when it returns True the engine raises Cancelled."""

    version: str
    timings: dict[str, float]         # milliseconds per step of the most recent ``process`` call

    def process(self, image: np.ndarray, context: Context,
                cancelled: Callable[[], bool]) -> tuple[np.ndarray, list[Block]]: ...

    def close(self) -> None: ...
