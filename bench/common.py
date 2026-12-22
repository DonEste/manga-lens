"""Shared pieces of the quality benchmark: where the data lives, metrics and the page list.

The benchmark data (OpenMantra page images and their annotation) is not in the repository. ``fetch_pages.py``
downloads it into ``bench/data`` (or ``$MANGA_LENS_BENCH_DATA``).
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REFERENCES = HERE / "references"

# 20 pages from the five OpenMantra books: (book title, page index).
SELECTION = [
    ("tojime_no_siora", 2), ("tojime_no_siora", 11), ("tojime_no_siora", 8), ("tojime_no_siora", 6),
    ("balloon_dream", 3), ("balloon_dream", 9), ("balloon_dream", 10), ("balloon_dream", 14), ("balloon_dream", 22),
    ("tencho_isoro", 2), ("tencho_isoro", 9), ("tencho_isoro", 12), ("tencho_isoro", 40),
    ("boureisougi", 4), ("boureisougi", 12), ("boureisougi", 13), ("boureisougi", 14),
    ("rasetugari", 13), ("rasetugari", 27), ("rasetugari", 37),
]


def data_dir() -> Path:
    return Path(os.environ.get("MANGA_LENS_BENCH_DATA") or HERE / "data")


def load_reference() -> list[dict]:
    """Pages as ``{"id", "image", "blocks": [{"box": [x, y, w, h], "ja", "en"}]}``; run fetch_pages.py first."""
    p = data_dir() / "reference.json"
    if not p.is_file():
        raise SystemExit(f"{p} not found: run `python bench/fetch_pages.py` first")
    return json.loads(p.read_text(encoding="utf-8"))["pages"]


def load_spanish_references() -> dict[str, str]:
    """``{"<page id>#<block index>": Spanish}``; keys starting with "_" are notes."""
    refs = json.loads((REFERENCES / "es.json").read_text(encoding="utf-8"))
    return {k: v for k, v in refs.items() if not k.startswith("_")}


def normalize_ja(s: str) -> str:
    """Normalisation used for the character error rate (as in JMangaBench): NFKC, no spaces, unified punctuation."""
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", "", s)
    s = s.replace("…", "...").replace("〜", "~").replace("～", "~")
    s = re.sub(r"[.・。、,]+", ".", s)
    return re.sub(r"!+", "!", s)


def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def iou(a, b) -> float:
    """Intersection over union of two ``[x, y, w, h]`` boxes."""
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / (a[2] * a[3] + b[2] * b[3] - inter)


def chrf(hyp: str, ref: str, n: int = 6, beta: float = 2.0) -> float:
    """Character n-gram F-score (chrF, 0-100), case-insensitive, whitespace collapsed."""
    def grams(s, k):
        s = re.sub(r"\s+", " ", s.lower()).strip()
        return Counter(s[i:i + k] for i in range(len(s) - k + 1))

    ps, rs = [], []
    for k in range(1, n + 1):
        h, r = grams(hyp, k), grams(ref, k)
        if not h or not r:
            continue
        m = sum((h & r).values())
        ps.append(m / sum(h.values()))
        rs.append(m / sum(r.values()))
    if not ps:
        return 0.0
    p, r = sum(ps) / len(ps), sum(rs) / len(rs)
    return 0.0 if p + r == 0 else (1 + beta ** 2) * p * r / (beta ** 2 * p + r) * 100


def parse_options(items: list[str] | None) -> dict:
    """``["k=v", ...]`` with JSON values when they parse, strings otherwise."""
    out = {}
    for item in items or []:
        k, v = item.split("=", 1)
        try:
            out[k] = json.loads(v)
        except ValueError:
            out[k] = v
    return out


def results_dir() -> Path:
    d = data_dir() / "results"
    d.mkdir(parents=True, exist_ok=True)
    return d
