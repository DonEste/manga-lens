"""Where text may go: the usable area inside a bubble (or an expanded box when there is no bubble)."""
from __future__ import annotations

import numpy as np

from ..types import Box


def _erode(m: np.ndarray, r: int) -> np.ndarray:
    if r <= 0:
        return m.copy()
    h, w = m.shape
    ii = np.zeros((h + 1, w + 1), dtype=np.int32)
    ii[1:, 1:] = m.astype(np.int32).cumsum(0).cumsum(1)
    d = 2 * r + 1
    out = np.zeros((h, w), dtype=bool)
    if h < d or w < d:
        return out
    s = ii[d:, d:] - ii[:-d, d:] - ii[d:, :-d] + ii[:-d, :-d]
    out[r:h - r, r:w - r] = s == d * d
    return out


_RECT_LEVELS = ((0.45, 6, 0.10, 4), (1.0, 10, 0.25, 8), (1.7, 16, 0.5, 16),
                 (2.5, 20, 1.0, 30), (3.5, 30, 2.0, 60))


class _Region:

    def __init__(self, ox: int, oy: int, util: np.ndarray, full: np.ndarray, lum: np.ndarray | None,
                 margin: int = 1, goal: tuple[float, float] | None = None):
        self.ox, self.oy = ox, oy
        self.margin = margin
        self.goal = goal
        self.util = util
        self.full = full
        self.h, self.w = util.shape
        self.lum = lum
        self.area = int(util.sum())
        self._spans()

    def _spans(self):
        m = self.util
        h, w = m.shape
        rows = np.arange(h)
        ys, xs = np.nonzero(m)
        if len(ys) == 0:
            self.left = np.zeros(h, dtype=np.int32)
            self.right = np.full(h, -1, dtype=np.int32)
            self.cy = h / 2
            self.cx = w / 2
            self.maxw = 0
            self.empty = True
            return
        self.empty = False
        self.cx = float(xs.mean())
        c0 = int(round(self.cx))
        idx = np.arange(w)[None, :]

        lf = np.maximum.accumulate(np.where(~m, idx, -1), axis=1)
        rf = np.minimum.accumulate(np.where(~m, idx, w)[:, ::-1], axis=1)[:, ::-1]
        lt = np.maximum.accumulate(np.where(m, idx, -1), axis=1)[:, c0]
        rt = np.minimum.accumulate(np.where(m, idx, w)[:, ::-1], axis=1)[:, ::-1][:, c0]
        has_any = (lt >= 0) | (rt < w)
        use_left = (c0 - lt) <= (rt - c0)
        a = np.where(m[:, c0], c0, np.where(use_left, lt, rt))
        a = np.clip(a, 0, w - 1)
        left = lf[rows, a] + 1
        right = rf[rows, a] - 1
        left = np.where(has_any, left, 0).astype(np.int32)
        right = np.where(has_any, right, -1).astype(np.int32)
        self.left, self.right = left, right
        widths = np.maximum(right - left + 1, 0)
        self.maxw = int(widths.max())
        tot = widths.sum()
        self.cy = float((rows * widths).sum() / tot) if tot else h / 2
        rows_ok = np.nonzero(widths > 0)[0]
        self.cy = 0.5 * self.cy + 0.25 * (rows_ok[0] + rows_ok[-1] + 1)

    def _tables(self):
        tl = [self.left]
        tr = [self.right]
        k = 1
        while (1 << k) <= self.h:
            a, b = tl[-1], tr[-1]
            half = 1 << (k - 1)
            tl.append(np.maximum(a[:-half], a[half:]))
            tr.append(np.minimum(b[:-half], b[half:]))
            k += 1
        self._tl = [t.tolist() for t in tl]
        self._tr = [t.tolist() for t in tr]

    def window(self, r0: int, r1: int) -> tuple[int, int]:
        if not hasattr(self, "_tl"):
            self._tables()
        k = (r1 - r0 + 1).bit_length() - 1
        j = r1 - (1 << k) + 1
        tl = self._tl[k]
        tr = self._tr[k]
        return max(tl[r0], tl[j]), min(tr[r0], tr[j])


def _clipped_box(c: Box, W: int, H: int) -> tuple[int, int, int, int]:
    x0 = max(0, c.x)
    y0 = max(0, c.y)
    x1 = min(W, c.x + c.width)
    y1 = min(H, c.y + c.height)
    return x0, y0, max(x0, x1), max(y0, y1)


