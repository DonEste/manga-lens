"""PP-OCRv6 adapter for text in the Latin alphabet: finds the lines of every block, then recognises each line.

Hayai reads Japanese, Chinese, Korean and English in one pass, but it was not trained on accented letters: it reads
SEÑORITA as SENORITA and CANÇÃO as CANGAO. PP-OCRv6 covers about fifty languages, nearly all of them written in the
Latin alphabet, but it recognises one line at a time, so a small detector finds the lines first.
"""
from __future__ import annotations

import json
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi

from .. import fingerprint as _fp
from .. import paths
from ..registry import BuildContext, resolve_path
from ..types import Block
from .hayai import _has_ink, crop_blocks

DET_MEAN, DET_STD = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)
LINE_HEIGHT = 48            # what the recogniser was trained on
MAX_LINE_WIDTH = 1600


@dataclass
class PpOcrOptions:
    device: str = "cuda"
    precision: str = "fp16"
    batch: int = 16
    lines_model: str = "pp-ocrv6-small-det"
    side: int = 480                # crops are scaled so that their short side is about this long to look for lines
    threshold: float = 0.3         # probability from which a pixel belongs to a line
    margin: float = 0.06


def line_boxes(prob: np.ndarray, threshold: float = 0.3) -> list[tuple[int, int, int, int]]:
    """Lines ``(x1, y1, x2, y2)`` from top to bottom in the detector's probability map.

    The map marks a shrunken core of each run of words. Runs at the same height are one line; every line is then grown
    back to the full height of its letters.
    """
    labels, n = ndi.label(prob > threshold)
    runs = []
    for i, where in enumerate(ndi.find_objects(labels), 1):
        if where is None:
            continue
        ys, xs = where
        h, w = ys.stop - ys.start, xs.stop - xs.start
        if h < 3 or w < 3 or float(prob[where][labels[where] == i].mean()) < 0.5:
            continue
        runs.append([xs.start, ys.start, xs.stop, ys.stop])
    runs.sort(key=lambda r: (r[1] + r[3]) / 2)
    lines: list[list[int]] = []
    for r in runs:
        centre = (r[1] + r[3]) / 2
        home = next((ln for ln in reversed(lines)
                     if ln[1] <= centre <= ln[3] or r[1] <= (ln[1] + ln[3]) / 2 <= r[3]), None)
        if home is None:
            lines.append(r)
        else:
            home[:] = [min(home[0], r[0]), min(home[1], r[1]), max(home[2], r[2]), max(home[3], r[3])]
    height, width = prob.shape
    out = []
    for x1, y1, x2, y2 in sorted(lines, key=lambda r: r[1] + r[3]):
        grow = 0.42 * (y2 - y1)
        out.append((max(int(x1 - 1.2 * grow), 0), max(int(y1 - grow), 0),
                    min(int(x2 + 1.2 * grow) + 1, width), min(int(y2 + grow) + 1, height)))
    return out


def join_lines(lines: list[str]) -> str:
    """One text from the lines of a bubble; a word split with a hyphen at the end of a line is joined again."""
    text = ""
    for line in (ln.strip() for ln in lines):
        if not line:
            continue
        if re.search(r"\w-$", text) and re.match(r"\w", line):
            text = text[:-1] + line
        else:
            text = f"{text} {line}" if text else line
    return re.sub(r"\s+", " ", text).strip()


def restore_opening_marks(text: str) -> str:
    """The recogniser has no "¡" and writes a similar character ("iESPERA!"): put the mark back."""
    text = re.sub(r"(?:(?<=^)|(?<=[\s\"'¿(]))[i1l!|](?=¿?[A-ZÁÉÍÓÚÑ][^!]*!)", "¡", text)
    return re.sub(r"^¿?[i!]¿", "¡¿", text)


