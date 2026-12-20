"""RF-DETR Seg detector: finds text, onomatopoeia, bubbles and panels, then refines glyph masks."""
from __future__ import annotations

import math
import sys
import time
from dataclasses import dataclass, field

import numpy as np

from .. import fingerprint as _fp
from .. import paths
from ..registry import BuildContext, resolve_path
from ..types import Block, Box, Detection
from . import geometry, glyphs
from . import reading_order as _ro
from .geometry import area, intersection, iou, nested
from .glyphs import RawDetection, build_text_mask, crop_to, mask_inter, refine_glyphs
from .reading_order import reading_order

CLASSES = ("text", "onomatopoeia", "bubble", "panel")


THRESHOLDS = {"text": 0.25, "onomatopoeia": 0.4, "bubble": 0.4, "panel": 0.4}


RESOLUTION = 1920


NUM_SELECT = 160


MEAN = (0.485, 0.456, 0.406)


STD = (0.229, 0.224, 0.225)


@dataclass
class VisionBlock(Block):
    glyphs: np.ndarray | None = None
    glyph_xy: tuple[int, int] = (0, 0)
    score: float = 0.0
    onomatopoeia: bool = False


@dataclass
class DetectorOptions:
    device: str = "cuda"
    precision: str = "fp16"            # fp16 only takes effect on CUDA
    include_onomatopoeia: bool = False
    dilation: int = 2                  # px added around glyphs in the erase mask
    thresholds: dict = field(default_factory=dict)   # per-class score overrides, e.g. {"text": 0.3}


