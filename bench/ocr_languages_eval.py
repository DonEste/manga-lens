"""Measures reading in several languages on lettered bubbles.

    python bench/ocr_languages_eval.py --name hayai --reader hayai --model hayai-ocr-v2.7 [--device cuda]
    python bench/ocr_languages_eval.py --name ppocr --reader ppocr --model pp-ocrv6-medium-rec [--font FILE]

Letters every line of ``references/latin_lines.json`` with several comic-like fonts, upper case and mixed case,
upright and slightly rotated, and reports the character error rate (CER) per language. ``CER (no accents)`` ignores
diacritics, to tell "cannot read this script" from "loses the accents". Case is ignored. The bubbles are synthetic, so
the numbers rank readers; they are not the error rate on scanned comics.
"""
from __future__ import annotations

import argparse
import json
import re
import time
import unicodedata
from pathlib import Path

import numpy as np
from common import REFERENCES, edit_distance, results_dir
from manga_lens.config import StageConfig, load_config
from manga_lens.factory import build_pipeline
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS = ["bahnschrift.ttf", "comicbd.ttf", "arialbi.ttf"]       # shipped with Windows; --font adds more


def fold(s: str, accents: bool = True) -> str:
    s = unicodedata.normalize("NFC", s).casefold().replace("…", "...").replace("’", "'")
    if not accents:
        s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c)).replace("¿", "").replace("¡", "")
    return re.sub(r"\s+", " ", s).replace(" ?", "?").replace(" !", "!").strip()


def letter(text: str, font_path: str, size: int, angle: float) -> np.ndarray:
    font = ImageFont.truetype(font_path, size)
    limit, lines, line = size * 7.5, [], ""
    for word in text.split():
        if line and font.getlength(f"{line} {word}") > limit:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    lines.append(line)
    w, step = int(max(font.getlength(ln) for ln in lines)), int(size * 1.15)
    im = Image.new("L", (w + size * 2, step * len(lines) + size * 2), 255)
    draw = ImageDraw.Draw(im)
    for i, ln in enumerate(lines):
        draw.text((im.width / 2, size + i * step), ln, font=font, fill=10, anchor="ma")
    im = im.rotate(angle, fillcolor=255, resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.6))
    a = np.asarray(im).astype(np.int16) + np.random.default_rng(len(text)).integers(-8, 8, (im.height, im.width))
    return np.repeat(np.clip(a, 0, 255).astype(np.uint8)[..., None], 3, axis=2)


def samples(lines: list[str]):
    for i, text in enumerate(lines):
        for f, font in enumerate(FONTS):
            try:
                yield text, letter(text.upper() if (i + f) % 3 else text, font, 18 + 5 * ((i + f) % 3), (0, 0, -3, 3)[(i + f) % 4])
            except OSError:
                continue


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--reader", default="hayai", help="reader adapter")
    ap.add_argument("--model", default=None)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--font", action="append", default=[], help="one more font file; repeat for each")
    ap.add_argument("--save-crops", type=Path)
    a = ap.parse_args()
    FONTS.extend(a.font)
    cfg = load_config(None)
    if a.reader != cfg.reader.adapter or a.model:
        cfg.reader = StageConfig(a.reader, a.model, {})
    cfg.reader.options.update(device=a.device, precision="fp32" if a.device == "cpu" else "fp16")
    reader = build_pipeline(cfg).reader
    reader.load()
    result = {}
    for lang, lines in json.loads((REFERENCES / "latin_lines.json").read_text(encoding="utf-8")).items():
        if lang.startswith("_"):
            continue
        texts, crops = zip(*samples(lines))
        if a.save_crops:
            a.save_crops.mkdir(parents=True, exist_ok=True)
            for i, c in enumerate(crops[:4]):
                Image.fromarray(c).save(a.save_crops / f"{lang}_{i}.png")
        t0 = time.perf_counter()
        read = reader.read_crops(list(crops))
        seconds = time.perf_counter() - t0
        row = {}
        for key, accents in (("cer", True), ("cer_no_accents", False)):
            pairs = [(fold(t, accents), fold(r, accents)) for t, r in zip(texts, read)]
            row[key] = round(sum(edit_distance(t, r) for t, r in pairs) / sum(len(t) for t, _ in pairs), 4)
        row["ms_per_crop"] = round(seconds / len(crops) * 1000, 1)
        worst = sorted(zip(texts, read), key=lambda p: -edit_distance(fold(p[0]), fold(p[1])))[:6]
        result[lang] = {**row, "worst": worst}
        print(lang, row, flush=True)
    out = results_dir() / f"ocr_languages_{a.name}.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