class PpOcrReader:
    def __init__(self, line_model, text_model, options: PpOcrOptions | None = None, model_id: str = "",
                 installed: Callable[[], bool] = lambda: True):
        self.options = options or PpOcrOptions()
        self.line_model, self.text_model, self.model_id = line_model, text_model, model_id
        self.installed = installed          # whether the model files are on disk
        self._det = self._rec = None
        self.timings: dict[str, float] = {}

    @property
    def fingerprint(self) -> str:
        return _fp.fingerprint((self.model_id, self.options), sys.modules[__name__])

    def load(self) -> None:
        if self._rec is not None:
            return
        paths.force_offline()
        import torch
        from transformers import PPOCRV6SmallDetForObjectDetection, PPOCRV6SmallRecForTextRecognition

        det, rec = Path(resolve_path(self.line_model)), Path(resolve_path(self.text_model))
        half = self.options.precision == "fp16" and self.options.device.startswith("cuda")
        self._dtype = torch.float16 if half else torch.float32

        def ready(cls, folder):
            model = cls.from_pretrained(folder, local_files_only=True, dtype=torch.float32)
            return model.eval().to(self._dtype).to(self.options.device)

        self._det = ready(PPOCRV6SmallDetForObjectDetection, det)
        self._rec = ready(PPOCRV6SmallRecForTextRecognition, rec)
        self._letters = json.loads((rec / "preprocessor_config.json").read_text(encoding="utf-8"))["character_list"]

    def close(self) -> None:
        self._det = self._rec = None
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass

    # ------------------------------------------------------------------ the two networks
    def _find_lines(self, crop: np.ndarray) -> list[tuple[int, int, int, int]]:
        import torch
        import torch.nn.functional as F
        h, w = crop.shape[:2]
        scale = min(self.options.side / min(h, w), 1280 / max(h, w))
        nh, nw = (max(32, round(v * scale / 32) * 32) for v in (h, w))
        x = torch.from_numpy(crop).to(self.options.device).permute(2, 0, 1)[None].float() / 255
        x = F.interpolate(x, size=(nh, nw), mode="bilinear", align_corners=False, antialias=True)
        mean, std = (torch.tensor(v, device=x.device).view(1, 3, 1, 1) for v in (DET_MEAN, DET_STD))
        x = ((x - mean) / std).flip(1)                                   # the networks were trained on BGR images
        prob = self._det(x.to(self._dtype)).last_hidden_state.float().squeeze().cpu().numpy()
        sy, sx = h / prob.shape[0], w / prob.shape[1]
        return [(int(a * sx), int(b * sy), int(np.ceil(c * sx)), int(np.ceil(d * sy)))
                for a, b, c, d in line_boxes(prob, self.options.threshold)]

    def _read_lines(self, lines: list[np.ndarray]) -> list[str]:
        import torch
        import torch.nn.functional as F
        widths = [min(max(int(np.ceil(ln.shape[1] * LINE_HEIGHT / ln.shape[0])), 16), MAX_LINE_WIDTH) for ln in lines]
        order = sorted(range(len(lines)), key=widths.__getitem__)       # similar widths together: little padding
        out = [""] * len(lines)
        for start in range(0, len(order), self.options.batch):
            part = order[start:start + self.options.batch]
            batch = torch.zeros((len(part), 3, LINE_HEIGHT, max(320, widths[part[-1]])), device=self.options.device)
            for k, i in enumerate(part):
                x = torch.from_numpy(np.ascontiguousarray(lines[i])).to(batch.device).permute(2, 0, 1)[None].float()
                x = F.interpolate(x, size=(LINE_HEIGHT, widths[i]), mode="bilinear", align_corners=False, antialias=True)
                batch[k, :, :, :widths[i]] = (x[0] / 127.5 - 1).flip(0)
            best = self._rec(batch.to(self._dtype)).last_hidden_state.argmax(-1).cpu().numpy()
            for i, ids in zip(part, best):
                keep = np.concatenate([[True], ids[1:] != ids[:-1]]) & (ids != 0)      # CTC: drop repeats and blanks
                out[i] = "".join(self._letters[j] for j in ids[keep])
        return out

    # ------------------------------------------------------------------ Reader protocol
    def read_crops(self, crops: list[np.ndarray]) -> list[str]:
        import torch
        self.load()
        t0 = time.perf_counter()
        lines, owner = [], []
        with torch.inference_mode():
            for i, crop in enumerate(crops):
                if crop is None or crop.ndim != 3 or min(crop.shape[:2]) < 4 or not _has_ink(crop):
                    continue
                crop = np.ascontiguousarray(crop[..., :3])
                for x1, y1, x2, y2 in self._find_lines(crop) or [(0, 0, crop.shape[1], crop.shape[0])]:
                    lines.append(crop[y1:y2, x1:x2])
                    owner.append(i)
            read = self._read_lines(lines) if lines else []
        texts = [restore_opening_marks(join_lines([t for t, o in zip(read, owner) if o == i])) for i in range(len(crops))]
        self.timings = {"ocr_ms": (time.perf_counter() - t0) * 1e3, "lines": len(lines)}
        return texts

    def read(self, image: np.ndarray, blocks: list[Block]) -> list[str]:
        texts = self.read_crops(crop_blocks(image, blocks, self.options.margin))
        for b, t in zip(blocks, texts):
            b.source = t
        return texts


def create(ctx: BuildContext) -> PpOcrReader:
    options = ctx.parse_options(PpOcrOptions)
    lines = ctx.manifest.model(options.lines_model)
    return PpOcrReader(lambda: ctx.store.require(lines), ctx.model_folder(), options,
                       f"{ctx.require_model().key}+{lines.key}")
