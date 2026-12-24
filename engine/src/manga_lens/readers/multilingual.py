"""Reads pages in several languages: Hayai for every page, then PP-OCRv6 again for the text in the Latin alphabet.

Hayai is the best reader of vertical and stylised Japanese, and it tells which alphabet a page uses, but it drops
accents. When most of a page is in the Latin alphabet its Latin blocks are read a second time by the reader made for
them. That reader is loaded the first time it is needed, so Japanese pages cost no more memory than before; if its
models are not installed the page keeps Hayai's text.
"""
from __future__ import annotations

import logging
import sys
from collections import Counter
from dataclasses import dataclass, fields

import numpy as np

from .. import fingerprint as _fp
from ..errors import MangaLensError
from ..languages import detect
from ..registry import BuildContext
from ..types import WARN, Block, Check, Reader
from . import hayai, ppocr

log = logging.getLogger("manga_lens.readers")


@dataclass
class MultilingualOptions(hayai.ReaderOptions):
    latin_model: str = "pp-ocrv6-medium-rec"       # "" = read every language with Hayai
    lines_model: str = "pp-ocrv6-small-det"


class MultilingualReader:
    def __init__(self, main: Reader, latin: Reader | None, extra_models: tuple[str, ...] = ()):
        self.main, self.latin = main, latin
        self.extra_models = extra_models           # what `setup` downloads and `doctor` checks besides the stage's model
        self._latin_failed = False

    @property
    def fingerprint(self) -> str:
        # Whether the second reader works is part of it: pages read without it must not stay in the cache.
        parts = (self.main.fingerprint, self.latin.fingerprint if self.latin else "", self._latin_available())
        return _fp.fingerprint(parts, detect, sys.modules[__name__])

    def _latin_available(self) -> bool:
        probe = getattr(self.latin, "installed", None)
        return self.latin is not None and (probe is None or probe())

    def load(self) -> None:
        self.main.load()
        if self.latin is not None and not self._latin_available():
            log.warning("the reader for the Latin alphabet is not installed: accents will be lost in pages that are "
                        "not in Japanese. Run `manga-lens setup`.")

    def close(self) -> None:
        self.main.close()
        if self.latin is not None:
            self.latin.close()

    def diagnose(self) -> list[Check]:
        if self.latin is None or self._latin_available():
            return []
        return [Check("reader", WARN, "the reader for the Latin alphabet is not installed; run `manga-lens setup`")]

    def read(self, image: np.ndarray, blocks: list[Block]) -> list[str]:
        texts = self.main.read(image, blocks)
        again = self._latin_blocks(texts)
        if again and self._latin_available() and not self._latin_failed:
            try:
                second = self.latin.read(image, [blocks[i] for i in again])
            except (MangaLensError, OSError) as e:
                self._latin_failed = True              # do not try to load it again on every page
                log.warning("the reader for the Latin alphabet could not be used: %s", e)
                second = []
            for i, text in zip(again, second):
                texts[i] = text or texts[i]
        for block, text in zip(blocks, texts):
            block.source = text
        return texts

    @staticmethod
    def _latin_blocks(texts: list[str]) -> list[int]:
        """Blocks in the Latin alphabet, when they are most of the page (a stray "OK" in a Japanese page is not)."""
        scripts = [detect.script(t) for t in texts]
        size: Counter[str] = Counter()
        for text, kind in zip(texts, scripts):
            size["latin" if kind == "latin" else "other"] += len(text) if kind else 0
        return [i for i, s in enumerate(scripts) if s == "latin"] if size["latin"] > size["other"] else []


def create(ctx: BuildContext) -> MultilingualReader:
    o = ctx.parse_options(MultilingualOptions)
    main = hayai.HayaiReader(ctx.model_folder(), hayai.ReaderOptions(
        **{f.name: getattr(o, f.name) for f in fields(hayai.ReaderOptions)}), ctx.require_model().key)
    if not o.latin_model:
        return MultilingualReader(main, None)
    text_model, lines_model = ctx.manifest.model(o.latin_model), ctx.manifest.model(o.lines_model)
    latin = ppocr.PpOcrReader(
        lambda: ctx.store.require(lines_model), lambda: ctx.store.require(text_model),
        ppocr.PpOcrOptions(device=o.device, precision=o.precision, batch=o.batch, margin=o.margin,
                           lines_model=o.lines_model),
        f"{text_model.key}+{lines_model.key}",
        installed=lambda: all(ctx.store.find(m) is not None for m in (text_model, lines_model)))
    return MultilingualReader(main, latin, (o.latin_model, o.lines_model))
