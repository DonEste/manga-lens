"""The warm-up page decides whether the engine may call itself ready."""
from __future__ import annotations

import unittest
from unittest import mock

from manga_lens.config import PipelineSettings
from manga_lens.errors import TranslatorUnavailable, WarmUpError

from .test_pipeline import engine


class TestWarmUp(unittest.TestCase):
    def setUp(self):
        self.pipeline, _ = engine(settings=PipelineSettings(warmup=True, vram_limit_mib=0))
        self.addCleanup(self.pipeline.close)

    def test_a_broken_stage_stops_the_load_and_closes_everything(self):
        error = RuntimeError("CUDA error: no kernel image\nmore details")
        with mock.patch.object(self.pipeline.detector, "detect", side_effect=error), \
                self.assertRaises(WarmUpError) as caught:
            self.pipeline.load()
        self.assertIn("no kernel image", str(caught.exception))
        self.assertNotIn("more details", str(caught.exception))
        self.assertTrue(all(s.closed == 1 for s in self.pipeline.stages.values()))

    def test_a_translator_that_does_not_answer_yet_is_tolerated(self):
        with mock.patch.object(self.pipeline.translator, "translate", side_effect=TranslatorUnavailable("busy")), \
                self.assertLogs("manga_lens.pipeline", "WARNING"):
            self.assertIs(self.pipeline.load(), self.pipeline)


if __name__ == "__main__":
    unittest.main()
