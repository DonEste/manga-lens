"""Per-glyph mask refinement and the erase mask built from detected blocks."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import ndimage as ndi

from ..types import Block, Box


@dataclass
class RawDetection:
    label: str
    score: float
    box: tuple[float, float, float, float]
    mx: int = 0
    my: int = 0
    mask: np.ndarray | None = None
    onomatopoeia: bool = False


def mask_inter(a: RawDetection, b_mask: np.ndarray, bx: int, by: int, a_mask: np.ndarray | None = None, ax: int | None = None, ay: int | None = None) -> int:
    am = a.mask if a_mask is None else a_mask
    ax = a.mx if ax is None else ax
    ay = a.my if ay is None else ay
    x0, y0 = max(ax, bx), max(ay, by)
    x1 = min(ax + am.shape[1], bx + b_mask.shape[1])
    y1 = min(ay + am.shape[0], by + b_mask.shape[0])
    if x1 <= x0 or y1 <= y0:
        return 0
    return int(np.count_nonzero(am[y0 - ay:y1 - ay, x0 - ax:x1 - ax] & b_mask[y0 - by:y1 - by, x0 - bx:x1 - bx]))


def to_page(d_mask: np.ndarray, mx: int, my: int, h: int, w: int, dest: np.ndarray | None = None, value=255) -> np.ndarray:
    if dest is None:
        dest = np.zeros((h, w), np.uint8)
    x0, y0 = max(mx, 0), max(my, 0)
    x1, y1 = min(mx + d_mask.shape[1], w), min(my + d_mask.shape[0], h)
    if x1 > x0 and y1 > y0:
        sub = d_mask[y0 - my:y1 - my, x0 - mx:x1 - mx]
        dest[y0:y1, x0:x1][sub] = value
    return dest


def crop_to(d_mask: np.ndarray, mx: int, my: int, box: Box) -> np.ndarray:
    out = np.zeros((box.height, box.width), np.uint8)
    x0, y0 = max(mx, box.x), max(my, box.y)
    x1, y1 = min(mx + d_mask.shape[1], box.x + box.width), min(my + d_mask.shape[0], box.y + box.height)
    if x1 > x0 and y1 > y0:
        out[y0 - box.y:y1 - box.y, x0 - box.x:x1 - box.x][d_mask[y0 - my:y1 - my, x0 - mx:x1 - mx]] = 255
    return out


def scale(h, w, v=6.0):
    return int(min(max(round(max(h, w) / 1024.0 * v), 1), 127))


def square(m, r, op):
    f = ndi.maximum_filter if op == "d" else ndi.minimum_filter
    return f(m, size=2 * r + 1, mode="constant", cval=0)


def otsu(vals: np.ndarray) -> float:
    hist = np.bincount(vals.astype(np.uint8).ravel(), minlength=256).astype(np.float64)
    tot = hist.sum()
    if tot == 0:
        return 128.0
    sum_all = (hist * np.arange(256)).sum()
    wb = sb = 0.0
    best, thr = -1.0, 128
    for t in range(256):
        wb += hist[t]
        if wb == 0:
            continue
        wf = tot - wb
        if wf == 0:
            break
        sb += t * hist[t]
        mb, mf = sb / wb, (sum_all - sb) / wf
        v = wb * wf * (mb - mf) ** 2
        if v > best:
            best, thr = v, t + 1
    return float(thr)


def refine_glyphs(gray: np.ndarray, d: RawDetection) -> RawDetection:
    H, W = gray.shape
    if d.mask is None or not d.mask.any():
        return d
    reach = scale(H, W)
    x1, y1, x2, y2 = d.box
    bx1, by1 = max(int(math.floor(x1)), 0), max(int(math.floor(y1)), 0)
    bx2, by2 = min(int(math.ceil(x2)), W), min(int(math.ceil(y2)), H)
    if bx2 <= bx1 or by2 <= by1:
        return d

    line = min(bx2 - bx1, by2 - by1)
    pad = reach + line
    cx1, cy1 = max(bx1 - pad, 0), max(by1 - pad, 0)
    cx2, cy2 = min(bx2 + pad, W), min(by2 + pad, H)
    ch, cw = cy2 - cy1, cx2 - cx1
    m = np.zeros((ch, cw), bool)
    x0, y0 = max(d.mx, cx1), max(d.my, cy1)
    xe, ye = min(d.mx + d.mask.shape[1], cx2), min(d.my + d.mask.shape[0], cy2)
    if xe <= x0 or ye <= y0:
        return d
    m[y0 - cy1:ye - cy1, x0 - cx1:xe - cx1] = d.mask[y0 - d.my:ye - d.my, x0 - d.mx:xe - d.mx]

    reg = np.zeros_like(m)
    reg[max(by1 - reach - cy1, 0):max(by2 + reach - cy1, 0), max(bx1 - reach - cx1, 0):max(bx2 + reach - cx1, 0)] = True
    m &= reg
    if not m.any():
        return d

    p = 2 * reach
    mp = np.pad(m, p)
    blk = square(square(mp, reach, "d"), reach, "e")
    blk = ndi.binary_fill_holes(blk)[p:-p, p:-p] | m
    g = gray[cy1:cy2, cx1:cx2]
    boxm = np.zeros_like(m)
    boxm[by1 - cy1:by2 - cy1, bx1 - cx1:bx2 - cx1] = True
    zone = blk | boxm
    thr = otsu(g[zone])
    outside = (~blk) & square(zone, reach, "d")
    if outside.sum() > 0 and (g[outside] < thr).mean() > 0.5:
        ink = g >= thr
    else:
        ink = g < thr
    ink_in = ink & blk

    wide = square(blk, reach, "d")
    ring = wide & ~blk
    lab, n = ndi.label(ink & ring, structure=np.ones((3, 3)))
    clipped = np.zeros_like(m)
    if n:
        beyond = ink & ~wide
        runs_on = np.unique(lab[square(beyond, 1, "d") & (lab > 0)])
        joins = np.unique(lab[square(ink_in, 1, "d") & (lab > 0)])
        ok = np.setdiff1d(joins, runs_on)
        if len(ok):
            clipped = np.isin(lab, ok)
    glyphs = ink_in | clipped
    if not glyphs.any():
        glyphs = m
    mg = max(int(round(max(H, W) / 1024.0 * 2.0)), 1)
    gp = np.pad(glyphs, mg)
    gd = ndi.binary_dilation(gp, structure=ndi.generate_binary_structure(2, 1), iterations=mg)[mg:-mg, mg:-mg]
    ys, xs = np.nonzero(gd)
    gx1, gy1, gx2, gy2 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
    sub = gd[gy1:gy2, gx1:gx2]
    nb = (min(x1, cx1 + gx1), min(y1, cy1 + gy1), max(x2, cx1 + gx2), max(y2, cy1 + gy2))
    return RawDetection(d.label, d.score, nb, cx1 + gx1, cy1 + gy1, sub, d.onomatopoeia)


def build_text_mask(blocks: list[Block], shape: tuple[int, int],
                            subset: list[int] | None = None, dilation: int = 1) -> np.ndarray:
    H, W = shape
    idx = range(len(blocks)) if subset is None else subset
    glyphs = np.zeros((H, W), bool)
    protected = np.zeros((H, W), bool)
    seen: set[int] = set()
    for i in idx:
        b = blocks[i]
        g = getattr(b, "glyphs", None)
        if g is not None:
            x, y = b.glyph_xy
            to_page(g, x, y, H, W, glyphs.view(np.uint8), 1)
        else:
            c = b.box
            glyphs[max(c.y, 0):min(c.y + c.height, H), max(c.x, 0):min(c.x + c.width, W)] = True
        mg = b.bubble_mask
        if mg is not None and id(mg) not in seen:
            seen.add(id(mg))

            if b.bubble is not None and mg.shape == (b.bubble.height, b.bubble.width):
                ox, oy = b.bubble.x, b.bubble.y
            else:
                ox = oy = 0
            f = np.pad(mg > 0, 3)
            edge = f ^ ndi.binary_erosion(f, iterations=1, border_value=1)
            band = ndi.binary_dilation(edge, iterations=2)[3:-3, 3:-3]
            x0, y0 = max(ox, 0), max(oy, 0)
            x1, y1 = min(ox + band.shape[1], W), min(oy + band.shape[0], H)
            if x1 > x0 and y1 > y0:
                protected[y0:y1, x0:x1] |= band[y0 - oy:y1 - oy, x0 - ox:x1 - ox]
    if dilation > 0 and glyphs.any():
        ys, xs = np.nonzero(glyphs)
        y0, y1 = max(ys.min() - dilation - 1, 0), min(ys.max() + dilation + 2, H)
        x0, x1 = max(xs.min() - dilation - 1, 0), min(xs.max() + dilation + 2, W)
        sub = glyphs[y0:y1, x0:x1]
        dil = ndi.binary_dilation(sub, structure=ndi.generate_binary_structure(2, 2), iterations=dilation)
        added = dil & ~sub & ~protected[y0:y1, x0:x1]
        glyphs[y0:y1, x0:x1] = sub | added
    return (glyphs.astype(np.uint8) * 255)
