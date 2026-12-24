"""The classic typesetter: places every translated block inside its bubble.

Per block it picks the largest size that fits (a region from the bubble mask, or an expanded box), with a uniform base
size per page and outline only where the background contrasts. Several candidate fonts are tried; the page keeps the one
with the fewest overflows and hyphens, so a page never mixes families.
"""
from __future__ import annotations

import logging
import sys
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw

from .. import fingerprint as _fp
from .. import languages
from ..errors import MangaLensError
from ..languages import Language
from ..languages.es import LANGUAGE as SPANISH
from ..registry import BuildContext
from ..types import FAIL, OK, WARN, Block, Check, TypesetResult
from . import fitting, fonts, hyphenation, regions
from .config import TypesetterConfig
from .fitting import _WORK_LIMIT, _largest_size, _Layout, _solve_lines, _units
from .fonts import FontState, resolve_fonts
from .hyphenation import hyphen_pieces
from .regions import _Region, create_regions, prepare_page

log = logging.getLogger("manga_lens.typesetters")


@dataclass
class BlockReport:
    index: int
    omitted: bool = False
    reason: str = ""
    text: str = ""
    size: int = 0
    lines: list[str] = field(default_factory=list)
    hyphens: int = 0
    reduced: bool = False
    overflowed: bool = False
    substitutions: list[tuple[str, str]] = field(default_factory=list)
    color: str = "black"
    outline: bool = False
    font_name: str = ""
    axis: float = 0.0
    center: tuple = (0.0, 0.0)
    margin: float = 0.0


