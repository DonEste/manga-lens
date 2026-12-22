"""Draws the same Spanish lines in speech bubbles with several fonts, one row per font, to compare lettering.

    python bench/font_sheet.py out.png "Bahnschrift=C:/Windows/Fonts/bahnschrift.ttf" "Comic Neue=ComicNeue-Bold.ttf"
"""
from __future__ import annotations

import sys
import textwrap

from PIL import Image, ImageDraw, ImageFont

LINES = ["¡¿Hasta ahí puedes saber?!", "Tengo que buscar un lugar para pasar la noche...",
         "¡Los globos no flotan sin helio! Además, ¿por qué una cámara desechable?"]
WIDTH, ROW, BUBBLE_W, BUBBLE_H = 1500, 300, 440, 220


def bubble(draw: ImageDraw.ImageDraw, x: int, y: int, text: str, font_path: str) -> None:
    draw.ellipse([x, y, x + BUBBLE_W, y + BUBBLE_H], fill="white", outline="black", width=3)
    text = text.upper()
    for size in range(40, 12, -1):
        font = ImageFont.truetype(font_path, size)
        for width in range(40, 5, -1):
            lines = textwrap.wrap(text, width)
            height = len(lines) * size * 1.12
            if (max(draw.textlength(ln, font=font) for ln in lines) <= BUBBLE_W * 0.74
                    and height <= BUBBLE_H * 0.68):
                y0 = y + (BUBBLE_H - height) / 2 + size * 0.85
                for i, ln in enumerate(lines):
                    draw.text((x + BUBBLE_W / 2, y0 + i * size * 1.12), ln, font=font, fill="black", anchor="ms")
                return


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    out, fonts = sys.argv[1], [arg.split("=", 1) for arg in sys.argv[2:]]
    img = Image.new("RGB", (WIDTH, ROW * len(fonts)), "#d9d9d9")
    draw = ImageDraw.Draw(img)
    label = ImageFont.load_default(size=22)
    for r, (name, path) in enumerate(fonts):
        draw.text((20, r * ROW + 10), name, font=label, fill="#202020")
        for c, line in enumerate(LINES):
            bubble(draw, 20 + c * (BUBBLE_W + 30), r * ROW + 50, line, path)
    img.save(out)


if __name__ == "__main__":
    main()
