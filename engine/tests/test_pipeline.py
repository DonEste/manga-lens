"""Pipeline orchestration with fake stages: ordering, overlap, restore, cancellation, versioning, closing."""
from __future__ import annotations

import threading
import time
import unittest

import numpy as np
from scipy import ndimage as ndi

from manga_lens.config import PipelineSettings
from manga_lens.detectors.glyphs import build_text_mask
from manga_lens.pipeline import Pipeline
from manga_lens.types import Block, Box, Cancelled, Context, Detection, TypesetResult

H, W = 120, 200


def fake_blocks(n=3):
    return [Block(box=Box(10 + 60 * k, 20, 40, 50)) for k in range(n)]


class Stage:
    fingerprint = "fp"

    def __init__(self):
        self.loaded = 0
        self.closed = 0

    def load(self):
        self.loaded += 1

    def close(self):
        self.closed += 1


class Detector(Stage):
    def __init__(self, n=3, events=None):
        super().__init__()
        self.n, self.ev = n, events if events is not None else []

    def detect(self, image):
        self.ev.append("detect")
        b = fake_blocks(self.n)
        return Detection(b, self.text_mask(b, image.shape[:2]))

    def text_mask(self, blocks, shape, subset=None):
        return build_text_mask(blocks, shape, subset, 0)


class Reader(Stage):
    def __init__(self, texts, events):
        super().__init__()
        self.texts, self.ev = texts, events

    def read(self, image, blocks):
        self.ev.append("read")
        for b, t in zip(blocks, self.texts):
            b.source = t
        return list(self.texts)


class Translator(Stage):
    def __init__(self, translation, events, delay=0.0, wait=None):
        super().__init__()
        self.tr, self.ev, self.delay, self.wait = translation, events, delay, wait
        self.received = None

    def translate(self, texts, context):
        self.ev.append("translate")
        self.received = (list(texts), context)
        if self.wait:
            self.wait.wait(5)
        time.sleep(self.delay)
        return [self.tr.get(t, "") for t in texts]


class Eraser(Stage):
    def __init__(self, events, delay=0.0, threads=None):
        super().__init__()
        self.ev, self.delay, self.threads = events, delay, threads

    def erase(self, image, mask):
        self.ev.append("erase")
        if self.threads is not None:
            self.threads.append(threading.current_thread().name)
        time.sleep(self.delay)
        out = image.copy()
        out[mask > 0] = 255
        return out


class Typesetter(Stage):
    def __init__(self, events):
        super().__init__()
        self.ev, self.seen = events, None
        self.result = None

    def compose(self, clean, blocks, language=None):
        self.ev.append("compose")
        self.language = language
        self.seen = (clean.copy(), [b.target for b in blocks])
        return self.result or TypesetResult(clean.copy())


def image():
    im = np.full((H, W, 3), 200, np.uint8)
    for k in range(3):
        im[20:70, 10 + 60 * k:50 + 60 * k] = 30
    return im


def engine(texts=("あ", "い", "う"), translation=None, settings=None, n=3, delay_t=0.0, delay_b=0.0, wait=None, threads=None):
    ev: list[str] = []
    m = Pipeline(Detector(n, ev), Reader(list(texts), ev), Translator(translation or {"あ": "A", "い": "B", "う": "C"}, ev, delay_t, wait),
                 Eraser(ev, delay_b, threads), Typesetter(ev), settings or PipelineSettings(warmup=False))
    m.version = m._compute_version()
    return m, ev


def no_overlap():
    return PipelineSettings(overlap=False, warmup=False)


