"""Unit tests of the benchmark metrics and data helpers (no GPU, no network)."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import common


class TestMetrics(unittest.TestCase):
    def test_chrf_is_100_for_identical_and_0_for_disjoint_text(self):
        self.assertAlmostEqual(common.chrf("¡Hola, mundo!", "¡Hola, mundo!"), 100.0)
        self.assertEqual(common.chrf("aaaa", "zzzz"), 0.0)
        self.assertEqual(common.chrf("", "hola"), 0.0)

    def test_chrf_ignores_case_and_rewards_closer_text(self):
        self.assertAlmostEqual(common.chrf("HOLA", "hola"), 100.0)
        close = common.chrf("Tengo que buscar un lugar", "Tengo que buscar un sitio")
        far = common.chrf("Me gustan los globos", "Tengo que buscar un sitio")
        self.assertGreater(close, far)

    def test_edit_distance(self):
        self.assertEqual(common.edit_distance("kitten", "sitting"), 3)
        self.assertEqual(common.edit_distance("", "abc"), 3)
        self.assertEqual(common.edit_distance("同じ", "同じ"), 0)

    def test_iou(self):
        self.assertEqual(common.iou([0, 0, 10, 10], [20, 20, 5, 5]), 0.0)
        self.assertAlmostEqual(common.iou([0, 0, 10, 10], [0, 0, 10, 10]), 1.0)
        self.assertAlmostEqual(common.iou([0, 0, 10, 10], [5, 0, 10, 10]), 50 / 150)

    def test_japanese_normalisation(self):
        self.assertEqual(common.normalize_ja("ＡＢＣ　あ…！！"), "ABCあ.!")   # "..." and "…" both become "."
        self.assertEqual(common.normalize_ja("え、そう。"), "え.そう.")

    def test_parse_options(self):
        self.assertEqual(common.parse_options(["a=1", "b=x", 'c={"t": 0.2}']), {"a": 1, "b": "x", "c": {"t": 0.2}})
        self.assertEqual(common.parse_options(None), {})


class TestData(unittest.TestCase):
    def test_the_selection_and_the_spanish_references_agree(self):
        refs = common.load_spanish_references()
        self.assertEqual(len(common.SELECTION), 20)
        ids = {f"{book}_{index:02d}" for book, index in common.SELECTION}
        self.assertEqual({k.split("#")[0] for k in refs}, ids)
        self.assertTrue(all(isinstance(v, str) for v in refs.values()))

    def test_missing_reference_data_gives_a_clear_message(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"MANGA_LENS_BENCH_DATA": d}):
            with self.assertRaises(SystemExit) as e:
                common.load_reference()
            self.assertIn("fetch_pages.py", str(e.exception))
            Path(d, "reference.json").write_text(json.dumps({"pages": [{"id": "x"}]}), encoding="utf-8")
            self.assertEqual(common.load_reference(), [{"id": "x"}])


if __name__ == "__main__":
    unittest.main()
