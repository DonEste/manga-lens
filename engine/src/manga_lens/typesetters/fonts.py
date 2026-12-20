"""Font lookup (configured font -> Bahnschrift -> DejaVu/Arial/Liberation -> clear error) and glyph measurements."""
from __future__ import annotations

import logging
import os
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ..errors import FontNotFoundError
from ..languages import Language
from ..languages.es import LANGUAGE as SPANISH
from .config import TypesetterConfig

log = logging.getLogger("manga_lens.typesetters.fonts")

# Last resort when neither the configured fonts nor the system's are found: common bold sans-serif families.
FALLBACK_FONTS = (
    "bahnschrift.ttf", "DejaVuSans-Bold.ttf", "arialbd.ttf", "LiberationSans-Bold.ttf", "NotoSans-Bold.ttf",
    "segoeuib.ttf", "Arial Bold.ttf", "Helvetica.ttc",
)
BUILTIN = "builtin"        # Pillow's bundled font: always available, used by the tests

SUBSTITUTIONS = {
    "…": "...", "—": "-", "–": "-", "«": '"', "»": '"', "“": '"', "”": '"',
    "‘": "'", "’": "'", "¿": "?", "¡": "!", "\u00a0": " ", "♡": "<3", "♥": "<3",
    "♪": "~", "♫": "~", "★": "*", "☆": "*", "〜": "~", "～": "~", "・": ".",
    "「": '"', "」": '"', "『": '"', "』": '"', "。": ".", "、": ",", "！": "!", "？": "?",
}


def font_dirs() -> list[Path]:
    dirs: list[Path] = []
    windir = os.environ.get("WINDIR")
    if windir:
        dirs.append(Path(windir) / "Fonts")
    dirs += [Path(p) for p in ("/usr/share/fonts", "/usr/local/share/fonts", "/Library/Fonts",
                               "/System/Library/Fonts", "~/.fonts", "~/.local/share/fonts")]
    return [d.expanduser() for d in dirs]


def find_font_file(name: str) -> Path | None:
    """``name`` is a path, or a file name searched in the system font folders (and one level below them)."""
    p = Path(name)
    if p.is_absolute():
        return p if p.is_file() else None
    for d in font_dirs():
        if not d.is_dir():
            continue
        if (d / name).is_file():
            return d / name
        try:
            subs = [s for s in d.iterdir() if s.is_dir()]
            for s in subs:
                if (s / name).is_file():
                    return s / name
                for s2 in (x for x in s.iterdir() if x.is_dir()):
                    if (s2 / name).is_file():
                        return s2 / name
        except OSError:
            continue
    return None


def _try_state(cfg: TypesetterConfig, spec: str, language: Language) -> FontState | None:
    """``spec`` is ``path-or-name[@axis,axis]`` (variable-font axes, e.g. ``bahnschrift.ttf@700,75``)."""
    name, _, axes = spec.partition("@")
    path = find_font_file(name)
    if path is None:
        return None
    try:
        variation = tuple(float(v) for v in axes.split(",")) if axes else None
        state = FontState(cfg, str(path), variation, language)
        state.font(20)
    except Exception as e:
        log.warning("font %s is unusable: %s", path, e)
        return None
    return state


def resolve_fonts(cfg: TypesetterConfig, language: Language = SPANISH) -> list[FontState]:
    """Candidate fonts in preference order. The typesetter keeps whichever fits the page best (one font per page)."""
    if cfg.font == BUILTIN:
        return [FontState(cfg, None, None, language)]
    states: list[FontState] = []
    if cfg.font:
        state = _try_state(cfg, cfg.font, language)
        if state is None:
            log.warning("configured font %r not found or unusable; falling back", cfg.font)
        else:
            return [state]          # an explicit font replaces the list
    for spec in cfg.fonts:
        state = _try_state(cfg, spec, language)
        if state is not None:
            states.append(state)
    if states:
        return states
    for name in FALLBACK_FONTS:
        state = _try_state(cfg, name, language)
        if state is not None:
            log.warning("none of the configured fonts was found; using %s", state.name)
            return [state]
    raise FontNotFoundError(
        "no usable font found. Set `font = \"/path/to/font.ttf\"` in [typesetter] "
        "(a bold sans-serif that covers the target language; install DejaVu Sans or Arial), or `font = \"builtin\"`.")


