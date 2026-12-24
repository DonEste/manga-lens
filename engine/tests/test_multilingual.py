"""Several languages: detection of the page's language, prompts per pair, the languages themselves and both readers."""
from __future__ import annotations

import json
import tempfile
import unicodedata
import unittest
from pathlib import Path

import numpy as np

from manga_lens import languages
from manga_lens.errors import ModelNotFoundError
from manga_lens.languages import detect, prompt_notes
from manga_lens.languages.western import split_syllables
from manga_lens.readers.multilingual import MultilingualReader
from manga_lens.readers.ppocr import join_lines, line_boxes, restore_opening_marks
from manga_lens.translators.llama_json import LlamaJsonTranslator
from manga_lens.translators.prompts import PromptVariant, instruction_for
from manga_lens.translators.text import mentions, sentence_case
from manga_lens.types import WARN, Block, Box, Context

from .test_translator import FakeLlama

LINES = {k: v for k, v in json.loads(
    (Path(__file__).parents[2] / "bench/references/latin_lines.json").read_text(encoding="utf-8")).items() if k[0] != "_"}


def without_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


class TestDetection(unittest.TestCase):
    def test_pages_of_every_latin_language_even_in_capitals_and_without_accents(self):
        for code, lines in LINES.items():
            for start in range(0, 12, 3):
                page = lines[start:start + 3]
                for form in (page, [x.upper() for x in page], [without_accents(x) for x in page]):
                    self.assertEqual(detect.page_language(form), code, form)

    def test_asian_scripts(self):
        self.assertEqual(detect.page_language(["お前はもう死んでいる", "何！？"]), "ja")
        self.assertEqual(detect.page_language(["你已经死了", "什么！？"]), "zh")
        self.assertEqual(detect.page_language(["너는 이미 죽어 있다"]), "ko")

    def test_kanji_only_bubbles_of_a_japanese_page_are_japanese(self):
        self.assertEqual(detect.text_languages(["立入禁止", "そうだな"]), ["ja", "ja"])

    def test_no_evidence_is_not_a_guess(self):
        for texts in ([], ["..."], ["123!"], ["PAOLO!"], ["Ha ha ha"]):
            self.assertEqual(detect.page_language(texts), "", texts)

    def test_a_latin_word_in_a_japanese_page(self):
        self.assertEqual(detect.page_language(["OK!", "それじゃあ行こうか"]), "ja")


class TestLanguages(unittest.TestCase):
    def test_every_language_satisfies_the_protocol_and_has_a_name_for_the_detector(self):
        for code in languages.available():
            language = languages.get(code)
            self.assertIsInstance(language, languages.Language)
            self.assertEqual(language.code, code)
            self.assertIn(code, detect.NAMES)

    def test_typography(self):
        cases = [("en", "¿What！？", "What?!"), ("de", "Was ? Nein !", "Was? Nein!"), ("fr", "Quoi?! Non... viens!", "Quoi ?! Non... viens !"),
                 ("fr", "Attends : là,", "Attends : là"), ("pt", "O quê!?  Não。", "O quê?! Não."), ("it", "Ehi,tu", "Ehi, tu")]
        for code, text, expected in cases:
            self.assertEqual(languages.get(code).postprocess(text), expected)

    def test_postprocess_is_stable(self):
        for code, lines in LINES.items():
            fix = languages.get(code).postprocess
            for line in lines:
                self.assertEqual(fix(fix(line)), fix(line))

    def test_syllables(self):
        cases = [("it", "questo", "que-sto"), ("it", "strada", "stra-da"), ("pt", "trabalho", "tra-ba-lho"), ("pt", "problema", "pro-ble-ma"),
                 ("de", "Schmetterling", "Schmet-ter-ling"), ("de", "Krankenhaus", "Kran-ken-haus"), ("fr", "appartement", "ap-par-te-ment"),
                 ("en", "unbelievable", "unbelievable"), ("fr", "table", "table")]
        for code, word, expected in cases:
            self.assertEqual("-".join(languages.get(code).syllables(word)), expected)

    def test_syllables_always_join_back(self):
        for code, lines in LINES.items():
            for word in " ".join(lines).split() + ["", "a", "1234", "İstanbul", "Straßenbahnhaltestelle"]:
                self.assertEqual("".join(languages.get(code).syllables(word)), word)
        self.assertEqual(split_syllables("rhythm", "aeiou"), ["rhythm"])