def prepare_page(clean, blocks, active_idx):
    """Page-wide facts the layout needs: luminance, clipped boxes, bubble shapes and overlapping-bubble groups."""
    H, W = clean.shape[:2]
    lum_img = (clean[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)) \
        if clean.ndim == 3 else clean.astype(np.float32)
    boxes = [_clipped_box(b.box, W, H) for b in blocks]

    obstacles = []
    for k, b in enumerate(blocks):
        c = boxes[k]
        o = _clipped_box(b.bubble, W, H) if b.bubble is not None else c
        obstacles.append((min(c[0], o[0]), min(c[1], o[1]), max(c[2], o[2]), max(c[3], o[3])))


    shapes: dict[int, tuple[np.ndarray, int, int]] = {}
    for i in active_idx:
        b = blocks[i]
        crop = None
        ox = oy = 0
        m = b.bubble_mask
        if m is not None and b.bubble is not None and m.shape[:2] == (b.bubble.height, b.bubble.width):

            x0, y0 = max(0, b.bubble.x), max(0, b.bubble.y)
            sub = m[y0 - b.bubble.y:, x0 - b.bubble.x:] > 0
            sub = sub[:max(0, H - y0), :max(0, W - x0)]
            cx0, cy0, cx1, cy1 = boxes[i]
            if sub.size and sub.sum() >= 0.3 * max(1, (cx1 - cx0) * (cy1 - cy0)):
                crop, ox, oy = sub, x0, y0
        elif m is not None and m.shape[:2] == (H, W):

            if b.bubble is not None:
                x0, y0, x1, y1 = _clipped_box(b.bubble, W, H)
                x0, y0, x1, y1 = max(0, x0 - 2), max(0, y0 - 2), min(W, x1 + 2), min(H, y1 + 2)
            else:
                ys, xs = np.nonzero(m)
                if len(ys):
                    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
                else:
                    x0 = x1 = y0 = y1 = 0
            sub = m[y0:y1, x0:x1] > 0
            cx0, cy0, cx1, cy1 = boxes[i]
            if sub.sum() >= 0.3 * max(1, (cx1 - cx0) * (cy1 - cy0)):
                crop, ox, oy = sub, x0, y0
        if crop is None and b.bubble is not None:
            x0, y0, x1, y1 = _clipped_box(b.bubble, W, H)
            if x1 - x0 >= 8 and y1 - y0 >= 8:
                yy, xx = np.ogrid[y0:y1, x0:x1]
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                rx, ry = (x1 - x0) / 2 * 0.93, (y1 - y0) / 2 * 0.93
                crop = (((xx + 0.5 - cx) / rx) ** 2 + ((yy + 0.5 - cy) / ry) ** 2) <= 1.0
                ox, oy = x0, y0
        if crop is not None:
            shapes[i] = (crop, ox, oy)


    parent = {i: i for i in shapes}

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    ids = list(shapes)
    areas = {i: int(shapes[i][0].sum()) for i in ids}
    for ia, i in enumerate(ids):
        ci, xi, yi = shapes[i]
        for j in ids[ia + 1:]:
            cj, xj, yj = shapes[j]
            X0, Y0 = max(xi, xj), max(yi, yj)
            X1, Y1 = min(xi + ci.shape[1], xj + cj.shape[1]), min(yi + ci.shape[0], yj + cj.shape[0])
            if X1 <= X0 or Y1 <= Y0:
                continue
            inter = int((ci[Y0 - yi:Y1 - yi, X0 - xi:X1 - xi] & cj[Y0 - yj:Y1 - yj, X0 - xj:X1 - xj]).sum())
            if inter >= 0.6 * min(areas[i], areas[j]):
                parent[root(j)] = root(i)
    groups: dict[int, list[int]] = {}
    for i in ids:
        groups.setdefault(root(i), []).append(i)
    return {"H": H, "W": W, "lum": lum_img, "boxes": boxes, "vertical": [b.vertical for b in blocks], "obstacles": obstacles, "shapes": shapes,
            "groups": [g for g in groups.values() if len(g) > 1]}