class TestPipeline(unittest.TestCase):
    def test_stages_run_in_order(self):
        m, ev = engine(settings=no_overlap())
        out, bl = m.process(image(), Context(), lambda: False)
        self.assertEqual(ev, ["detect", "read", "translate", "erase", "compose"])
        self.assertEqual([b.target for b in bl], ["A", "B", "C"])
        self.assertEqual(out.shape, (H, W, 3))

    def test_overlapped_and_sequential_runs_give_the_same_result(self):
        r = {}
        for overlap in (True, False):
            m, _ = engine(translation={"あ": "A", "い": "", "う": "C"}, settings=PipelineSettings(overlap=overlap, warmup=False))
            m.process(image(), Context(), lambda: False)
            r[overlap] = m.typesetter.seen[0]
        self.assertTrue(np.array_equal(r[True], r[False]))

    def test_erasing_runs_in_its_own_thread_alongside_translating(self):
        threads = []
        m, ev = engine(delay_t=0.3, delay_b=0.3, threads=threads)
        t = time.perf_counter()
        m.process(image(), Context(), lambda: False)
        dt = time.perf_counter() - t
        self.assertLess(dt, 0.55)
        self.assertNotEqual(threads[0], threading.current_thread().name)
        m.close()

    def test_without_a_translation_the_original_is_kept(self):
        m, _ = engine(translation={"あ": "A", "い": "", "う": "C"})
        orig = image()
        m.process(orig, Context(), lambda: False)
        clean, target = m.typesetter.seen
        self.assertEqual(target, ["A", "", "C"])
        self.assertTrue(np.array_equal(clean[20:70, 70:110], orig[20:70, 70:110]))
        self.assertTrue((clean[20:70, 10:50] == 255).all())
        self.assertTrue((clean[20:70, 130:170] == 255).all())

    def test_blocks_without_readable_text_are_not_erased(self):
        m, ev = engine(texts=("あ", "", "う"))
        orig = image()
        m.process(orig, Context(), lambda: False)
        clean, target = m.typesetter.seen
        self.assertEqual(target[1], "")
        self.assertTrue(np.array_equal(clean[20:70, 70:110], orig[20:70, 70:110]))
        self.assertEqual(m.translator.received[0], ["あ", "う"])

    def test_no_blocks_returns_a_copy(self):
        m, ev = engine(n=0)
        orig = image()
        out, bl = m.process(orig, Context(), lambda: False)
        self.assertEqual(bl, [])
        self.assertTrue(np.array_equal(out, orig))
        self.assertIsNot(out, orig)
        self.assertEqual(ev, ["detect"])

    def test_cancellation_between_stages(self):
        for cut_at in ("detect", "read", "erase", "compose"):
            with self.subTest(cut_at=cut_at):
                m, ev = engine()
                needed = {cut_at} if cut_at in ("detect", "read") else {"erase", "translate"}
                with self.assertRaises(Cancelled):
                    m.process(image(), Context(), lambda needed=needed, ev=ev: needed <= set(ev))
                self.assertNotIn("compose", ev)
                m.close()

    def test_cancelled_before_start(self):
        m, ev = engine()
        with self.assertRaises(Cancelled):
            m.process(image(), Context(), lambda: True)
        self.assertEqual(ev, [])

    def test_cancelling_waits_for_the_erasing_thread(self):
        m, ev = engine(delay_b=0.2)
        status = {"n": 0}

        def cancelled():
            status["n"] += 1
            return "translate" in ev
        with self.assertRaises(Cancelled):
            m.process(image(), Context(), cancelled)
        self.assertIn("erase", ev)
        m.close()

    def test_context_and_glossary_reach_the_translator_unchanged(self):
        ctx = Context(pages=[[("あ", "x")]], glossary={"あ": "Aa"})
        m, _ = engine()
        m.process(image(), ctx, lambda: False)
        self.assertEqual(m.translator.received[1].pages, ctx.pages)
        self.assertEqual(m.translator.received[1].glossary, {"あ": "Aa"})

    def test_the_source_language_is_detected_and_the_target_reaches_translator_and_typesetter(self):
        m, _ = engine()
        m.process(image(), Context(target="de"), lambda: False)
        context = m.translator.received[1]
        self.assertEqual((context.source, context.target), ("ja", "de"))
        self.assertEqual(m.typesetter.language.code, "de")
        m.process(image(), Context(), lambda: False)              # none asked for: the configured one
        self.assertEqual((m.translator.received[1].target, m.typesetter.language.code), ("es", "es"))

    def test_a_page_already_in_the_target_language_is_left_alone(self):
        texts = ("¿Dónde está el jefe?", "No lo sé, pero ya viene.", "¡Vamos!")
        m, ev = engine(texts)
        out, _ = m.process(image(), Context(target="es"), lambda: False)
        self.assertTrue(np.array_equal(out, image()))
        self.assertNotIn("translate", ev)
        m.process(image(), Context(target="de"), lambda: False)
        self.assertEqual(m.translator.received[0], list(texts))
        self.assertEqual(m.translator.received[1].source, "es")

    def test_only_the_foreign_text_of_a_mixed_page_is_translated(self):
        m, _ = engine(("Where is the boss?", "I don't know, but he is coming.", "立入禁止"))
        m.process(image(), Context(target="en"), lambda: False)
        self.assertEqual(m.translator.received[0], ["立入禁止"])

    def test_version_depends_on_stage_fingerprints_and_settings(self):
        a, _ = engine()
        b, _ = engine()
        c, _ = engine(settings=PipelineSettings(overlap=False, warmup=False))
        d, _ = engine()
        d.detector.fingerprint = "other"
        d.version = d._compute_version()
        self.assertEqual(a.version, b.version)
        self.assertNotEqual(a.version, c.version)
        self.assertNotEqual(a.version, d.version)

    def test_warmup_setting_does_not_change_the_version(self):
        a, _ = engine(settings=PipelineSettings(warmup=True))
        b, _ = engine(settings=PipelineSettings(warmup=False))
        self.assertEqual(a.version, b.version)

    def test_load_loads_every_stage_and_warms_up(self):
        m, ev = engine(settings=PipelineSettings(warmup=True))
        m.load()
        self.assertTrue(all(s.loaded == 1 for s in m.stages.values()))
        self.assertIn("detect", ev)
        m.close()

    def test_failed_load_closes_the_stages(self):
        m, _ = engine()
        m.reader.load = lambda: (_ for _ in ()).throw(RuntimeError("no weights"))
        with self.assertRaises(RuntimeError):
            m.load()
        self.assertTrue(all(s.closed == 1 for s in m.stages.values()))

    def test_close_closes_every_stage_once(self):
        m, _ = engine()
        m.close()
        m.close()
        self.assertTrue(all(s.closed == 1 for s in m.stages.values()))

    def test_a_translation_error_propagates_after_erasing_finishes(self):
        m, ev = engine(delay_b=0.1)

        def broken(texts, ctx):
            ev.append("translate")
            raise RuntimeError("x")
        m.translator.translate = broken
        with self.assertRaises(RuntimeError):
            m.process(image(), Context(), lambda: False)
        self.assertIn("erase", ev)
        m.close()

    def test_overflowed_blocks_are_recorded(self):
        m, _ = engine()
        m.typesetter.result = TypesetResult(np.zeros((H, W, 3), np.uint8), overflowed=1, shrunk=2)
        m.process(image(), Context(), lambda: False)
        self.assertEqual((m.timings["overflowed"], m.timings["reduced"]), (1.0, 2.0))