class TestPrompts(unittest.TestCase):
    def test_the_manga_prompt_follows_the_source(self):
        ja, pt = (instruction_for("manga", "German", source=s) for s in ("ja", "pt"))
        self.assertIn("from Japanese into natural German", ja)
        self.assertIn("Hepburn", ja)
        self.assertIn("from Portuguese into natural German", pt)
        self.assertNotIn("Japanese", pt)
        self.assertIn("from its original language", instruction_for("manga", "German", source=""))

    def test_japanese_notes_only_for_japanese_pages(self):
        spanish = languages.get("es")
        self.assertIn("いたっ", prompt_notes(spanish, "ja"))
        self.assertNotIn("いたっ", prompt_notes(spanish, "en"))
        self.assertIn("neutral Latin American Spanish", prompt_notes(spanish, "en"))

    def test_one_translator_serves_several_languages(self):
        server = FakeLlama(lambda c, n: FakeLlama.reply({k: "Ja!" for k in FakeLlama.entry(c)}))
        self.addCleanup(server.close)
        translator = LlamaJsonTranslator(server.client, PromptVariant("manga"))
        translator.translate(["¡Hola!"], Context(source="es", target="de"))
        translator.translate(["やあ"], Context())
        first, second = (b["messages"][0]["content"] for b in server.bodies)
        self.assertIn("from Spanish into natural German", first)
        self.assertIn("from Japanese into natural Spanish", second)

    def test_glossary_terms_match_whole_words_in_any_case(self):
        self.assertTrue(mentions("WHERE IS ANA?", "Ana"))
        self.assertFalse(mentions("MAÑANA", "Ana"))
        self.assertFalse(mentions("BANANA", "Ana"))
        self.assertTrue(mentions("田中さん", "田中"))


    def test_capitals_become_sentence_case_before_translating(self):
        cases = [("WHAT?! I THINK I'M LATE... SORRY", "en", "What?! I think I'm late... Sorry"), ("¡¿QUÉ?! ¿TE COMISTE TODO?", "es", "¡¿Qué?! ¿Te comiste todo?"),
                 ("DOVE SONO I TUOI?", "it", "Dove sono i tuoi?"), ("Hello THERE", "en", "Hello THERE"), ("A", "en", "A"), ("店長！OK", "ja", "店長！OK")]
        for text, language, expected in cases:
            self.assertEqual(sentence_case(text, language), expected)

    def test_a_text_the_model_only_repeats_keeps_the_original(self):
        server = FakeLlama(lambda c, n: FakeLlama.reply({k: "Paolo!" for k in FakeLlama.entry(c)}))
        self.addCleanup(server.close)
        self.assertEqual(LlamaJsonTranslator(server.client).translate(["PAOLO!"], Context(source="it", target="en")), [""])