_cmap_cache: dict[str, set[int] | None] = {}


def _cmap(path: str) -> set[int] | None:
    if path not in _cmap_cache:
        try:
            from fontTools.ttLib import TTFont
            f = TTFont(path, lazy=True, fontNumber=0)
            _cmap_cache[path] = set(f.getBestCmap().keys())
        except Exception:
            _cmap_cache[path] = None
    return _cmap_cache[path]


def has_glyph(path: str, font: ImageFont.FreeTypeFont, ch: str) -> bool:
    cm = _cmap(path)
    if cm is not None:
        return ord(ch) in cm

    def pix(c):
        im = Image.new("L", (48, 48), 0)
        ImageDraw.Draw(im).text((4, 4), c, font=font, fill=255)
        return im.tobytes()
    return ch.isspace() or pix(ch) != pix("\U0010ffff")


def strip_accents(c: str) -> str:
    d = unicodedata.normalize("NFD", c)
    return "".join(x for x in d if not unicodedata.combining(x))


class FontState:
    """One font (path + optional variable-font axes) with cached measurements for the fitting code."""

    def __init__(self, cfg: TypesetterConfig, path: str | None = None, variation: tuple | None = None,
                 language: Language = SPANISH):
        self.cfg = cfg
        self.language = language
        self.variation = variation
        self.path = path
        self._fonts: dict[int, ImageFont.FreeTypeFont] = {}
        self._widths: dict[tuple[int, str], float] = {}
        self._inks: dict[tuple[int, str], tuple[int, int]] = {}
        self._supported: dict[str, bool] = {}

    @property
    def name(self) -> str:
        return os.path.basename(self.path) if self.path else "pillow-default"

    def missing_glyphs(self) -> str:
        """Characters the target language needs that this font cannot draw (they are substituted)."""
        needed = self.language.required_glyphs
        if self.cfg.uppercase:
            needed += self.language.upper(needed)
        return "".join(sorted({c for c in needed if not self.supports(c)}))


    def font(self, size: int) -> ImageFont.FreeTypeFont:
        f = self._fonts.get(size)
        if f is None:
            if self.path:
                f = ImageFont.truetype(self.path, size)
                if self.variation:
                    f.set_variation_by_axes(list(self.variation))
            else:
                f = ImageFont.load_default(size)
            self._fonts[size] = f
        return f

    def supports(self, ch: str) -> bool:
        r = self._supported.get(ch)
        if r is None:
            if ch.isspace():
                r = True
            elif self.path is None:
                r = ord(ch) < 0x250 and ch not in "…—«»"
            else:
                r = has_glyph(self.path, self.font(24), ch)
            self._supported[ch] = r
        return r

    def normalize(self, text: str) -> tuple[str, list[tuple[str, str]]]:
        if self.cfg.uppercase:
            text = self.language.upper(text)
        subs: list[tuple[str, str]] = []
        out = []
        for ch in text:
            if ch in "\r\n\t":
                ch = " "
            if self.supports(ch):
                out.append(ch)
                continue
            rep = SUBSTITUTIONS.get(ch)
            if rep is None or not all(self.supports(c) for c in rep):
                rep = strip_accents(ch)
                if not rep or not all(self.supports(c) and ord(c) < 0x250 for c in rep):
                    rep = "?"
            subs.append((ch, rep))
            out.append(rep)
        return " ".join("".join(out).split()), subs


    def width(self, size: int, text: str) -> float:
        k = (size, text)
        v = self._widths.get(k)
        if v is None:
            v = self.font(size).getlength(text)
            self._widths[k] = v
        return v

    def ink(self, size: int, text: str) -> tuple[int, int]:
        k = (size, text)
        v = self._inks.get(k)
        if v is None:
            f = self.font(size)
            top = 0
            bot = 0
            for ch in set(text):
                if ch.isspace():
                    continue
                b = f.getbbox(ch, anchor="ls")
                top = max(top, -b[1])
                bot = max(bot, b[3])
            v = (top, bot)
            self._inks[k] = v
        return v
