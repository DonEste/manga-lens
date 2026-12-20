"""Real models on a GPU: run with ``pytest --gpu`` (or MANGA_LENS_GPU_TESTS=1 with unittest). Synthetic pages only."""
from __future__ import annotations

import unittest

import numpy as np

from manga_lens.config import load_config
from manga_lens.erasers.lama import EraserOptions, LamaEraser
from manga_lens.models import ModelStore, load_manifest

from . import ENABLED


def _weights(model_key: str, name: str):
    manifest, store = load_manifest(), ModelStore()
    return store.file(manifest.model(model_key), name)


@unittest.skipUnless(ENABLED, "set MANGA_LENS_GPU_TESTS=1 (or run with pytest --gpu)")
class TestLama(unittest.TestCase):
    def test_textured_background_is_inpainted_and_outside_is_untouched(self):
        eraser = LamaEraser(_weights("lama-manga", "lama-manga.safetensors"), EraserOptions())
        eraser.load()
        self.addCleanup(eraser.close)
        rng = np.random.default_rng(0)
        base = (rng.integers(0, 2, (400, 400, 1)) * 200 + 30).astype(np.uint8).repeat(3, 2)
        im = base.copy()
        im[150:250, 180:200] = 0
        m = np.zeros((400, 400), np.uint8)
        m[145:255, 175:205] = 255
        out = eraser.erase(im, m)
        self.assertEqual(eraser.stats["lama_windows"], 1)
        outside = m == 0
        self.assertTrue((out[outside] == im[outside]).all())
        self.assertGreater(np.abs(out[m > 0].astype(int) - im[m > 0].astype(int)).mean(), 5)


@unittest.skipUnless(ENABLED, "set MANGA_LENS_GPU_TESTS=1 (or run with pytest --gpu)")
class TestDetectorSmoke(unittest.TestCase):
    def test_detects_on_a_synthetic_page_without_error(self):
        from manga_lens.factory import build_pipeline
        pipeline = build_pipeline(load_config())
        det = pipeline.detector
        det.load()
        self.addCleanup(det.close)
        page = np.full((1170, 830, 3), 255, np.uint8)
        page[200:320, 300:420] = 0
        result = det.detect(page)
        self.assertEqual(result.text_mask.shape, page.shape[:2])
        self.assertEqual(result.text_mask.dtype, np.uint8)


if __name__ == "__main__":
    unittest.main()
