"""Typesetter: syllabification, placement inside bubbles, line fitting, fonts and timing. Synthetic pages only."""
from __future__ import annotations

import copy
import os
import re
import sys
import time
import unittest

import numpy as np
from scipy import ndimage as ndi

from manga_lens.errors import FontNotFoundError
from manga_lens.languages.es import syllables
from manga_lens.types import Block, Box
from manga_lens.typesetters.classic import ClassicTypesetter
from manga_lens.typesetters.config import TypesetterConfig
from manga_lens.typesetters.fonts import BUILTIN, resolve_fonts

from .helpers import SPANISH_CHARS, join_lines, real_font_available, real_font_config


def page(w=830, h=1170, value=255):
    return np.full((h, w, 3), value, np.uint8)


def ellipse_mask(w, h, cx, cy, a, b):
    yy, xx = np.mgrid[0:h, 0:w]
    return (((xx - cx) / a) ** 2 + ((yy - cy) / b) ** 2 <= 1).astype(np.uint8) * 255


def ellipse_block(w, h, cx, cy, a, b, target, **kw):
    m = ellipse_mask(w, h, cx, cy, a, b)
    return Block(box=Box(int(cx - a / 3), int(cy - b / 3), int(2 * a / 3), int(2 * b / 3)),
                  bubble=Box(int(cx - a), int(cy - b), int(2 * a), int(2 * b)), bubble_mask=m, target=target, **kw)


def painted(before, after):
    return np.any(before != after, axis=2)


def words(text):
    return re.findall(r"[^\s]+", text)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.comp = ClassicTypesetter(real_font_config())
        cls.comp.load()


class TestSyllables(unittest.TestCase):
    def test_syllable_division(self):
        cases = {
            "entiendes": ["en", "tien", "des"], "transporte": ["trans", "por", "te"],
            "construir": ["cons", "truir"], "perro": ["pe", "rro"], "calle": ["ca", "lle"],
            "muchacho": ["mu", "cha", "cho"], "lluvia": ["llu", "via"], "aire": ["ai", "re"],
            "país": ["pa", "ís"], "tío": ["tí", "o"], "continuo": ["con", "ti", "nuo"],
            "queso": ["que", "so"], "guerra": ["gue", "rra"], "pingüino": ["pin", "güi", "no"],
            "instante": ["ins", "tan", "te"], "hoy": ["hoy"], "oiga": ["oi", "ga"],
            "ahí": ["a", "hí"], "teatro": ["te", "a", "tro"], "problema": ["pro", "ble", "ma"],
            "ciudad": ["ciu", "dad"], "murciélago": ["mur", "cié", "la", "go"],
        }
        for pal, expected in cases.items():
            self.assertEqual(syllables(pal), expected, pal)

    def test_syllables_join_back_into_the_word(self):
        for pal in ["extraordinariamente", "desafortunadamente", "ñoño", "anticonstitucionalmente"]:
            self.assertEqual("".join(syllables(pal)), pal)


@unittest.skipUnless(real_font_available(), "needs a real font (Bahnschrift, DejaVu Sans or Arial)")
class TestFont(Base):
    def test_the_chosen_font_covers_spanish(self):
        font = self.comp._fonts(self.comp.language)[0]
        self.assertIsNotNone(font.path)
        missing = [c for c in SPANISH_CHARS if not font.supports(c)]
        self.assertEqual(missing, [], font.path)

    def test_a_missing_path_falls_back_to_another_font(self):
        c = ClassicTypesetter(TypesetterConfig(font=r"C:\no\such\font.ttf"))
        c.load()
        self.assertIsNotNone(c.font_path)
        self.assertTrue(os.path.isfile(c.font_path))

    def test_the_font_path_is_configurable(self):
        path = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arialbd.ttf")
        if not os.path.isfile(path):
            self.skipTest("arialbd.ttf is not installed")
        c = ClassicTypesetter(TypesetterConfig(font=path))
        c.load()
        self.assertEqual(c.font_path, path)

    def test_builtin_font_always_works(self):
        c = ClassicTypesetter(TypesetterConfig(font=BUILTIN))
        c.load()
        self.assertIsNone(c.font_path)
        out, info = c.compose_with_report(page(), [ellipse_block(830, 1170, 415, 585, 300, 200, "Hola mundo")])
        self.assertTrue(painted(page(), out).any())

    def test_no_font_available_is_a_clear_error(self):
        from unittest import mock
        with mock.patch("manga_lens.typesetters.fonts.find_font_file", return_value=None):
            with self.assertRaises(FontNotFoundError) as ctx:
                resolve_fonts(TypesetterConfig())
        self.assertIn("font", str(ctx.exception))

    def test_spanish_characters_are_drawn(self):
        img = page()
        b = ellipse_block(830, 1170, 415, 585, 300, 200, "¿Qué? ¡Sí! Ñandú, pingüino… «hola» — adiós")
        out, inf = self.comp.compose_with_report(img, [b])
        self.assertEqual(inf[0].substitutions, [])
        self.assertTrue(painted(img, out).any())
        txt = join_lines(inf[0].lines)
        for ch in "¿¡Ñ…—«»":
            self.assertIn(ch, txt)

    def test_characters_without_a_glyph_are_replaced(self):
        img = page()
        b = ellipse_block(830, 1170, 415, 585, 300, 200, "Hola 漢字 mundo")
        out, inf = self.comp.compose_with_report(img, [b])
        self.assertTrue(inf[0].substitutions)
        self.assertNotIn("漢", inf[0].text)
        self.assertFalse(inf[0].overflowed)


