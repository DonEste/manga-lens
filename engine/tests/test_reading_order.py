"""Reading order (panels right to left, top to bottom) and the CPU-only erase paths."""
from __future__ import annotations

import unittest

import numpy as np
from scipy import ndimage as ndi

from manga_lens.detectors.glyphs import build_text_mask
from manga_lens.detectors.reading_order import reading_order
from manga_lens.erasers.flat import flat_fill
from manga_lens.erasers.lama import LamaEraser
from manga_lens.types import Block, Box


class TestReadingOrder(unittest.TestCase):
    def test_panels_right_to_left_top_to_bottom(self):
        A, B, C = (0, 0, 800, 300), (400, 320, 800, 800), (0, 320, 380, 800)
        texts = [(50, 500, 100, 600), (500, 400, 560, 500), (100, 50, 160, 150), (600, 650, 660, 750)]
        self.assertEqual(reading_order(texts, [A, B, C]), [2, 1, 3, 0])

    def test_without_panels_columns_right_to_left(self):
        texts = [(10, 10, 60, 200), (300, 10, 350, 200), (150, 10, 200, 200)]
        self.assertEqual(reading_order(texts, []), [1, 2, 0])

    def test_zero_and_one_text(self):
        self.assertEqual(reading_order([], []), [])
        self.assertEqual(reading_order([(0, 0, 5, 5)], [(0, 0, 9, 9)]), [0])


class TestFlatErasing(unittest.TestCase):
    """Plain backgrounds are filled without the neural network, so no weights or torch are needed."""

    def setUp(self):
        self.eraser = LamaEraser(weights_path=None)

    def test_flat_background_without_model(self):
        im = np.full((300, 300, 3), 240, np.uint8)
        im[100:200, 100:200] = 20
        m = np.zeros((300, 300), np.uint8)
        m[95:205, 95:205] = 255
        out = self.eraser.erase(im, m)
        self.assertEqual(self.eraser.stats["lama_windows"], 0)
        self.assertLessEqual(np.abs(out.astype(int) - 240).max(), 1)

    def test_smooth_gradient_without_model(self):
        gx = np.tile(np.linspace(200, 250, 300, dtype=np.float32), (300, 1))
        im = np.stack([gx] * 3, -1).astype(np.uint8)
        ref = im.copy()
        im[120:180, 120:180] = 10
        m = np.zeros((300, 300), np.uint8)
        m[115:185, 115:185] = 255
        out = self.eraser.erase(im, m)
        self.assertEqual(self.eraser.stats["lama_windows"], 0)
        self.assertLessEqual(np.abs(out.astype(int) - ref.astype(int)).max(), 4)

    def test_empty_mask_returns_copy(self):
        im = np.full((50, 60, 3), 99, np.uint8)
        out = self.eraser.erase(im, np.zeros(im.shape[:2], np.uint8))
        self.assertTrue((out == im).all())
        self.assertIsNot(out, im)

    def test_textured_background_needs_the_model(self):
        rng = np.random.default_rng(0)
        im = (rng.integers(0, 2, (400, 400, 1)) * 200 + 30).astype(np.uint8).repeat(3, 2)
        m = np.zeros((400, 400), np.uint8)
        m[145:255, 175:205] = 255
        self.assertEqual(len(self.eraser._windows([(175, 145, 205, 255)], 400, 400)), 1)
        self.assertIsNone(flat_fill(
            im[100:300, 120:260], (m > 0)[100:300, 120:260], np.zeros((200, 140), bool)))


class TestTextMask(unittest.TestCase):
    def test_dilation_never_reaches_the_bubble_edge(self):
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

    def test_subset_selects_blocks(self):
        blocks = [Block(box=Box(10, 10, 20, 20)), Block(box=Box(100, 10, 20, 20))]
        full = build_text_mask(blocks, (60, 160), dilation=0) > 0
        only = build_text_mask(blocks, (60, 160), [1], 0) > 0
        self.assertTrue(only.sum() < full.sum() and (only <= full).all())
        self.assertEqual(int(build_text_mask(blocks, (60, 160), [], 0).sum()), 0)


if __name__ == "__main__":
    unittest.main()