class TestCroppedBubbleMask(unittest.TestCase):
    def test_the_text_mask_respects_the_page_edge_with_a_cropped_bubble_mask(self):

        yy, xx = np.mgrid[0:60, 0:80]
        ellipse = ((((xx - 39.5) / 40) ** 2 + ((yy - 29.5) / 30) ** 2) <= 1).astype(np.uint8) * 255
        b = Block(box=Box(60, 50, 40, 20), bubble=Box(40, 30, 80, 60), bubble_mask=ellipse)
        m0 = build_text_mask([b], (140, 200), dilation=0) > 0
        m3 = build_text_mask([b], (140, 200), dilation=3) > 0
        full = np.zeros((140, 200), bool)
        full[30:90, 40:120] = ellipse > 0
        edge = full ^ ndi.binary_erosion(full)
        self.assertEqual(int(((m3 & ~m0) & edge).sum()), 0)
        self.assertTrue((m3 >= m0).all())


if __name__ == "__main__":
    unittest.main()


class TestStageContracts(unittest.TestCase):
    def pipeline(self, reader_texts=("あ", "い", "う"), translation=None, **kw):
        ev = []
        self.translator = Translator(translation or {"あ": "A", "い": "B", "う": "C"}, ev)
        return Pipeline(Detector(3, ev), Reader(list(reader_texts), ev), self.translator, Eraser(ev), Typesetter(ev),
                        PipelineSettings(warmup=False, overlap=False, vram_limit_mib=0))

    def test_a_reader_that_returns_too_few_texts_is_an_error(self):
        from manga_lens.errors import StageError
        with self.assertRaises(StageError):
            self.pipeline(reader_texts=("あ", "い")).process(image(), Context(), lambda: False)

    def test_a_translator_that_returns_the_wrong_count_is_an_error(self):
        from manga_lens.errors import StageError
        pipeline = self.pipeline()
        pipeline.translator.translate = lambda texts, context: ["only one"]
        with self.assertRaises(StageError):
            pipeline.process(image(), Context(), lambda: False)

    def test_a_translator_that_returns_non_text_is_an_error(self):
        from manga_lens.errors import StageError
        pipeline = self.pipeline()
        pipeline.translator.translate = lambda texts, context: [None] * len(texts)
        with self.assertRaises(StageError):
            pipeline.process(image(), Context(), lambda: False)

    def test_the_translator_receives_the_cancellation_check(self):
        pipeline = self.pipeline()
        flag = {"stop": False}
        pipeline.process(image(), Context(glossary={"x": "y"}), lambda: flag["stop"])
        context = self.translator.received[1]
        self.assertEqual(context.glossary, {"x": "y"})
        self.assertFalse(context.cancelled())
        flag["stop"] = True
        self.assertTrue(context.cancelled())

    def test_timings_name_every_step(self):
        pipeline = self.pipeline()
        pipeline.process(image(), Context(), lambda: False)
        self.assertTrue({"detect", "read", "translate", "erase", "restore", "compose"} <= set(pipeline.timings))
