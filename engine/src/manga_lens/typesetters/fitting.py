"""Line breaking: finds the largest font size at which the text fits a region (dynamic programming over lines)."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .fonts import FontState
from .hyphenation import hyphen_pieces
from .regions import _Region

_WORK_LIMIT = 150_000

_OFFS = (0.0, -0.5, 0.5, -1.0, 1.0, -2.0, 2.0, -3.0, 3.0)
_OFFS_LEAN = (0.0, -1.0, 1.0)


@dataclass
class _Layout:
    size: int
    lines: list[str]
    xc: list[float]
    base: list[float]
    cost: float
    hyphens: int
    axis: float = 0.0
    margin: float = 0.0


def _units(text: str) -> list[str]:
    toks = text.split()
    res: list[str] = []
    pending = ""
    for t in toks:
        punct_only = not any(c.isalnum() for c in t)
        if punct_only:
            if t[-1] in "¿¡«\"'(" and not any(c in t for c in ".,;:!?)»"):
                pending = (pending + " " + t).strip()
            elif res:
                res[-1] += " " + t
            else:
                pending = (pending + " " + t).strip()
        else:
            res.append((pending + " " + t).strip() if pending else t)
            pending = ""
    if pending:
        if res:
            res[-1] += " " + pending
        else:
            res.append(pending)
    return res


def _anchors(reg: _Region) -> list[tuple[float, float]]:
    cand = []
    if reg.goal is not None:
        cand.append(reg.goal)
    cand.append((reg.cx, reg.cy))
    if reg.goal is not None:
        cand.append((reg.cx, reg.goal[1]))
        cand.append((reg.goal[0], reg.cy))
    res: list[tuple[float, float]] = []
    for c in cand:
        if all(abs(c[0] - r[0]) > 2 or abs(c[1] - r[1]) > 2 for r in res):
            res.append(c)
    return res


def _solve_lines(fs: FontState, reg: _Region, units: list[str], size: int, sw: int,
                     text: str, allow_hyphen: bool, fast: bool = False, work: list | None = None):
    cfg = fs.cfg
    if reg.empty:
        return None
    measure = fs.width
    sp = measure(size, " ")
    hw = measure(size, "-")
    top, bot = fs.ink(size, text)
    top += sw
    bot += sw
    lh = max(1, int(round(size * cfg.line_spacing)))
    mt = cfg.letter_margin * size
    extra = max(0, int(math.ceil(mt - reg.margin)))
    slack = 2 * sw + 3 + 2 * extra
    maxw = reg.maxw - slack
    if maxw < 4:
        return None


    pw: list[float] = []
    kind: list[str] = []
    ptxt: list[str] = []
    for u in units:
        wu = measure(size, u)
        if wu > maxw:
            if not allow_hyphen or " " in u:
                return None
            pieces = hyphen_pieces(u, fs.language.syllables)
            if len(pieces) < 2 or any(measure(size, t) + hw > maxw for t in pieces):
                return None
            for k, t in enumerate(pieces):
                pw.append(measure(size, t))
                kind.append("syl" if k < len(pieces) - 1 else "space")
                ptxt.append(t)
        else:
            pw.append(wu)
            kind.append("space")
            ptxt.append(u)
    P = len(pw)
    gap = [sp if k == "space" else 0.0 for k in kind]
    S = [0.0] * (P + 1)
    for t in range(P):
        S[t + 1] = S[t] + pw[t] + gap[t]
    total = S[P] - gap[P - 1]
    if total * lh * 0.8 > reg.area:
        return None
    n_lo = max(1, int(math.ceil(total / maxw)))
    n_hi = min(P, n_lo + 5, max(1, reg.h // max(1, lh)))
    if n_lo > n_hi:
        return None
    short = [t.strip("¿¡.,;:!?…\"'«»()-").lower() in fs.language.short_words for t in ptxt]
    alto_blq_1 = top + bot
    best: _Layout | None = None
    feasible = 0
    lean = work is not None and work[0] > _WORK_LIMIT
    max_feasible = 1 if lean else 2
    offs = _OFFS_LEAN if lean else _OFFS
    anchors = _anchors(reg)
    if lean:
        anchors = anchors[:2]
    for n in range(n_lo, n_hi + 1):
        H = alto_blq_1 + (n - 1) * lh
        best_n = None
        for ia, (ax, yc) in enumerate(anchors):
            for fo in offs:
                y0 = yc - H / 2 + fo * lh
                Ws: list[float] = []
                Wsim: list[float] = []
                ok = True
                for k in range(n):
                    r0 = int(math.floor(y0 + k * lh)) - (extra if k == 0 else 0)
                    r1 = int(math.ceil(y0 + k * lh + alto_blq_1)) + (extra if k == n - 1 else 0)
                    if r0 < 0 or r1 >= reg.h:
                        ok = False
                        break
                    L, R = reg.window(r0, r1)
                    half = min(ax - L, R + 1 - ax)
                    w = 2 * half - slack
                    if w < 4:
                        ok = False
                        break
                    Ws.append(w)
                    Wsim.append(2 * half)
                if not ok or max(Ws) < max(pw):
                    continue
                if not _fits_greedy(pw, kind, gap, S, hw, Ws):
                    continue
                if fast:
                    return True
                if work is not None:
                    work[0] += n * P * 6
                res = _dp(pw, kind, short, gap, S, hw, Ws)
                if res is None:
                    continue
                cost, cuts, nh = res

                room = 1e9
                i = 0
                for k, j in enumerate(cuts):
                    wl = S[j] - S[i] - gap[j - 1] + (hw if kind[j - 1] == "syl" and j < P else 0.0)
                    room = min(room, reg.margin + Wsim[k] / 2 - wl / 2 - sw)
                    i = j
                pen_pos = 1.5 * abs(fo) * lh / max(reg.h, 1) + 0.004 * ia
                pen_mar = 0.25 * max(0.0, 1.0 - room / (1.6 * mt)) if mt > 0 else 0.0
                tot = cost / n + 0.01 * n + pen_pos + pen_mar
                if best_n is None or tot < best_n[0] - 1e-9:
                    best_n = (tot, cuts, nh, y0, ax, room)
        if best_n is None:
            continue
        tot, cuts, nh, y0, ax, room = best_n
        if best is None or tot < best.cost:
            lines = []
            i = 0
            for j in cuts:
                s = ""
                for t in range(i, j):
                    s += ptxt[t]
                    if t < j - 1 and kind[t] == "space":
                        s += " "
                if kind[j - 1] == "syl":
                    s += "-"
                lines.append(s)
                i = j
            base = [y0 + top + k * lh for k in range(n)]
            best = _Layout(size, lines, [ax] * n, base, tot, nh, ax, room)
        feasible += 1
        if feasible >= max_feasible:
            break
    return best


def _fits_greedy(pw, kind, gap, S, hw, Ws):
    P = len(pw)
    i = 0
    for W in Ws:
        j = i
        while j < P:
            hy = kind[j] == "syl" and j + 1 < P
            w = S[j + 1] - S[i] - gap[j] + (hw if hy else 0.0)
            if w > W:
                break
            j += 1
        if j == i:
            return False
        i = j
        if i >= P:
            return True
    return i >= P


def _dp(pw, kind, short, gap, S, hw, Ws):
    P = len(pw)
    n = len(Ws)
    if n > P:
        return None
    INF = 1e18
    best = [[INF] * (P + 1) for _ in range(n + 1)]
    prev = [[0] * (P + 1) for _ in range(n + 1)]
    best[0][0] = 0.0
    for k in range(1, n + 1):
        Wk = Ws[k - 1]
        is_last = k == n
        js = (P,) if is_last else range(k, P - (n - k) + 1)
        for j in js:
            bj = INF
            pj = 0
            hy = kind[j - 1] == "syl" and j < P
            end = gap[j - 1]
            for i in range(j - 1, k - 2, -1):
                w = S[j] - S[i] - end + (hw if hy else 0.0)
                if w > Wk:
                    break
                bi = best[k - 1][i]
                if bi >= INF:
                    continue
                s = (Wk - w) / Wk
                c = bi + (0.3 * s * s if is_last else s * s)
                if not is_last:
                    if hy:
                        c += 0.35
                    elif short[j - 1]:
                        c += 0.08
                elif n > 1 and j - i == 1 and w < 0.3 * Wk:
                    c += 0.25
                if c < bj:
                    bj = c
                    pj = i
            best[k][j] = bj
            prev[k][j] = pj
    if best[n][P] >= INF:
        return None
    cuts = []
    j = P
    for k in range(n, 0, -1):
        cuts.append(j)
        j = prev[k][j]
    cuts.reverse()
    nh = sum(1 for j in cuts if j < P and kind[j - 1] == "syl")
    return best[n][P], cuts, nh


def _largest_size(f, lo: int, hi: int):
    best = None
    while lo <= hi:
        mid = (lo + hi + 1) // 2
        r = f(mid)
        if r is not None:
            best = (mid, r)
            lo = mid + 1
        else:
            hi = mid - 1
    return best
