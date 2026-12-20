"""The evaluation tool's metrics (pure functions; no models)."""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("evaluate_tool", Path(__file__).resolve().parent.parent / "tools" / "evaluate.py")
ev = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ev)


class TestMetrics(unittest.TestCase):
    def test_iou(self):
        self.assertEqual(ev.iou([0, 0, 10, 10], [0, 0, 10, 10]), 1.0)
        self.assertEqual(ev.iou([0, 0, 10, 10], [20, 20, 5, 5]), 0.0)
        self.assertAlmostEqual(ev.iou([0, 0, 10, 10], [5, 0, 10, 10]), 50 / 150)

    def test_edit_distance(self):
        self.assertEqual(ev.edit_distance("abc", "abc"), 0)
        self.assertEqual(ev.edit_distance("abc", "axc"), 1)
        self.assertEqual(ev.edit_distance("", "abc"), 3)

    def test_matching_is_one_to_one(self):
        ref = [{"box": [0, 0, 10, 10]}, {"box": [100, 0, 10, 10]}]
        found = [{"box": [1, 0, 10, 10]}, {"box": [0, 1, 10, 10]}]
        self.assertEqual(len(ev.match_blocks(ref, found)), 1)

    def test_page_score_and_summary(self):
        ref = [{"box": [0, 0, 10, 10], "source": "こんにちは"}, {"box": [50, 50, 10, 10], "source": "さよなら"}]
        found = [{"box": [0, 0, 10, 10], "source": "こんにちわ", "target": "Hola"},
                 {"box": [200, 200, 10, 10], "source": "x", "target": ""}]
        s = ev.score_page(ref, found)
        self.assertEqual((s["matched"], s["char_errors"], s["chars"], s["translated"]), (1, 1, 5, 1))
        summary = ev.summarise({"p": {**s, "seconds": 2.0}})
        self.assertAlmostEqual(summary["recall"], 0.5)
        self.assertAlmostEqual(summary["precision"], 0.5)
        self.assertAlmostEqual(summary["cer"], 0.2)

    def test_compare_prints_a_table(self):
        with tempfile.TemporaryDirectory() as d:
            rep = {"summary": {"recall": 1.0}, "pages": {"p": {"blocks": [{"target": "a"}]}}}
            other = {"summary": {"recall": 0.5}, "pages": {"p": {"blocks": [{"target": "b"}]}}}
            for name, r in (("a.json", rep), ("b.json", other)):
                (Path(d) / name).write_text(json.dumps(r))
            self.assertEqual(ev.compare(str(Path(d) / "a.json"), str(Path(d) / "b.json")), 0)


if __name__ == "__main__":
    unittest.main()