class ClassicTypesetter:
    def __init__(self, config: TypesetterConfig | None = None, language: Language = SPANISH):
        self.config = config or TypesetterConfig()
        self.language = language
        self._by_language: dict[str, list[FontState]] = {}
        self.report: list[BlockReport] = []

    @property
    def fingerprint(self) -> str:
        return _fp.fingerprint((self.config, self.language.code), fonts, fitting, hyphenation, regions,
                               *languages.modules(self.language), sys.modules[__name__])

    def load(self) -> None:
        self._fonts(self.language)

    def _fonts(self, language: Language) -> list[FontState]:
        """Candidate fonts to letter ``language``, looked up the first time it is asked for."""
        if language.code not in self._by_language:
            states = resolve_fonts(self.config, language)
            for state in states:
                if missing := state.missing_glyphs():
                    log.warning("font %s cannot draw %r; those characters are replaced", state.name, missing)
            self._by_language[language.code] = states
        return self._by_language[language.code]

    def close(self) -> None:
        self._by_language = {}

    def diagnose(self) -> list[Check]:
        try:
            states = resolve_fonts(self.config, self.language)
        except MangaLensError as e:
            return [Check("fonts", FAIL, str(e))]
        checks = [Check("fonts", OK, ", ".join(s.name for s in states))]
        for state in states:
            if state.missing_glyphs():
                checks.append(Check("fonts", WARN, f"{state.name} cannot draw {state.missing_glyphs()!r}"))
        return checks

    @property
    def font_path(self) -> str | None:
        states = self._by_language.get(self.language.code)
        return states[0].path if states else None

    def compose(self, clean: np.ndarray, blocks: list[Block], language: Language | None = None) -> TypesetResult:
        image, self.report = self.compose_with_report(clean, blocks, language)
        active = [r for r in self.report if not r.omitted]
        return TypesetResult(image, sum(1 for r in active if r.overflowed),
                             sum(1 for r in active if r.reduced), 1)

    def compose_with_report(self, clean: np.ndarray, blocks: list[Block], language: Language | None = None):
        active_idx = [i for i, b in enumerate(blocks) if (b.target or "").split()]
        ctx = prepare_page(clean, blocks, active_idx)
        best = None
        for font in self._fonts(language or self.language):
            res = self._compose(font, clean, blocks, active_idx, ctx)
            if best is None or res[2][:2] < best[2][:2] or (
                    res[2][:2] == best[2][:2] and res[2][2] < 1.1 * best[2][2]):
                best = res
            if best[2][0] == 0 and best[2][1] == 0:
                break
        img, reports, _ = best
        return img, reports

    def _compose(self, fs: FontState, clean, blocks, active_idx, ctx):
        cfg = self.config
        H, W = clean.shape[:2]
        reports = [BlockReport(index=i, font_name=fs.name) for i in range(len(blocks))]
        for i, b in enumerate(blocks):
            if i not in active_idx:
                reports[i].omitted = True
                reports[i].reason = "empty"
                continue
            reports[i].text, reports[i].substitutions = fs.normalize(b.target or "")

        regions: dict[int, list[_Region]] = {}
        weights = {i: len(reports[i].text) + 3 for i in active_idx}
        groups = ctx['groups']
        create_regions(self.config, ctx, active_idx, regions, weights)

        t_min = max(8, int(round(cfg.min_size_rel * W)))
        t_max = max(t_min, int(round(cfg.max_size_rel * H)))
        t_floor = max(5, min(t_min, int(round(cfg.floor_size_rel * H))))

        styles: dict[int, tuple[tuple[int, int, int], tuple[int, int, int] | None]] = {}
        for i in active_idx:
            styles[i] = self._style(regions[i][0], t_min, t_max)
            reports[i].color = "black" if styles[i][0][0] == 0 else "white"
            reports[i].outline = styles[i][1] is not None

        results: dict[int, tuple[_Layout, bool, bool, _Region]] = {}
        units_by_block = {i: _units(reports[i].text) for i in active_idx}
        work = [0]

        def solve_in(i: int, reg: _Region, cap: int):
            text = reports[i].text
            u = units_by_block[i]
            with_outline = styles[i][1] is not None

            def largest(hyphenate, lo, hi):
                r = _largest_size(lambda t: _solve_lines(
                    fs, reg, u, t, self._sw(t, with_outline), text, hyphenate, True, work), lo, hi)
                if not r:
                    return None
                t = r[0]
                while t >= lo:
                    lay = _solve_lines(fs, reg, u, t, self._sw(t, with_outline), text, hyphenate, False, work)
                    if lay is not None:
                        return t, lay
                    t -= 1
                return None

            cap = max(cap, t_min)
            r = largest(False, t_min, cap)
            if r:
                return r[1], False, False, reg
            lay = _solve_lines(fs, reg, u, t_min, self._sw(t_min, with_outline), text, True, False, work)
            if lay is not None:
                return lay, False, False, reg
            r = largest(True, t_floor, t_min - 1) if t_floor < t_min else None
            if r:
                return r[1], True, False, reg
            return None

        def solve(i: int, cap: int, alone: _Region | None = None):
            regs = [alone] if alone is not None else regions[i]
            best = None
            for reg in regs:
                r = solve_in(i, reg, cap)
                if r and not r[1]:
                    return r
                if r and (best is None or r[0].size > best[0].size):
                    best = r
            return best


        for i in active_idx:
            r = solve(i, t_max)
            if r:
                results[i] = r

        def score_of(g):
            bad = [j for j in g if j not in results]
            return (len(bad) + sum(1 for j in g if j in results and results[j][2]),
                    sum(1 for j in g if j in results and results[j][1]),
                    -min([results[j][0].size for j in g if j in results] or [0]))

        for g in groups:
            if work[0] > _WORK_LIMIT or (score_of(g)[:1] == (0,) and score_of(g)[1] == 0):
                continue
            best = (score_of(g), {j: (results.get(j), regions[j], styles[j]) for j in g})
            weight0 = {j: weights[j] for j in g}
            for _ in range(4):
                bad = [j for j in g if j not in results or results[j][2]]
                if not bad:

                    sizes = {j: results[j][0].size for j in g if results[j][1]}
                    if not sizes:
                        break
                    bad = [min(sizes, key=sizes.get)]
                for j in bad:
                    weights[j] *= 1.6
                create_regions(self.config, ctx, active_idx, regions, weights, alone=set(g))
                for j in g:
                    results.pop(j, None)
                    styles[j] = self._style(regions[j][0], t_min, t_max)
                    r = solve(j, t_max)
                    if r:
                        results[j] = r
                sc = score_of(g)
                if sc < best[0]:
                    best = (sc, {j: (results.get(j), regions[j], styles[j]) for j in g})
            for j in g:
                weights[j] = weight0[j]
                r, regions[j], styles[j] = best[1][j]
                if r is None:
                    results.pop(j, None)
                else:
                    results[j] = r
            for j in g:
                reports[j].color = "black" if styles[j][0][0] == 0 else "white"
                reports[j].outline = styles[j][1] is not None


        if cfg.uniform and len(results) > 1:
            sizes = sorted(r[0].size for r in results.values() if not r[1])
            if sizes:
                base = max(t_min, sizes[int(cfg.base_percentile * (len(sizes) - 1))])
                for i, (lay, _reduced, _overflow, reg) in list(results.items()):
                    if lay.size > base:
                        r = solve(i, base, reg)
                        if r:
                            results[i] = r


        if cfg.uniform:
            for g in groups:
                tg = [results[j][0].size for j in g if j in results and not results[j][2]]
                if len(tg) > 1:
                    cap_g = max(min(tg), int(min(tg) * 1.25))
                    for j in g:
                        if j in results and results[j][0].size > cap_g:
                            r = solve(j, cap_g, results[j][3])
                            if r:
                                results[j] = r


        for i in active_idx:
            if i not in results:
                results[i] = self._overflow_layout(fs, regions[i][-1], reports[i].text, t_floor, W, H, styles[i])


        img = Image.fromarray(np.ascontiguousarray(clean).copy())
        draw = ImageDraw.Draw(img)
        for i in active_idx:
            lay, reduced, overflow, reg = results[i]
            fill, outline = styles[i]
            sw = self._sw(lay.size, outline is not None) if not overflow else 0
            font = fs.font(lay.size)
            for ln, xc, yb in zip(lay.lines, lay.xc, lay.base):
                w = fs.width(lay.size, ln)
                x = reg.ox + xc - w / 2
                y = reg.oy + yb
                draw.text((round(x), round(y)), ln, font=font, fill=fill, anchor="ls",
                          stroke_width=sw, stroke_fill=outline if outline is not None else fill)
            inf = reports[i]
            inf.size = lay.size
            inf.lines = list(lay.lines)
            inf.hyphens = lay.hyphens
            inf.reduced = reduced or overflow
            inf.overflowed = overflow
            inf.axis = reg.ox + lay.axis
            top, bot = fs.ink(lay.size, inf.text)
            inf.center = (inf.axis, reg.oy + (lay.base[0] - top + lay.base[-1] + bot) / 2)
            inf.margin = lay.margin
        active_reports = [reports[i] for i in active_idx]
        points = (sum(1 for x in active_reports if x.overflowed),
                  sum(1 for x in active_reports if x.reduced) + sum(x.hyphens for x in active_reports),
                  -sum(x.size for x in active_reports))
        return np.array(img), reports, points

    def _sw(self, size: int, with_outline: bool) -> int:
        return max(1, int(round(size * self.config.outline_rel))) if with_outline else 0

    def _style(self, reg: _Region, t_min: int, t_max: int):
        lum = reg.lum
        black, white = (0, 0, 0), (255, 255, 255)
        if lum is None or lum.size == 0:
            return black, None
        mean_lum = float(lum.mean())
        p5, p95 = np.percentile(lum, [5, 95])
        dark = mean_lum < 118
        fill = white if dark else black
        outline = None
        if (p95 - p5) > self.config.contrast_threshold:
            outline = black if dark else white
        return fill, outline

    def _overflow_layout(self, fs: FontState, reg: _Region, text: str, t_floor: int, W: int, H: int, style):
        words = text.split()
        h, w = reg.full.shape
        cx, cy = reg.ox + w / 2, reg.oy + h / 2
        scales = (1.0, 1.4, 1.9, 2.6, 3.5, 5.0)
        rects = []
        for k in scales:
            rects.append((max(0, int(cx - w * k / 2)), max(0, int(cy - h * k / 2)),
                          min(W, int(cx + w * k / 2)), min(H, int(cy + h * k / 2))))
        rects.append((0, 0, W, H))
        for size in range(t_floor, 4, -1):
            for (x0, y0, x1, y1) in rects:
                rw, rh = x1 - x0 - 4, y1 - y0 - 4
                lines = self._greedy(fs, words, size, rw)
                lh = max(1, int(round(size * self.config.line_spacing)))
                if lines is not None and len(lines) * lh <= rh:
                    top, bot = fs.ink(size, text)
                    height = top + bot + (len(lines) - 1) * lh
                    yb0 = (y0 + y1) / 2 - height / 2 + top
                    lay = _Layout(
                        size, lines, [(x0 + x1) / 2 - reg.ox] * len(lines),
                        [yb0 - reg.oy + k * lh for k in range(len(lines))], 0.0,
                        sum(1 for line in lines if line.endswith("-")), (x0 + x1) / 2 - reg.ox)
                    return lay, True, True, reg
        size = 5
        lines = self._greedy(fs, words, size, max(10, W - 4)) or words
        lh = max(1, int(round(size * self.config.line_spacing)))
        lay = _Layout(size, lines, [W / 2 - reg.ox] * len(lines),
                      [6 + k * lh - reg.oy for k in range(len(lines))], 0.0, 0, W / 2 - reg.ox)
        return lay, True, True, reg

    @staticmethod
    def _greedy(fs, words, size, width):
        hw = fs.width(size, "-")
        pieces = []
        for p in words:
            if fs.width(size, p) <= width:
                pieces.append((p, False))
                continue
            sub = []
            for t in hyphen_pieces(p, fs.language.syllables):
                while len(t) > 1 and fs.width(size, t) + hw > width:
                    k = len(t) - 1
                    while k > 1 and fs.width(size, t[:k]) + hw > width:
                        k -= 1
                    sub.append(t[:k])
                    t = t[k:]
                sub.append(t)
            for k, t in enumerate(sub):
                pieces.append((t, k < len(sub) - 1))
        lines: list[str] = []
        cur = ""
        prev_g = False
        for t, g in pieces:
            cand = t if not cur else (cur + t if prev_g else cur + " " + t)
            if cur and fs.width(size, cand) + (hw if g else 0) > width:
                lines.append(cur + ("-" if prev_g else ""))
                cur = t
            else:
                cur = cand
            prev_g = g
        if cur:
            lines.append(cur)
        return lines


def create(ctx: BuildContext) -> ClassicTypesetter:
    return ClassicTypesetter(ctx.parse_options(TypesetterConfig), ctx.language)
