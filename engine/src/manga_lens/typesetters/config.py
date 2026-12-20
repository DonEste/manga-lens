"""Options of the classic typesetter (the ``[typesetter]`` table of ``config.toml``)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class TypesetterConfig:
    font: str = ""                                  # path, file name, or "builtin"; empty = use `fonts`
    fonts: tuple = ("bahnschrift.ttf@700,75",)      # tried in order; the best-fitting one wins for the page
    uppercase: bool = True
    min_size_rel: float = 11 / 830                  # smallest comfortable size, relative to page width
    max_size_rel: float = 0.030                     # largest size, relative to page height
    floor_size_rel: float = 0.0075                  # absolute minimum when shrinking is unavoidable
    line_spacing: float = 1.14
    margin_rel: float = 0.045
    letter_margin: float = 0.35
    uniform: bool = True                            # keep sizes similar across the page
    base_percentile: float = 0.7
    outline_rel: float = 0.085
    contrast_threshold: float = 70.0