class TestInsideMask(Base):
    def check(self, img, blocks, name=""):
        out, inf = self.comp.compose_with_report(img, blocks)
        changed = painted(img, out)
        for _i, b in enumerate(blocks):
            if not b.target:
                continue
        union = np.zeros(img.shape[:2], bool)
        for b in blocks:
            union |= b.bubble_mask > 0
        outside = changed & ~union
        self.assertEqual(int(outside.sum()), 0, f"{name}: {int(outside.sum())} px outside the mask")
        return out, inf

    def test_text_fits_inside_an_ellipse(self):
        img = page()
        texts = ["¡Ya te dije que no lo sé!", "Hola", "Esto es una frase bastante más larga de lo normal para ver cómo se reparte",
                  "No."]
        for t in texts:
            b = ellipse_block(830, 1170, 415, 585, 150, 220, t)
            out, inf = self.check(img, [b], t)
            self.assertFalse(inf[0].overflowed)

    def test_every_word_is_kept_whole(self):
        img = page()
        t = "¿De verdad crees que podrás encontrarlo antes de que anochezca? Nadie ha vuelto de allí."
        b = ellipse_block(830, 1170, 415, 585, 190, 260, t)
        out, inf = self.check(img, [b])
        self.assertEqual(join_lines(inf[0].lines), inf[0].text)
        self.assertEqual(words(inf[0].text), words(t.upper()))

        self.assertEqual(inf[0].hyphens, 0)
        for ln in inf[0].lines:
            self.assertFalse(ln.endswith("-"))

    def test_irregular_bubble_with_a_tail(self):
        img = page()
        m = ellipse_mask(830, 1170, 415, 500, 170, 200)
        m[700:800, 400:430] = 255
        for y in range(700, 800):
            m[y, 400:430 - (y - 700) // 5] = 255
        b = Block(box=Box(350, 420, 110, 160), bubble=Box(245, 300, 340, 500), bubble_mask=m,
                   target="Eso es lo que tú crees, pero la verdad es muy distinta")
        self.check(img, [b])

    def test_a_bubble_given_only_as_a_box_uses_an_ellipse(self):
        img = page()
        b = Block(box=Box(350, 500, 100, 160), bubble=Box(250, 400, 300, 360), target="¡Cuidado con el perro!")
        out, inf = self.comp.compose_with_report(img, [b])
        ys, xs = np.nonzero(painted(img, out))
        g = b.bubble
        yy, xx = ys, xs
        cx, cy = g.x + g.width / 2, g.y + g.height / 2
        r = ((xx - cx) / (g.width / 2)) ** 2 + ((yy - cy) / (g.height / 2)) ** 2
        self.assertLessEqual(float(r.max()), 1.0)
        self.assertFalse(inf[0].overflowed)

    def test_narrow_bubble(self):
        img = page()
        b = ellipse_block(830, 1170, 415, 585, 45, 300, "No lo sé, de verdad que no lo sé")
        out, inf = self.check(img, [b])
        self.assertEqual(words(inf[0].text), words("NO LO SÉ, DE VERDAD QUE NO LO SÉ"))

    def test_bubble_at_the_page_edge(self):
        img = page()
        for cx, cy in [(30, 40), (800, 40), (30, 1140), (810, 600), (415, 20)]:
            b = ellipse_block(830, 1170, cx, cy, 130, 150, "¡No puede ser! ¿Dónde está?")
            self.check(img, [b], f"{cx},{cy}")

    def test_several_blocks_in_one_bubble(self):
        img = page()
        m = ellipse_mask(830, 1170, 415, 585, 280, 200)
        b1 = Block(box=Box(520, 500, 60, 160), bubble=Box(135, 385, 560, 400), bubble_mask=m, target="Primero esto")
        b2 = Block(box=Box(250, 500, 60, 160), bubble=Box(135, 385, 560, 400), bubble_mask=m, target="Luego aquello")
        out, inf = self.comp.compose_with_report(img, [b1, b2])
        ch = painted(img, out)
        self.assertEqual(int((ch & ~(m > 0)).sum()), 0)

        ys, xs = np.nonzero(ch)
        self.assertTrue(xs.min() < 415 < xs.max())


    def test_blocks_do_not_overwrite_each_others_bubble(self):
        img = page()
        m = ellipse_mask(830, 1170, 415, 585, 160, 230)
        m2 = m.copy()
        g = Box(255, 355, 320, 460)
        b1 = Block(box=Box(480, 450, 50, 140), bubble=g, bubble_mask=m, target="Puedo saberlo más o menos por la voz")
        b2 = Block(box=Box(400, 480, 50, 120), bubble=g, bubble_mask=m2, target="Comparado con tu altura, tu peso es excesivo")
        out, inf = self.comp.compose_with_report(img, [b1, b2])
        both = painted(img, out)
        self.assertEqual(int((both & ~(m > 0)).sum()), 0)
        for i in inf:
            self.assertFalse(i.overflowed)

        y1 = np.nonzero(painted(img, out).any(axis=1))[0]
        self.assertGreater(len(y1), 0)
        l1, l2 = inf[0].lines, inf[1].lines
        self.assertTrue(l1 and l2)


class TestCuts(Base):
    def test_without_split_words_a_reasonable_bubble_fits(self):
        img = page()
        for t in ["Seguro que se alegró mucho cuando lo vio", "Entiendes lo que te digo, ¿verdad?",
                  "Comparado con tu altura, tu peso es un poco excesivo"]:
            b = ellipse_block(830, 1170, 415, 585, 130, 200, t)
            _, inf = self.comp.compose_with_report(img, [b])
            self.assertEqual(inf[0].hyphens, 0, t)

    def test_hyphenation_only_when_a_word_does_not_fit(self):
        img = page()
        t = "Es una situación extraordinariamente desafortunada"
        b = ellipse_block(830, 1170, 415, 585, 70, 120, t)
        out, inf = self.comp.compose_with_report(img, [b])
        i = inf[0]
        self.assertEqual(words(join_lines(i.lines)), words(i.text))
        for k, ln in enumerate(i.lines[:-1]):
            if ln.endswith("-"):
                sig = i.lines[k + 1].split(" ")[0]
                left = ln[:-1].split(" ")[-1]
                pal = (left + sig)
                syls = syllables(pal)
                acc = ""
                boundaries = set()
                for s in syls:
                    acc += s
                    boundaries.add(len(acc))
                self.assertIn(len(left), boundaries, f"{left}-{sig}")

    def test_a_punctuation_mark_never_stands_alone(self):
        img = page()
        for t in ["Hola mundo cruel ... ¿en serio?", "No — dijo él — no lo haré jamás de los jamases"]:
            for a in (70, 90, 120, 170):
                b = ellipse_block(830, 1170, 415, 585, a, 190, t)
                _, inf = self.comp.compose_with_report(img, [b])
                for ln in inf[0].lines:
                    self.assertTrue(any(c.isalnum() for c in ln), repr(ln))

    def test_lines_are_balanced(self):
        img = page()
        b = ellipse_block(830, 1170, 415, 585, 200, 200, "Ya te dije que no lo sé así que deja de preguntarme")
        _, inf = self.comp.compose_with_report(img, [b])
        ls = inf[0].lines
        if len(ls) > 1:
            self.assertGreater(min(len(x) for x in ls[:-1]), 0.4 * max(len(x) for x in ls))


class TestEdges(Base):
    def test_a_very_long_text_is_not_skipped(self):
        img = page()


        t = " ".join(["Esto sigue y sigue sin parar"] * 30)
        b = ellipse_block(830, 1170, 415, 585, 120, 160, t)
        out, inf = self.comp.compose_with_report(img, [b])
        i = inf[0]
        self.assertTrue(i.reduced)
        self.assertEqual(words(join_lines(i.lines)), words(i.text))
        self.assertEqual(len(words(i.text)), len(words(t)))
        self.assertTrue(painted(img, out).any())

    def test_a_huge_text_always_fits_on_the_page(self):
        img = page()
        t = " ".join(["supercalifragilisticoespialidoso"] * 60)
        b = ellipse_block(830, 1170, 415, 585, 60, 80, t)
        out, inf = self.comp.compose_with_report(img, [b])
        i = inf[0]
        self.assertTrue(i.overflowed or i.reduced)
        self.assertEqual("".join(join_lines(i.lines).split()), "".join(i.text.split()))

    def test_letter_size_follows_the_bubble(self):
        img = page()
        for t in ["a", "¡", "?", "…", "Ñ"]:
            b = ellipse_block(830, 1170, 415, 585, 100, 100, t)
            out, inf = self.comp.compose_with_report(img, [b])
            self.assertTrue(painted(img, out).any(), t)
            self.assertLessEqual(inf[0].size, round(0.03 * 1170))

    def test_empty_text_draws_nothing(self):
        img = page()
        for t in ["", "   ", "\n\t"]:
            b = ellipse_block(830, 1170, 415, 585, 100, 100, t)
            out, inf = self.comp.compose_with_report(img, [b])
            self.assertTrue(np.array_equal(out, img))
            self.assertTrue(inf[0].omitted)

    def test_no_blocks_returns_the_page(self):
        img = page()
        out = self.comp.compose(img, []).image
        self.assertTrue(np.array_equal(out, img))

    def test_block_without_bubble_or_mask(self):
        img = page()
        b = Block(box=Box(300, 300, 60, 150), target="Ya te dije que no")
        out, inf = self.comp.compose_with_report(img, [b])
        ys, xs = np.nonzero(painted(img, out))
        self.assertGreater(len(ys), 0)
        self.assertGreaterEqual(xs.min(), 0)
        self.assertLess(xs.max(), 830)

        self.assertLess(xs.max() - xs.min(), 60 * 3)

    def test_without_a_bubble_text_neither_covers_neighbours_nor_leaves_the_page(self):
        img = page(400, 300)
        a = Block(box=Box(5, 100, 60, 120), target="Esto es un texto bastante largo")
        b = Block(box=Box(70, 100, 60, 120), target="Y esto otro igual de largo")
        empty_b = Block(box=b.box, target="")
        empty_a = Block(box=a.box, target="")
        out, inf = self.comp.compose_with_report(img, [a, b])
        self.assertEqual(out.shape, img.shape)
        pa = painted(img, self.comp.compose(img, [a, empty_b]).image)
        pb = painted(img, self.comp.compose(img, [empty_a, b]).image)
        ys, xs = np.nonzero(pa | pb)
        self.assertGreaterEqual(xs.min(), 0)
        self.assertLess(xs.max(), 400)

        self.assertEqual(int(pa[:, 70:130].sum()), 0)
        self.assertEqual(int(pb[:, 5:65].sum()), 0)

    def test_a_cropped_mask_equals_a_full_page_mask(self):
        img = page()
        full = ellipse_block(830, 1170, 415, 585, 120, 160, "Esto es una prueba de globo recortado")
        g = full.bubble
        cropped = Block(box=full.box, bubble=g, target=full.target,
                           bubble_mask=full.bubble_mask[g.y:g.y + g.height, g.x:g.x + g.width].copy())
        self.assertEqual(cropped.bubble_mask.shape, (g.height, g.width))
        a = self.comp.compose(img, [full]).image
        b = self.comp.compose(img, [cropped]).image
        self.assertTrue(np.array_equal(a, b))

    @unittest.skipUnless(real_font_available(), "tuned for a bold system font")
    def test_dark_background_gets_white_text(self):
        img = page(830, 1170, 15)
        m = ellipse_mask(830, 1170, 415, 585, 200, 200)
        b = Block(box=Box(350, 520, 100, 130), bubble=Box(215, 385, 400, 400), bubble_mask=m, target="No me mires así")
        out, inf = self.comp.compose_with_report(img, [b])
        ch = painted(img, out)
        self.assertTrue(ch.any())
        self.assertGreater(float(out[ch].mean()), 200)
        self.assertEqual(inf[0].color, "white")

    @unittest.skipUnless(real_font_available(), "tuned for a bold system font")
    def test_light_background_gets_black_text(self):
        img = page()
        b = ellipse_block(830, 1170, 415, 585, 200, 200, "Buenos días")
        out, inf = self.comp.compose_with_report(img, [b])
        ch = painted(img, out)
        self.assertLess(float(out[ch].mean()), 60)
        self.assertEqual(inf[0].color, "black")
        self.assertFalse(inf[0].outline)

    def test_a_busy_background_gets_an_outline(self):
        img = page()
        img[:, :415] = 20
        b = ellipse_block(830, 1170, 415, 585, 200, 200, "Fondo partido en dos")
        _, inf = self.comp.compose_with_report(img, [b])
        self.assertTrue(inf[0].outline)

    def test_upper_case_is_configurable(self):
        img = page()
        b = ellipse_block(830, 1170, 415, 585, 200, 200, "Hola, ¿qué tal?")
        _, i1 = ClassicTypesetter(real_font_config()).compose_with_report(img, [b])
        _, i2 = ClassicTypesetter(TypesetterConfig(uppercase=False)).compose_with_report(img, [b])
        self.assertEqual(i1[0].text, "HOLA, ¿QUÉ TAL?")
        self.assertEqual(i2[0].text, "Hola, ¿qué tal?")

    def test_sizes_are_similar_across_the_page(self):
        img = page()
        bl = [ellipse_block(830, 1170, 200, 200, 110, 140, "Sí."),
              ellipse_block(830, 1170, 620, 200, 110, 140, "Hoy no tengo ganas de hablar de eso"),
              ellipse_block(830, 1170, 200, 700, 110, 140, "No"),
              ellipse_block(830, 1170, 620, 700, 110, 140, "Después de tanto tiempo por fin volvemos a vernos")]
        _, inf = self.comp.compose_with_report(img, bl)
        t = [i.size for i in inf]
        self.assertLessEqual(max(t) / min(t), 2.0, t)


class TestInputAndRepeatability(Base):
    def test_the_input_page_is_not_modified(self):
        img = page()
        img[::7] = 200
        b = [ellipse_block(830, 1170, 415, 585, 200, 200, "Probando esto"),
             Block(box=Box(10, 10, 50, 100), target="Sin globo")]
        img0 = img.copy()
        b0 = copy.deepcopy(b)
        out = self.comp.compose(img, b).image
        self.assertTrue(np.array_equal(img, img0))
        self.assertFalse(np.shares_memory(out, img))
        for x, y in zip(b, b0):
            self.assertEqual(x.target, y.target)
            self.assertEqual(x.box, y.box)
            self.assertEqual(x.bubble, y.bubble)
            self.assertTrue(np.array_equal(x.bubble_mask, y.bubble_mask) if x.bubble_mask is not None else y.bubble_mask is None)

    def test_output_is_repeatable(self):
        img = page()
        b = [ellipse_block(830, 1170, 300, 400, 150, 200, "Ya te dije que no lo sé, ¿verdad?"),
             ellipse_block(830, 1170, 600, 800, 150, 200, "¡Ese tipo de deuda no existe!")]
        r1 = self.comp.compose(img, b).image
        r2 = self.comp.compose(img, b).image
        r3 = ClassicTypesetter(real_font_config()).compose(img, copy.deepcopy(b)).image
        self.assertTrue(np.array_equal(r1, r2))
        self.assertTrue(np.array_equal(r1, r3))

    def test_output_is_uint8_rgb_of_the_same_size(self):
        img = page(500, 700)
        out = self.comp.compose(img, [ellipse_block(500, 700, 250, 350, 100, 120, "Hola")]).image
        self.assertEqual(out.shape, img.shape)
        self.assertEqual(out.dtype, np.uint8)


def distancia_al_exterior(mask):
    return ndi.distance_transform_edt(np.pad(mask > 0, 1))[1:-1, 1:-1]


def row_bands(changed):
    rows = changed.any(axis=1)
    res, begin = [], None
    for y, v in enumerate(rows):
        if v and begin is None:
            begin = y
        if not v and begin is not None:
            res.append((begin, y))
            begin = None
    if begin is not None:
        res.append((begin, len(rows)))
    return res


def line_centers(changed):
    out = []
    for y0, y1 in row_bands(changed):
        xs = np.nonzero(changed[y0:y1].any(axis=0))[0]
        out.append((xs.min() + xs.max() + 1) / 2)
    return out


def union_mask(blocks, W, H):
    u = np.zeros((H, W), bool)
    for b in blocks:
        if b.bubble_mask is None or b.bubble is None:
            continue
        g, m = b.bubble, b.bubble_mask > 0
        if m.shape[:2] == (H, W):
            u |= m
            continue
        if m.shape[:2] != (g.height, g.width):
            continue
        y0, x0 = max(0, g.y), max(0, g.x)
        sub = m[y0 - g.y:, x0 - g.x:][:H - y0, :W - x0]
        u[y0:y0 + sub.shape[0], x0:x0 + sub.shape[1]] |= sub
    return u


def block_with_mask(m, box, target, **kw):
    ys, xs = np.nonzero(m)
    g = Box(int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))
    return Block(box=Box(*box), bubble=g, bubble_mask=m[g.y:g.y + g.height, g.x:g.x + g.width].copy(), target=target, **kw)


