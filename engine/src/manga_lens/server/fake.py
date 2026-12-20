"""Engine stand-in for the extension's tests: draws a red frame and returns one fixed block, after a delay."""
from __future__ import annotations

import time

from ..types import Block, Box, Cancelled


class FakeEngine:
    version = "fake-1"

    def __init__(self, delay: float = 0.0):
        self.delay = delay
        self.timings: dict[str, float] = {}

    def close(self) -> None:
        pass

    def process(self, image, context, cancelled):
        end = time.monotonic() + self.delay
        while time.monotonic() < end:
            if cancelled():
                raise Cancelled("cancelled")
            time.sleep(min(0.02, max(0.0, end - time.monotonic())))
        out = image.copy()
        g = max(1, min(6, min(out.shape[:2]) // 10))
        out[:g, :], out[-g:, :], out[:, :g], out[:, -g:] = (255, 0, 0), (255, 0, 0), (255, 0, 0), (255, 0, 0)
        height, width = out.shape[:2]
        return out, [Block(Box(0, 0, width, height), source="テスト", target="Prueba")]
