"""The page pipeline: detect -> read -> (translate || erase) -> restore untranslated -> typeset.

It depends only on the stage protocols of ``types.py`` and never imports an adapter, so any stage can be replaced
through ``config.toml``.

- Translating (another process, llama-server) and erasing (own thread, GPU) overlap. Erasing covers every block with
  readable text; when the translation arrives, blocks left without one get their original pixels back (erasing changes
  only the mask and its halo, so restoring those pixels is the same as never having erased them). When every block is
  translated the result equals the sequential one.
- ``cancelled()`` is polled between stages; a stage in progress is not interrupted, but the erase thread is always
  awaited before leaving, because the GPU runs one job at a time.
"""
from __future__ import annotations

import hashlib
import logging
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace

import numpy as np
from scipy import ndimage as ndi

from . import fingerprint as _fingerprint
from . import languages
from .config import PipelineSettings
from .errors import StageError, TranslatorUnavailable, WarmUpError
from .languages import Language, detect
from .languages.es import LANGUAGE as SPANISH
from .types import Block, Cancelled, Context, Detector, Eraser, Reader, Translator, Typesetter

log = logging.getLogger("manga_lens.pipeline")


class Pipeline:
    def __init__(self, detector: Detector, reader: Reader, translator: Translator, eraser: Eraser,
                 typesetter: Typesetter, settings: PipelineSettings | None = None,
                 language: Language = SPANISH) -> None:
        self.settings = settings or PipelineSettings()
        self.detector, self.reader, self.translator = detector, reader, translator
        self.eraser, self.typesetter = eraser, typesetter
        self.language = language                     # the target of requests that name none
        self.version = "unloaded"
        self.timings: dict[str, float] = {}
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="erase")
        self._closed = False

    @property
    def stages(self) -> dict[str, object]:
        return {"translator": self.translator, "detector": self.detector, "reader": self.reader,
                "eraser": self.eraser, "typesetter": self.typesetter}

    # ------------------------------------------------------------------ lifecycle
    def load(self) -> Pipeline:
        """Load every stage (the translator first: its server takes the longest). Closes everything on failure."""
        try:
            self._limit_vram()
            for stage in self.stages.values():
                stage.load()
            self.version = self._compute_version()
            if self.settings.warmup:
                self._warm_up()
        except BaseException:
            self.close()
            raise
        return self

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._pool.shutdown(wait=True)
        for name, stage in reversed(list(self.stages.items())):
            try:
                stage.close()
            except Exception:
                log.error("could not close the %s stage", name)

    def _limit_vram(self) -> None:
        mib = self.settings.vram_limit_mib
        if not mib:
            return
        try:
            from .runtime.gpu import limit_vram
            limit_vram(mib)
        except ImportError:
            log.debug("torch is not installed: no VRAM cap applied")

    def _compute_version(self) -> str:
        """Changes whenever any stage's fingerprint, the pipeline settings or this file change."""
        h = hashlib.sha256()
        for name, stage in self.stages.items():
            h.update(f"{name}={stage.fingerprint}\n".encode())
        s = self.settings
        h.update(repr((s.overlap, s.halo_dilation)).encode("utf-8"))
        h.update(_fingerprint.fingerprint("pipeline", detect, sys.modules[__name__]).encode("utf-8"))
        return "ml-" + h.hexdigest()[:16]

    def _warm_up(self) -> None:
        """Process a dummy page. If that fails every real page would fail too, so the engine must not say it is ready."""
        page = np.full((1170, 830, 3), 255, np.uint8)
        page[300:420, 400:460] = 0
        try:
            self.process(page, Context(), lambda: False)
            self.translator.translate(["あ"], Context())
        except TranslatorUnavailable as e:           # its server is restarted on the next page
            log.warning("the translator did not answer during warm-up: %s", e)
        except Exception as e:
            log.debug("warm-up failed", exc_info=True)
            reason = (str(e).splitlines() or [""])[0]
            raise WarmUpError(f"the test page failed ({type(e).__name__}: {reason}). Restart the computer and try "
                              "again; if it keeps failing, run `manga-lens doctor --verify`.") from e

    # ------------------------------------------------------------------ one page
    def process(self, image: np.ndarray, context: Context,
                cancelled: Callable[[], bool]) -> tuple[np.ndarray, list[Block]]:
        times: dict[str, float] = {}
        self.timings = times
        language = languages.get(context.target) if context.target else self.language
        context = replace(context, cancelled=cancelled, target=language.code)

        def check() -> None:
            if cancelled():
                raise Cancelled("cancelled")

        check()
        with _timed(times, "detect"):
            blocks = self.detector.detect(image).blocks
        if not blocks:
            return image.copy(), blocks
        check()
        with _timed(times, "read"):
            self._read(image, blocks)
        sources = [b.source for b in blocks]
        context.source = detect.page_language(sources)
        # Text that is already in the language asked for is left as it is.
        readable = [i for i, code in enumerate(detect.text_languages(sources))
                    if sources[i].strip() and code != language.code]
        if not readable:
            return image.copy(), blocks
        check()

        clean = self._translate_and_erase(image, blocks, readable, context, times)
        check()
        with _timed(times, "restore"):
            untranslated = [i for i in readable if not blocks[i].target]
            if untranslated:
                self._restore(image, clean, blocks, untranslated, [i for i in readable if blocks[i].target])
        check()
        with _timed(times, "compose"):
            typeset = self.typesetter.compose(clean, blocks, language)
        times["overflowed"] = float(typeset.overflowed)
        times["reduced"] = float(typeset.shrunk)
        times["fonts"] = float(typeset.fonts)          # must be 1: one font family per page
        if typeset.overflowed:
            log.warning("%d block(s) did not fit their bubble and were drawn outside the usable area", typeset.overflowed)
        return typeset.image, blocks

    def _read(self, image: np.ndarray, blocks: list[Block]) -> None:
        texts = self.reader.read(image, blocks)
        if len(texts) != len(blocks):
            raise StageError(f"the reader returned {len(texts)} texts for {len(blocks)} blocks")
        for block, text in zip(blocks, texts):
            block.source = text

    def _translate_and_erase(self, image: np.ndarray, blocks: list[Block], readable: list[int],
                             context: Context, times: dict[str, float]) -> np.ndarray:
        """Erase and translate (concurrently when ``overlap``), store the targets and return the erased page."""
        mask = self.detector.text_mask(blocks, image.shape[:2], readable)
        sources = [blocks[i].source for i in readable]

        def erase():
            with _timed(times, "erase"):
                return self.eraser.erase(image, mask)

        def translate():
            with _timed(times, "translate"):
                return self.translator.translate(sources, context)

        t0 = time.perf_counter()
        if self.settings.overlap:
            future = self._pool.submit(erase)
            failure: BaseException | None = None
            translated = None
            try:
                translated = translate()
            except BaseException as e:   # always wait for the erase thread
                failure = e
            try:
                clean = future.result()
            except BaseException as e:
                failure = failure or e
            if failure is not None:
                raise failure
        else:
            translated = translate()
            clean = erase()
        times["translate_and_erase"] = (time.perf_counter() - t0) * 1e3

        if len(translated) != len(readable):
            raise StageError(f"the translator returned {len(translated)} texts for {len(readable)} sources")
        for i, text in zip(readable, translated):
            if not isinstance(text, str):
                raise StageError("the translator returned something that is not text")
            blocks[i].target = text
        return clean

    def _restore(self, original: np.ndarray, clean: np.ndarray, blocks: list[Block],
                 untranslated: list[int], translated: list[int]) -> None:
        """Give blocks without a translation their original pixels back (where erasing changed anything)."""
        height, width = original.shape[:2]
        structure = ndi.generate_binary_structure(2, 2)
        mask_without = self.detector.text_mask(blocks, (height, width), untranslated) > 0
        zone = ndi.binary_dilation(mask_without, structure=structure, iterations=self.settings.halo_dilation)
        if translated:
            zone &= ~(self.detector.text_mask(blocks, (height, width), translated) > 0)
        clean[zone] = original[zone]


@contextmanager
def _timed(times: dict[str, float], name: str):
    t0 = time.perf_counter()
    try:
        yield
    finally:
        times[name] = (time.perf_counter() - t0) * 1e3