def create_regions(cfg, ctx, active_idx, regions, weights, alone=None):
    """Fill ``regions[i]`` with the candidate areas where block ``i`` may be lettered."""
    H, W = ctx["H"], ctx["W"]
    lum_img, boxes, obstacles, shapes = ctx["lum"], ctx["boxes"], ctx["obstacles"], ctx["shapes"]
    bands: dict[int, tuple[str, int, int]] = {}
    for comp in ctx["groups"]:
        if alone is None or alone.intersection(comp):
            bands.update(_bands(comp, shapes, boxes, weights, H, W, ctx["vertical"]))
    for i in active_idx:
        if alone is not None and i not in alone:
            continue
        bx0, by0, bx1, by1 = boxes[i]
        if i not in shapes:
            region_list = []
            for level in range(len(_RECT_LEVELS)):
                x0, y0, x1, y1 = _expanded_rect(i, boxes, W, H, level, obstacles)
                crop = np.ones((y1 - y0, x1 - x0), dtype=bool)
                util = _erode(crop, 1)
                lum = lum_img[y0:y1, x0:x1][util]
                if lum.size > 6000:
                    lum = lum[:: lum.size // 6000 + 1]
                region_list.append(_Region(x0, y0, util, crop, lum, 1, ((bx0 + bx1) / 2 - x0, (by0 + by1) / 2 - y0)))
            regions[i] = region_list
            continue
        crop, ox, oy = shapes[i]
        if i in bands:
            axis, da, db = bands[i]
            if axis == "y":
                r0, r1 = max(0, da - oy), min(crop.shape[0], db - oy)
                if r1 > r0:
                    crop = crop[r0:r1]
                    oy += r0
                else:
                    crop = crop[:1] & False
            else:
                c0, c1 = max(0, da - ox), min(crop.shape[1], db - ox)
                if c1 > c0:
                    crop = crop[:, c0:c1]
                    ox += c0
                else:
                    crop = crop[:, :1] & False
        side = min(crop.shape)
        margin = int(round(min(12, max(3, cfg.margin_rel * side))))
        h, w = crop.shape
        font_name = crop
        if crop.any():

            lum_c = lum_img[oy:oy + h, ox:ox + w]
            if float(lum_c[crop].mean()) > 170:
                light = crop & (lum_c > 140)
                if light.sum() >= 0.6 * crop.sum():
                    font_name = light
        util = _erode(font_name, margin)
        while margin > 1 and util.sum() < 0.35 * max(1, crop.sum()):
            margin = max(1, margin // 2)
            util = _erode(font_name, margin)
        h, w = crop.shape
        lum = lum_img[oy:oy + h, ox:ox + w][util]
        if lum.size > 6000:
            lum = lum[:: lum.size // 6000 + 1]
        regions[i] = [_Region(ox, oy, util, crop, lum, margin, ((bx0 + bx1) / 2 - ox, (by0 + by1) / 2 - oy))]


def _bands(comp, shapes, boxes, weights, H, W, vertical=None):
    cy = [(boxes[j][1] + boxes[j][3]) / 2 for j in comp]
    cx = [(boxes[j][0] + boxes[j][2]) / 2 for j in comp]
    res = {}
    side = max(cx) - min(cx) > max(cy) - min(cy)
    if side:
        order = sorted(comp, key=lambda j: ((boxes[j][0] + boxes[j][2]) / 2, j))
        cols = np.zeros(W + 1, dtype=np.float64)
        for j in comp:
            c, ox, oy = shapes[j]
            cols[ox:ox + c.shape[1]] = np.maximum(cols[ox:ox + c.shape[1]], c.sum(axis=0))
        bounds = [0]
        neck = True
        for a, b in zip(order, order[1:]):
            ca, cb = (boxes[a][0] + boxes[a][2]) / 2, (boxes[b][0] + boxes[b][2]) / 2
            lo, hi = int(boxes[a][2]), int(boxes[b][0])
            if hi <= lo:
                lo = hi = int(round((ca + cb) / 2))
            lo, hi = max(lo, int(ca) + 1), min(hi, int(cb))
            if hi < lo:
                lo = hi = int(round((ca + cb) / 2))
            span = cols[lo:hi + 1]
            x = lo + int(np.argmin(span)) if len(span) else lo
            if len(span) > 2:
                cand = np.nonzero(span <= span.min() * 1.02 + 1)[0]
                x = lo + int(cand[len(cand) // 2])
            peak_a = cols[int(max(0, ca - (cb - ca))):x + 1].max() if x >= 0 else 0
            peak_b = cols[x:int(min(W, cb + (cb - ca))) + 1].max()
            if cols[x] > 0.8 * min(peak_a, peak_b):
                neck = False
            bounds.append(x)
        bounds.append(W + 1)
        if neck:
            for k, j in enumerate(order):
                res[j] = ("x", bounds[k], bounds[k + 1])
            return res


    if side:
        right_first = vertical is None or all(vertical[j] for j in comp)
        order = sorted(comp, key=lambda j: ((-1 if right_first else 1) * (boxes[j][0] + boxes[j][2]) / 2, j))
    else:
        order = sorted(comp, key=lambda j: ((boxes[j][1] + boxes[j][3]) / 2, j))
    rows = np.zeros(H + 1, dtype=np.float64)
    for j in comp:
        c, ox, oy = shapes[j]
        rows[oy:oy + c.shape[0]] = np.maximum(rows[oy:oy + c.shape[0]], c.sum(axis=1))
    acc = np.cumsum(rows)
    total = acc[-1] if acc[-1] > 0 else 1.0
    tot_p = float(sum(weights[j] for j in order))


    bounds = [0]
    pre = 0.0
    for k, j in enumerate(order[:-1]):
        pre += weights[j]
        y = int(np.searchsorted(acc, pre / tot_p * total, side="left"))
        b0 = (boxes[j][1] + boxes[j][3]) / 2
        b1 = (boxes[order[k + 1]][1] + boxes[order[k + 1]][3]) / 2
        if b1 > b0 + 1:
            lo, hi = int(b0) + 1, int(b1)
            span = rows[lo:hi + 1]
            if len(span):
                cand = np.nonzero(span <= span.min() * 1.02 + 1)[0]
                yc = lo + int(cand[len(cand) // 2])
                peak_a = rows[int(max(0, b0 - (b1 - b0))):yc + 1].max()
                peak_b = rows[yc:int(min(H, b1 + (b1 - b0))) + 1].max()
                if rows[yc] < 0.8 * min(peak_a, peak_b):
                    y = yc
        bounds.append(max(y, bounds[-1]))
    bounds.append(H + 1)
    for k, j in enumerate(order):
        res[j] = ("y", bounds[k], bounds[k + 1])
    return res


def _expanded_rect(i, boxes, W, H, level=0, obstacles=None):
    x0, y0, x1, y1 = boxes[i]
    w, h = x1 - x0, y1 - y0
    fx, bx, fy, by = _RECT_LEVELS[level]
    ex = int(fx * w) + bx
    ey = int(fy * h) + by
    X0, Y0, X1, Y1 = max(0, x0 - ex), max(0, y0 - ey), min(W, x1 + ex), min(H, y1 + ey)
    for j, (a0, b0, a1, b1) in enumerate(obstacles if obstacles is not None else boxes):
        if j == i or a1 <= a0 or b1 <= b0:
            continue
        if a1 <= X0 or a0 >= X1 or b1 <= Y0 or b0 >= Y1:
            continue

        options = []
        if a1 <= x0 + 1:
            options.append(("x0", a1))
        if a0 >= x1 - 1:
            options.append(("x1", a0))
        if b1 <= y0 + 1:
            options.append(("y0", b1))
        if b0 >= y1 - 1:
            options.append(("y1", b0))
        if not options:
            continue

        def loss(op, X0=X0, Y0=Y0, X1=X1, Y1=Y1):
            k, v = op
            if k == "x0":
                return (v - X0) * (Y1 - Y0)
            if k == "x1":
                return (X1 - v) * (Y1 - Y0)
            if k == "y0":
                return (v - Y0) * (X1 - X0)
            return (Y1 - v) * (X1 - X0)

        valid = [op for op in options if loss(op) >= 0]
        k, v = min(valid, key=loss)
        if k == "x0":
            X0 = max(X0, v)
        elif k == "x1":
            X1 = min(X1, v)
        elif k == "y0":
            Y0 = max(Y0, v)
        else:
            Y1 = min(Y1, v)
    X0, Y0 = min(X0, x0), min(Y0, y0)
    X1, Y1 = max(X1, x1), max(Y1, y1)
    if X1 - X0 < 4 or Y1 - Y0 < 4:
        X0, Y0, X1, Y1 = max(0, x0 - 2), max(0, y0 - 2), min(W, x1 + 2), min(H, y1 + 2)
    return X0, Y0, X1, Y1