def dumbbell_bubble(W=830, H=1170, cy=585, cxa=250, cxb=520, a=110, b=130, neck=60):
    m = ellipse_mask(W, H, cxa, cy, a, b) | ellipse_mask(W, H, cxb, cy, a, b)
    m[cy - neck // 2:cy + neck // 2, cxa:cxb] = 255
    return m


TEXTS_WITHOUT_ACCENTS = ["ya te dije que no lo se asi que deja de preguntarme", "hoy no tengo ganas de hablar de eso con nadie",
                     "urgente mensaje urgente", "solo una cosa mas por favor", "no"]
SHAPES = [(415, 585, 120, 200), (300, 400, 150, 160), (600, 800, 100, 230), (200, 900, 90, 120)]


class TestCommonAxis(Base):

    def check_axis(self, img, b, name=""):
        out, inf = self.comp.compose_with_report(img, [b])
        i = inf[0]
        changed = painted(img, out)
        if len(i.lines) < 2:
            return i
        centers = line_centers(changed)
        self.assertEqual(len(centers), len(i.lines), f"{name}: líneas {i.lines}")
        tol = max(3.0, 0.14 * i.size)
        for c in centers:
            self.assertLessEqual(abs(c - i.axis), tol, f"{name}: centros {centers} eje {i.axis}")
        self.assertLessEqual(max(centers) - min(centers), 2 * tol, name)
        return i

    def test_different_ellipses(self):
        img = page()
        for t in TEXTS_WITHOUT_ACCENTS:
            for cx, cy, a, bb in SHAPES:
                self.check_axis(img, ellipse_block(830, 1170, cx, cy, a, bb, t), f"{t[:12]} {a}x{bb}")

    def test_asymmetric_bubble_with_a_tail(self):
        img = page()
        m = ellipse_mask(830, 1170, 415, 500, 170, 200)
        for y in range(700, 800):
            m[y, 400:430 - (y - 700) // 5] = 255
        b = Block(box=Box(350, 420, 110, 160), bubble=Box(245, 300, 340, 500), bubble_mask=m,
                   target="ya te dije que no lo se asi que deja de preguntarme tantas cosas")
        self.check_axis(img, b, "cola")

    def test_bubble_cut_by_the_page_edge(self):
        img = page()
        for cx in (10, 820):
            b = ellipse_block(830, 1170, cx, 585, 120, 170, "ya te dije que no lo se asi que deja de preguntarme")
            self.check_axis(img, b, f"borde {cx}")

    def test_lines_were_not_skewed_before(self):

        img = page()
        yy, xx = np.mgrid[0:1170, 0:830]
        m = ((xx >= 300) & (xx < 300 + (yy - 300) * 0.5) & (yy >= 300) & (yy < 760)).astype(np.uint8) * 255
        b = block_with_mask(m, (360, 520, 60, 120), "ya te dije que no lo se asi que deja de preguntarme")
        i = self.check_axis(img, b, "cuña")
        self.assertGreaterEqual(len(i.lines), 2)


class TestMarginAndPlacement(Base):

    def check_margin(self, img, blocks, name=""):
        out, inf = self.comp.compose_with_report(img, blocks)
        H, W = img.shape[:2]
        union = union_mask(blocks, W, H)
        changed = painted(img, out)
        self.assertEqual(int((changed & ~union).sum()), 0, name)
        d = distancia_al_exterior(union)
        min_size = min(i.size for i in inf if not i.omitted)
        minimum_ = float(d[changed].min())
        self.assertGreaterEqual(minimum_, 0.3 * min_size, f"{name}: margen {minimum_:.1f} px con letra {min_size}")
        return out, inf

    def test_margin_in_ellipses_and_irregular_shapes(self):
        img = page()
        for t in TEXTS_WITHOUT_ACCENTS + ["¡Mensaje urgente!", "¿Qué pasa? ¿Te duele el estómago?"]:
            for cx, cy, a, bb in SHAPES:
                self.check_margin(img, [ellipse_block(830, 1170, cx, cy, a, bb, t)], f"{t[:12]} {a}x{bb}")

    def test_margin_in_a_bubble_cut_by_the_page_edge(self):
        img = page()
        for cx, cy in [(5, 585), (825, 585), (415, 5), (415, 1165), (5, 5)]:
            b = ellipse_block(830, 1170, cx, cy, 130, 170, "¡No puede ser! ¿Dónde está?")
            out, inf = self.check_margin(img, [b], f"{cx},{cy}")

            x, y = inf[0].center
            self.assertTrue(0 < x < 830 and 0 < y < 1170)

    def test_margin_in_a_bubble_cut_by_a_panel(self):

        img = page()
        m = ellipse_mask(830, 1170, 415, 585, 170, 150)
        m[:, 480:] = 0
        b = block_with_mask(m, (330, 520, 60, 130), "¡Mensaje urgente! ¿Me oyes?")
        out, inf = self.check_margin(img, [b], "viñeta")
        self.assertLess(inf[0].axis, 480 - 0.3 * inf[0].size)

    def test_margin_grows_with_the_letter_size(self):

        img = page()
        m1 = []
        for a, bb in ((70, 90), (110, 150), (190, 250)):
            b = ellipse_block(830, 1170, 415, 585, a, bb, "Hola")
            out, inf = self.check_margin(img, [b], f"{a}x{bb}")
            m1.append(inf[0].size)
        self.assertEqual(m1, sorted(m1))

    def test_text_is_centred_near_the_original_text_or_the_bubble_centre(self):
        img = page()
        cases = [(415, 585, 120, 200, 0, -90), (415, 585, 120, 200, 0, 70), (415, 585, 160, 120, 60, 0),
                 (415, 585, 90, 250, 0, -140)]
        for cx, cy, a, bb, dx, dy in cases:
            m = ellipse_mask(830, 1170, cx, cy, a, bb)
            box = (cx + dx - 25, cy + dy - 40, 50, 80)
            b = block_with_mask(m, box, "Hoy no tengo ganas")
            _, inf = self.comp.compose_with_report(img, [b])
            i = inf[0]
            orig = (cx + dx, cy + dy)
            dist = min(np.hypot(i.center[0] - orig[0], i.center[1] - orig[1]),
                       np.hypot(i.center[0] - cx, i.center[1] - cy))
            self.assertLessEqual(dist, 3 * i.size * 1.14, f"{(dx, dy)} centro {i.center} original {orig}")


class TestOneFamilyPerPage(unittest.TestCase):

    def setUp(self):
        d = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        if not (os.path.isfile(os.path.join(d, "comicbd.ttf")) and os.path.isfile(os.path.join(d, "bahnschrift.ttf"))):
            self.skipTest("Comic Sans and Bahnschrift are not installed")
        self.cfg2 = TypesetterConfig(fonts=("comicbd.ttf", "bahnschrift.ttf@700,75"))

    def _translate_page(self, narrow):
        img = page()
        bl = [ellipse_block(830, 1170, 200, 200, 110, 140, "Hoy no tengo ganas de hablar"),
              ellipse_block(830, 1170, 620, 200, 110, 140, "Después de tanto tiempo por fin")]
        if narrow:
            bl.append(ellipse_block(830, 1170, 415, 800, 34, 140, "El objetivo es un demonio maligno que atacó la capital"))
        return img, bl

    def test_a_roomy_page_is_laid_out_as_a_whole(self):
        img, bl = self._translate_page(False)
        _, inf = ClassicTypesetter(self.cfg2).compose_with_report(img, bl)
        self.assertEqual({i.font_name for i in inf}, {"comicbd.ttf"})

    def test_a_narrow_bubble_changes_the_whole_page_not_only_itself(self):
        img, bl = self._translate_page(True)
        _, alone = ClassicTypesetter(TypesetterConfig(fonts=("comicbd.ttf",))).compose_with_report(img, bl)
        def problems(inf):
            return sum(i.hyphens + i.reduced + i.overflowed for i in inf)
        self.assertGreater(problems(alone), 0, "the test needs Comic Sans to be unsuitable for the narrow bubble")
        _, inf = ClassicTypesetter(self.cfg2).compose_with_report(img, bl)
        self.assertEqual(len({i.font_name for i in inf}), 1)
        self.assertEqual({i.font_name for i in inf}, {"bahnschrift.ttf"})
        self.assertLess(problems(inf), problems(alone))

    def test_default_configuration_uses_a_single_font(self):
        img, bl = self._translate_page(True)
        _, inf = ClassicTypesetter(real_font_config()).compose_with_report(img, bl)
        self.assertEqual(len({i.font_name for i in inf}), 1)


class TestBaseSize(Base):

    def test_similar_bubbles_get_the_same_size(self):
        img = page()
        texts = ["No", "Sí, claro que sí", "Hoy no tengo ganas", "Después de tanto tiempo", "¿Seguro que es así?", "Vámonos ya"]
        bl = [ellipse_block(830, 1170, 150 + 260 * (k % 3), 200 + 300 * (k // 3), 110, 140, t) for k, t in enumerate(texts)]
        _, inf = self.comp.compose_with_report(img, bl)
        t = [i.size for i in inf]
        self.assertGreaterEqual(sum(1 for x in t if x == max(t)), len(t) // 2, t)
        self.assertLessEqual(max(t) / min(t), 1.5, t)

    def test_only_the_block_that_does_not_fit_is_reduced(self):
        img = page()
        bl = [ellipse_block(830, 1170, 150 + 260 * (k % 3), 200 + 300 * (k // 3), 110, 140, "Hoy no tengo ganas")
              for k in range(5)]
        bl.append(ellipse_block(830, 1170, 670, 500, 50, 70, "Después de tanto tiempo por fin volvemos a vernos"))
        _, inf = self.comp.compose_with_report(img, bl)
        t = [i.size for i in inf]
        self.assertEqual(len(set(t[:5])), 1, t)
        self.assertLess(t[5], t[0])


class TestLobes(Base):

    def blocks(self, reversed_order=False):
        m = dumbbell_bubble()
        left = block_with_mask(m, (225, 545, 50, 80), "Primero esto otro más largo")
        right = block_with_mask(m, (495, 545, 50, 80), "Luego aquello")
        return (right, left) if reversed_order else (left, right), m

    def check(self, bl, i_izq, i_der):
        img = page()
        out, inf = self.comp.compose_with_report(img, list(bl))
        ch = painted(img, out)
        self.assertEqual(int((ch & ~(union_mask(bl, 830, 1170))).sum()), 0)
        left, right = inf[i_izq], inf[i_der]
        self.assertLess(left.center[0], 385)
        self.assertGreater(right.center[0], 385)
        self.assertLess(abs(left.center[1] - right.center[1]), 0.2 * 260, "no deben apilarse")

        self.assertFalse(ch[:, 372:398].any())
        self.assertTrue(ch[:, :372].any() and ch[:, 398:].any())

    def test_side_by_side_blocks(self):
        bl, _ = self.blocks()
        self.check(bl, 0, 1)

    def test_the_order_of_the_block_list_does_not_matter(self):
        bl, _ = self.blocks(reversed_order=True)
        self.check(bl, 1, 0)

    def test_stacked_lobes(self):
        W, H = 830, 1170
        m = ellipse_mask(W, H, 415, 350, 150, 110) | ellipse_mask(W, H, 415, 700, 150, 110)
        m[350:700, 385:445] = 255
        a = block_with_mask(m, (385, 310, 60, 80), "Un texto bastante más largo que el de abajo, para el lóbulo superior")
        b = block_with_mask(m, (385, 660, 60, 80), "Corto")
        img = page()
        out, inf = self.comp.compose_with_report(img, [a, b])
        self.assertLess(inf[0].center[1], 525)
        self.assertGreater(inf[1].center[1], 525)
        self.assertFalse(painted(img, out)[500:550].any())

    def test_a_lobe_with_two_texts_stacks_the_right_one_first(self):

        m = ellipse_mask(830, 1170, 415, 585, 190, 200)
        left = block_with_mask(m, (340, 500, 50, 170), "Esto se lee en segundo lugar")
        right = block_with_mask(m, (440, 500, 50, 170), "Esto se lee primero")
        _, inf = self.comp.compose_with_report(page(), [left, right])
        self.assertLess(inf[1].center[1], inf[0].center[1])


class TestSplitWords(Base):

    def test_normal_sentences_in_a_narrow_bubble_need_no_hyphens(self):
        img = page()
        phrases = ["¿Qué pasa? ¿Te duele el estómago?", "Aquí, te dejo el baño, descansa un poco.",
                  "Se ha identificado al objetivo como el demonio maligno", "Entendido. Iremos de inmediato.",
                  "El objetivo es un demonio maligno que atacó la capital"]
        for t in phrases:
            b = ellipse_block(830, 1170, 415, 585, 75, 150, t)
            _, inf = self.comp.compose_with_report(img, [b])
            self.assertEqual(inf[0].hyphens, 0, t)
            self.assertGreaterEqual(inf[0].size, 11, t)
            self.assertFalse(inf[0].reduced, t)

    @unittest.skipUnless(sys.platform == "win32", "the bubble is sized for Bahnschrift's condensed letters")
    def test_a_smaller_letter_is_tried_before_splitting_words(self):
        img = page()
        t = "Es extraordinariamente difícil"
        b = ellipse_block(830, 1170, 415, 585, 62, 150, t)
        _, inf = self.comp.compose_with_report(img, [b])
        self.assertEqual(inf[0].hyphens, 0)
        self.assertGreaterEqual(inf[0].size, 11)

    def test_words_are_split_only_if_even_the_minimum_size_does_not_fit(self):
        img = page()
        b = ellipse_block(830, 1170, 415, 585, 38, 150, "Es extraordinariamente difícil")
        _, inf = self.comp.compose_with_report(img, [b])
        self.assertGreaterEqual(inf[0].hyphens, 1)
        self.assertGreaterEqual(inf[0].size, 11)

    def test_the_minimum_size_is_proportional_to_the_page_width(self):
        for W, H in ((830, 1170), (1660, 2340), (415, 585)):
            img = page(W, H)
            b = ellipse_block(W, H, W // 2, H // 2, int(0.2 * W), int(0.2 * H),
                              " ".join(["frase de relleno bastante larga"] * 14))
            _, inf = self.comp.compose_with_report(img, [b])
            self.assertFalse(inf[0].overflowed, (W, H))
            self.assertGreaterEqual(inf[0].size, round(11 * W / 830) - 1 if not inf[0].reduced else 0)


class TestTime(Base):
    def test_a_page_with_17_blocks_is_fast(self):
        W, H = 830, 1170
        img = page(W, H)
        texts = ["¡Ya te dije que no lo sé!", "Comparado con tu altura, tu peso es un poco excesivo",
                  "¿Entiendes lo que te digo?", "Seguro que se alegró mucho", "No.",
                  "Pude dibujar a mi hija antes de que perdiera la vista", "¡Ah!", "Las tres tallas son...",
                  "Puedo saberlo más o menos por la dirección de la voz y el peso de los pasos",
                  "Por eso...", "¿Verdad?", "Ese tipo de deuda no existe", "René...", "Pero aun así...",
                  "Vámonos de aquí antes de que sea tarde", "¡Cuidado!", "Todo irá bien, no te preocupes"]
        bl = []
        for k, t in enumerate(texts):
            col, row = k % 3, k // 3
            bl.append(ellipse_block(W, H, 140 + col * 275, 110 + row * 190, 105, 80, t))

        self.comp.compose(img, bl)
        bests = []
        for _ in range(5):
            t0 = time.perf_counter()
            self.comp.compose(img, bl)
            bests.append(time.perf_counter() - t0)
        ms = min(bests) * 1000
        self.assertLess(ms, 1500, "layout is far slower than expected")

    def test_a_long_text_in_a_shared_bubble_is_fast(self):
        W, H = 830, 1170
        img = page(W, H)
        m = ellipse_mask(W, H, 415, 585, 330, 480)
        g = Box(85, 105, 660, 960)
        long_ = ("Esto es un texto muy largo que no cabe fácilmente y obliga a reducir el tamaño de la letra "
                 "una y otra vez hasta encontrar la mejor solución posible para el globo. ") * 2
        bl = [Block(box=Box(500 - 60 * k, 300, 50, 200), bubble=g, bubble_mask=m, target=long_) for k in range(4)]
        self.comp.compose(img, bl)
        t0 = time.perf_counter()
        out, inf = self.comp.compose_with_report(img, bl)
        ms = (time.perf_counter() - t0) * 1000
        self.assertLess(ms, 1500, "layout is far slower than expected")
        for i in inf:
            self.assertEqual(words(join_lines(i.lines)), words(i.text))

    def test_the_first_call_of_a_new_instance_works(self):
        W, H = 830, 1170
        img = page(W, H)
        bl = [ellipse_block(W, H, 140 + (k % 3) * 275, 110 + (k // 3) * 190, 105, 80, f"Seguro que se alegró mucho {k}")
              for k in range(17)]
        t0 = time.perf_counter()
        result = ClassicTypesetter(real_font_config()).compose(img, bl)
        elapsed = time.perf_counter() - t0
        self.assertEqual(result.image.shape, img.shape)
        self.assertLess(elapsed, 20.0, "a cold typesetter should still lay out a page in seconds")


if __name__ == "__main__":
    unittest.main()