class TestLineReader(unittest.TestCase):
    def test_words_at_the_same_height_are_one_line(self):
        prob = np.zeros((100, 200))
        prob[20:30, 20:60] = prob[21:31, 80:150] = 0.9          # two words
        prob[60:70, 30:120] = 0.9
        prob[90:92, 5:7] = 0.9                                  # a speck
        boxes = line_boxes(prob)
        self.assertEqual(len(boxes), 2)
        (x1, y1, x2, y2), second = boxes
        self.assertTrue(x1 < 20 and x2 > 150 and y1 < 20 and y2 > 31)
        self.assertGreater(second[1], y2 - 1)

    def test_weak_marks_are_not_lines(self):
        self.assertEqual(line_boxes(np.full((50, 50), 0.2)), [])

    def test_hyphenated_words_are_joined(self):
        self.assertEqual(join_lines(["NO PUEDO CRE-", "ERLO", "", "..."]), "NO PUEDO CREERLO ...")
        self.assertEqual(join_lines(["¿QUÉ -", "TÚ?"]), "¿QUÉ - TÚ?")

    def test_the_opening_exclamation_mark_is_restored(self):
        self.assertEqual(restore_opening_marks("iESPERA!"), "¡ESPERA!")
        self.assertEqual(restore_opening_marks("NO. iCORRE YA!"), "NO. ¡CORRE YA!")
        for same in ("I'M HERE!", "It's over!", "illness", "IL PLEUT!", "I KNOW!"):
            self.assertEqual(restore_opening_marks(same), same)


class StubReader:
    fingerprint = "stub"

    def __init__(self, texts, present=True, error=None):
        self.texts, self.present, self.error, self.asked = texts, present, error, []

    def installed(self):
        return self.present

    def load(self):
        pass

    def close(self):
        pass

    def read(self, image, blocks):
        self.asked.append(len(blocks))
        if self.error:
            raise self.error
        return self.texts[:len(blocks)]


class TestMultilingualReader(unittest.TestCase):
    def read(self, main, latin):
        self.reader = MultilingualReader(StubReader(main), latin)
        self.blocks = [Block(Box(0, 0, 10, 10)) for _ in main]
        return self.reader.read(np.zeros((20, 20, 3), np.uint8), self.blocks)

    def test_latin_pages_are_read_again(self):
        latin = StubReader(["SEÑORITA", ""])
        self.assertEqual(self.read(["SENORITA", "HOLA", "駅"], latin), ["SEÑORITA", "HOLA", "駅"])
        self.assertEqual([b.source for b in self.blocks], ["SEÑORITA", "HOLA", "駅"])
        self.assertEqual(latin.asked, [2])

    def test_japanese_pages_do_not_use_the_second_reader(self):
        latin = StubReader(["X"])
        self.assertEqual(self.read(["OK", "それじゃあ行こうか"], latin), ["OK", "それじゃあ行こうか"])
        self.assertEqual(latin.asked, [])

    def test_without_its_models_the_first_reading_stays_and_doctor_says_so(self):
        latin = StubReader(["Ñ"], present=False)
        with self.assertLogs("manga_lens.readers", "WARNING"):
            MultilingualReader(StubReader([]), latin).load()
        self.assertEqual(self.read(["NINO"], latin), ["NINO"])
        self.assertEqual([c.status for c in self.reader.diagnose()], [WARN])
        ready = MultilingualReader(StubReader([]), StubReader([]))
        self.assertEqual(ready.diagnose(), [])
        self.assertNotEqual(ready.fingerprint, self.reader.fingerprint, "pages read without it must not stay cached")

    def test_a_reader_that_cannot_load_is_not_tried_on_every_page(self):
        latin = StubReader([], error=ModelNotFoundError("gone"))
        with self.assertLogs("manga_lens.readers", "WARNING"):
            self.assertEqual(self.read(["HOLA"], latin), ["HOLA"])
        self.reader.read(np.zeros((20, 20, 3), np.uint8), self.blocks)
        self.assertEqual(latin.asked, [1])


class TestFallbackWhenModelsAreMissing(unittest.TestCase):
    def test_the_default_reader_builds_without_any_model_on_disk(self):
        from manga_lens.config import load_config
        from manga_lens.models import ModelStore, load_manifest
        from manga_lens.registry import build
        with tempfile.TemporaryDirectory() as d:
            c = load_config().reader
            reader = build("reader", c.adapter, c.model, c.options, load_manifest(), ModelStore([Path(d)]))
            self.assertEqual(reader.extra_models, ("pp-ocrv6-medium-rec", "pp-ocrv6-small-det"))
            self.assertFalse(reader.latin.installed())


if __name__ == "__main__":
    unittest.main()
