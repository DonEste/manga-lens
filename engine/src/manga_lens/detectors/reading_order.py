"""Manga reading order: panels right to left, top to bottom; text inside each panel likewise."""
from __future__ import annotations

import math

from .geometry import area, intersection

_EROSIONS = (0.0, 0.1, 0.2, 0.3, 0.4, 0.5)


def _erode_box(b, e):
    w, h = b[2] - b[0], b[3] - b[1]
    return (b[0] + e * w, b[1] + e * h, b[2] - e * w, b[3] - e * h)


def _before(a, b) -> bool:
    for e in _EROSIONS:
        ea, eb = _erode_box(a, e), _erode_box(b, e)
        if ea[3] <= eb[1]:
            return True
        if eb[3] <= ea[1]:
            return False
        if ea[0] >= eb[2]:
            return True
        if eb[0] >= ea[2]:
            return False
    sa, sb = a[1] + a[3], b[1] + b[3]
    if sa != sb:
        return sa < sb
    return (a[0] + a[2]) > (b[0] + b[2])


def _partition(items, boxes, axis):
    o = sorted(items, key=lambda i: boxes[i][axis])
    groups, end = [], None
    for i in o:
        begin, f = boxes[i][axis], boxes[i][axis + 2]
        if end is None or begin >= end:
            groups.append([i])
            end = f
        else:
            groups[-1].append(i)
            end = max(end, f)
    return groups


def _by_pairs(items, boxes):
    rest = list(items)
    out = []
    while rest:
        def key(i):
            n = sum(1 for j in rest if j != i and _before(boxes[j], boxes[i]))
            b = boxes[i]
            return (n, (b[1] + b[3]) / 2, -(b[0] + b[2]) / 2)
        m = min(rest, key=key)
        out.append(m)
        rest.remove(m)
    return out


def _split(items, boxes):
    if len(items) < 2:
        return list(items)
    rows = _partition(items, boxes, 1)
    if len(rows) > 1:
        return [i for f in rows for i in _split(f, boxes)]
    cols = _partition(items, boxes, 0)
    if len(cols) > 1:
        return [i for c in reversed(cols) for i in _split(c, boxes)]
    return _by_pairs(items, boxes)


def reading_order(text_boxes: list[tuple], panel_boxes: list[tuple]) -> list[int]:
    n = len(text_boxes)
    if n < 2:
        return list(range(n))
    P = panel_boxes

    parent = {}
    for i, p in enumerate(P):
        best = None
        for j, q in enumerate(P):
            if j != i and area(q) > area(p) and intersection(p, q) >= 0.9 * area(p):
                if best is None or area(q) < area(P[best]):
                    best = j
        parent[i] = best

    owner = {}
    for t, b in enumerate(text_boxes):
        at = area(b)
        best, bs = None, 0.0
        for j, p in enumerate(P):
            s = intersection(b, p) / at if at > 0 else 0.0
            if s >= 0.25 and (s > bs or (s == bs and best is not None and area(p) < area(P[best]))):
                best, bs = j, s
        if best is None and P:
            def gap(p, b=b):
                dx = max(p[0] - b[2], b[0] - p[2], 0.0)
                dy = max(p[1] - b[3], b[1] - p[3], 0.0)
                return math.hypot(dx, dy)
            j0 = min(range(len(P)), key=lambda j: gap(P[j]))
            v_overlap = min(b[3], P[j0][3]) - max(b[1], P[j0][1])
            if v_overlap > 0:
                cand = [j for j, p in enumerate(P)
                        if (min(b[3], p[3]) - max(b[1], p[1])) >= 0.5 * (b[3] - b[1])]
                if cand:
                    best = min(cand, key=lambda j: gap(P[j]))
        owner[t] = best
    boxes = {("p", i): p for i, p in enumerate(P)}
    boxes.update({("t", t): b for t, b in enumerate(text_boxes)})

    def content(pi):
        return [("p", j) for j, pj in parent.items() if pj == pi] + [("t", t) for t, d in owner.items() if d == pi]

    res: list[int] = []

    def read(items):
        for k in _split(items, boxes):
            if k[0] == "p":
                read(content(k[1]))
            else:
                res.append(k[1])

    read([("p", i) for i, pj in parent.items() if pj is None] + [("t", t) for t, d in owner.items() if d is None])
    return res