class RfdetrDetector:
    def __init__(self, weights_path, options: DetectorOptions | None = None, model_id: str = ""):
        self.options = options or DetectorOptions()
        self.weights_path = weights_path
        self.model_id = model_id
        self.device = self.options.device
        self.include_onomatopoeia = self.options.include_onomatopoeia
        self.thresholds = {**THRESHOLDS, **self.options.thresholds}
        self.half_precision = self.options.precision == "fp16"
        self.dilation = self.options.dilation
        self._net = None
        self.timings: dict[str, float] = {}

    @property
    def fingerprint(self) -> str:
        return _fp.fingerprint((self.model_id, self.options), geometry, glyphs, _ro, sys.modules[__name__])

    def load(self) -> None:
        if self._net is not None:
            return
        paths.force_offline()
        import torch
        from rfdetr import RFDETRSeg2XLarge
        from safetensors.torch import load_file
        m = RFDETRSeg2XLarge(pretrain_weights=None, num_classes=4, resolution=RESOLUTION,
                             positional_encoding_size=RESOLUTION // 12, num_select=NUM_SELECT, device="cpu")
        net = m.model.model
        r = net.load_state_dict(load_file(str(resolve_path(self.weights_path))), strict=False)
        extra = [k for k in r.missing_keys if k != "_kp_active_mask"]
        if extra or r.unexpected_keys:
            raise RuntimeError(f"detector weights do not match the architecture: missing {extra[:5]}, "
                               f"unexpected {r.unexpected_keys[:5]}")
        net.eval()
        use_half = self.half_precision and self.device.startswith("cuda")
        if use_half:
            net.half()
        self._dtype = torch.float16 if use_half else torch.float32
        self._net = net.to(self.device)
        del m

    def close(self) -> None:
        self._net = None
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass

    def _forward(self, tile: np.ndarray) -> list[RawDetection]:
        import torch
        import torch.nn.functional as F
        dev = self.device
        h, w = tile.shape[:2]
        sq = max(h, w)
        sc = RESOLUTION / sq
        nh, nw = max(1, round(h * sc)), max(1, round(w * sc))
        with torch.inference_mode():
            t = torch.from_numpy(np.ascontiguousarray(tile)).to(dev).permute(2, 0, 1)[None].float()
            if sc < 1:
                t = F.interpolate(t, size=(nh, nw), mode="area")
            elif (nh, nw) != (h, w):
                t = F.interpolate(t, size=(nh, nw), mode="bilinear", align_corners=False)
            t = t.round().clamp(0, 255)
            canvas = torch.full((1, 3, RESOLUTION, RESOLUTION), 255.0, device=dev)
            canvas[:, :, :nh, :nw] = t
            mean = torch.tensor(MEAN, device=dev).view(1, 3, 1, 1)
            std = torch.tensor(STD, device=dev).view(1, 3, 1, 1)
            x = ((canvas / 255.0 - mean) / std).to(self._dtype)
            out = self._net(x)
            if isinstance(out, tuple):
                out = {"pred_boxes": out[0], "pred_logits": out[1], "pred_masks": out[2]}
            logits = out["pred_logits"][0].float()
            boxes = out["pred_boxes"][0].float()
            masks = out["pred_masks"][0]
            prob = logits.sigmoid()
            top = prob.flatten().topk(min(NUM_SELECT, prob.numel()))
            idx = top.indices.cpu().numpy()
            sco = top.values.cpu().numpy()
            by_query: dict[int, tuple[int, float]] = {}
            for i, s in zip(idx, sco):
                q, c = int(i // prob.shape[1]), int(i % prob.shape[1])
                if c >= 4:
                    continue
                if s <= self.thresholds[CLASSES[c]]:
                    continue
                cur = by_query.get(q)
                if cur is None or (c == 0 and cur[0] != 0) or (cur[0] != 0 and s > cur[1]):
                    by_query[q] = (c, float(s))
            dets: list[RawDetection] = []
            bx = boxes.cpu().numpy()
            for q, (c, s) in by_query.items():
                cx, cy, bw, bh = bx[q] * sq
                box = (float(cx - bw / 2), float(cy - bh / 2), float(cx + bw / 2), float(cy + bh / 2))
                lab = CLASSES[c]
                if lab == "onomatopoeia" and not self.include_onomatopoeia:
                    continue
                d = RawDetection(lab, s, box, onomatopoeia=(lab == "onomatopoeia"))
                if lab != "panel":
                    ix0, iy0 = max(int(math.floor(box[0])), 0), max(int(math.floor(box[1])), 0)
                    ix1, iy1 = min(int(math.ceil(box[2])), w), min(int(math.ceil(box[3])), h)
                    if ix1 <= ix0 or iy1 <= iy0:
                        continue
                    xs = (torch.arange(ix0, ix1, device=dev, dtype=torch.float32) + 0.5) / sq * 2 - 1
                    ys = (torch.arange(iy0, iy1, device=dev, dtype=torch.float32) + 0.5) / sq * 2 - 1
                    grid = torch.stack(torch.meshgrid(ys, xs, indexing="ij")[::-1], dim=-1)[None]
                    mk = F.grid_sample(masks[q][None, None].float(), grid, mode="bilinear",
                                       padding_mode="border", align_corners=False)[0, 0] > 0
                    d.mx, d.my, d.mask = ix0, iy0, mk.cpu().numpy()
                dets.append(d)
        return dets


    @staticmethod
    def _tiles(h: int, w: int):
        short, long_ = min(h, w), max(h, w)
        if long_ <= 2.2 * short:
            return [(0, 0, w, h, 0, 0, w, h)]
        vertical = h >= w
        tl = int(round(1.6 * short))
        overlap_px = max(300, int(0.2 * tl))
        step = tl - overlap_px
        starts = list(range(0, max(long_ - tl, 0) + 1, step))
        if starts[-1] + tl < long_:
            starts.append(long_ - tl)
        tiles = []
        for i, s in enumerate(starts):
            e = min(s + tl, long_)
            lo = 0 if i == 0 else (starts[i - 1] + tl + s) // 2
            hi = long_ if i == len(starts) - 1 else (e + starts[i + 1]) // 2
            if vertical:
                tiles.append((0, s, w, e, 0, lo, w, hi))
            else:
                tiles.append((s, 0, e, h, lo, 0, hi, h))
        return tiles


    @staticmethod
    def _suppress(dets: list[RawDetection]) -> list[RawDetection]:
        order = sorted(range(len(dets)), key=lambda i: -dets[i].score)
        keep: list[int] = []
        for i in order:
            c = dets[i]
            dup = False
            for k in keep:
                kd = dets[k]
                if kd.label != c.label:
                    continue
                if iou(kd.box, c.box) >= 0.5 or (c.label == "text" and nested(kd.box, c.box) >= 0.8):
                    dup = True
                    break
            if not dup:
                keep.append(i)
        return [dets[i] for i in sorted(keep)]


    def detect(self, image: np.ndarray) -> Detection:
        self.load()
        H, W = image.shape[:2]
        t0 = time.perf_counter()
        all_dets: list[RawDetection] = []
        for (x0, y0, x1, y1, lx0, ly0, lx1, ly1) in self._tiles(H, W):
            for d in self._forward(image[y0:y1, x0:x1]):
                bx = (d.box[0] + x0, d.box[1] + y0, d.box[2] + x0, d.box[3] + y0)
                cx, cy = (bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2
                if not (lx0 <= cx < lx1 and ly0 <= cy < ly1):
                    continue
                d.box = bx
                d.mx += x0
                d.my += y0
                all_dets.append(d)
        all_dets = self._suppress(all_dets)
        t1 = time.perf_counter()
        gray = (image[..., 0] * 0.299 + image[..., 1] * 0.587 + image[..., 2] * 0.114).astype(np.float32)
        texts = [self._refine(gray, d) for d in all_dets if d.label in ("text", "onomatopoeia")]
        texts = [d for d in texts if d.mask is not None and d.mask.any()]
        bubbles = [d for d in all_dets if d.label == "bubble" and d.mask is not None]
        panels = [d for d in all_dets if d.label == "panel"]
        t2 = time.perf_counter()
        blocks = self._assemble(image, texts, bubbles, panels)
        t3 = time.perf_counter()
        self.timings = {"net_ms": (t1 - t0) * 1e3, "glyphs_ms": (t2 - t1) * 1e3, "layout_ms": (t3 - t2) * 1e3}
        return Detection(blocks=blocks, text_mask=self.text_mask(blocks, (H, W)))

    def _refine(self, gray, d):
        try:
            return refine_glyphs(gray, d)
        except Exception:
            return d

    def _assemble(self, image, texts, bubbles, panels) -> list[VisionBlock]:
        H, W = image.shape[:2]

        assigned = []
        for t in texts:
            tot = int(t.mask.sum())
            best, bs = None, 0.5 - 1e-9
            for gi, g in enumerate(bubbles):
                if intersection(t.box, g.box) <= 0:
                    continue
                s = mask_inter(t, g.mask, g.mx, g.my) / max(tot, 1)
                if s >= 0.5 and (best is None or s > bs or (s == bs and area(g.box) < area(bubbles[best].box))):
                    best, bs = gi, s
            assigned.append(best)
        order = reading_order([t.box for t in texts], [p.box for p in panels])
        page_cache: dict[int, np.ndarray] = {}
        out: list[VisionBlock] = []
        for i in order:
            t, gi = texts[i], assigned[i]
            x1, y1, x2, y2 = t.box
            cx1, cy1 = max(int(math.floor(x1)), 0), max(int(math.floor(y1)), 0)
            cx2, cy2 = min(int(math.ceil(x2)), W), min(int(math.ceil(y2)), H)
            box = Box(cx1, cy1, max(cx2 - cx1, 1), max(cy2 - cy1, 1))
            gx1, gy1 = t.mx, t.my
            gw, gh = t.mask.shape[1], t.mask.shape[0]
            vertical = True if abs(gh - gw) < 0.1 * max(gh, gw) else gh > gw
            bubble = mg = None
            if gi is not None:
                g = bubbles[gi]
                gb = g.box
                ax1, ay1 = max(int(math.floor(gb[0])), 0), max(int(math.floor(gb[1])), 0)
                bubble = Box(ax1, ay1, max(min(int(math.ceil(gb[2])), W) - ax1, 1), max(min(int(math.ceil(gb[3])), H) - ay1, 1))
                if gi not in page_cache:
                    page_cache[gi] = crop_to(g.mask, g.mx, g.my, bubble)
                mg = page_cache[gi]
            out.append(VisionBlock(box=box, bubble=bubble, bubble_mask=mg, vertical=vertical,
                                    glyphs=t.mask, glyph_xy=(gx1, gy1), score=t.score, onomatopoeia=t.onomatopoeia))
        return out


    def text_mask(self, blocks: list[Block], shape: tuple[int, int],
                      subset: list[int] | None = None, dilation: int | None = None) -> np.ndarray:
        return build_text_mask(blocks, shape, subset,
                                       self.dilation if dilation is None else dilation)


def create(ctx: BuildContext) -> RfdetrDetector:
    options = ctx.parse_options(DetectorOptions)
    return RfdetrDetector(ctx.weights(), options, ctx.require_model().key)
