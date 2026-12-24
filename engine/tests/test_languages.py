"""Target languages: the registry, Spanish output staying exactly as before, and adding a language with one class."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from manga_lens import languages
from manga_lens.config import load_config, parse_config
from manga_lens.errors import ConfigError
from manga_lens.factory import build_pipeline
from manga_lens.languages.es import LANGUAGE as SPANISH
from manga_lens.models import ModelStore, load_manifest
from manga_lens.translators.llama_json import LlamaJsonTranslator
from manga_lens.translators.prompts import PromptVariant, instruction_for
from manga_lens.types import Block, Box, Context

from .helpers import blank_page
from .test_translator import Base as TranslatorBase
from .test_translator import FakeLlama

# The Spanish prompts exactly as they were before languages existed.
SPANISH_BASE = (
    "Translate the manga text in each message into Spanish. Each message is a page's texts as a "
    "JSON object, numbered in reading order: translate only the values, and never alter the "
    "structure or the keys. Output only the translated JSON, without any explanation.")
SPANISH_NATURAL = (
    SPANISH_BASE + " Write natural, colloquial Spanish as spoken in manga dialogue. Translate what each line means "
    "in its situation, not word by word: interjections, cries of pain, sentence-final particles and "
    "rhetorical questions should become the Spanish expression a speaker would actually use. "
    "Use the surrounding lines to decide who is speaking to whom and what is being talked about. "
    "Keep each translation short enough for a speech bubble.")


class Pirate:
    """A made-up language: shows that one class is all a new language needs."""

    code = "xx"
    name = "Pirate English"
    required_glyphs = "arr"
    short_words = frozenset({"the", "me"})

    def postprocess(self, text):
        return text.strip() + " arr"

    def upper(self, text):
        return text.lower()

    def syllables(self, word):
        return [word[:2], word[2:]] if len(word) > 3 else [word]


class TestRegistry(unittest.TestCase):
    def tearDown(self):
        languages.unregister("xx")

    def test_spanish_is_built_in(self):
        self.assertIs(languages.get("es"), SPANISH)
        self.assertEqual((SPANISH.code, SPANISH.name), ("es", "Spanish"))

    def test_an_unknown_language_lists_the_available_ones(self):
        with self.assertRaises(ConfigError) as ctx:
            languages.get("tlh")
        self.assertIn("es", str(ctx.exception))

    def test_a_registered_language_can_be_selected(self):
        languages.register(Pirate())
        self.assertEqual(languages.get("xx").name, "Pirate English")

    def test_the_language_comes_from_the_top_of_the_config(self):
        self.assertEqual(load_config().target_language, "es")
        data = {"target_language": "xx", **{n: {"adapter": "a"} for n in ("detector", "reader", "translator", "eraser", "typesetter")}}
        self.assertEqual(parse_config(data).target_language, "xx")
        data["target_language"] = 5
        with self.assertRaises(ConfigError):
            parse_config(data)

    def test_the_pipeline_is_built_for_the_configured_language(self):
        languages.register(Pirate())
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "c.toml"
            path.write_text('target_language = "xx"\n[typesetter]\nadapter = "classic"\nfont = "builtin"\n')
            pipeline = build_pipeline(load_config(path), load_manifest(), ModelStore([Path(d)]))
        self.addCleanup(pipeline.close)
        self.assertEqual(pipeline.translator.language.code, "xx")
        self.assertEqual(pipeline.typesetter.language.code, "xx")

    def test_the_language_is_part_of_the_fingerprints(self):
        languages.register(Pirate())
        server = FakeLlama()
        self.addCleanup(server.close)
        spanish = LlamaJsonTranslator(server.client)
        pirate = LlamaJsonTranslator(server.client, language=Pirate())
        self.assertNotEqual(spanish.fingerprint, pirate.fingerprint)
        from manga_lens.typesetters.classic import ClassicTypesetter
        self.assertNotEqual(ClassicTypesetter().fingerprint, ClassicTypesetter(language=Pirate()).fingerprint)


class TestSpanishIsUnchanged(unittest.TestCase):
    def test_the_prompts_are_byte_identical(self):
        self.assertEqual(instruction_for("base", "Spanish"), SPANISH_BASE)
        self.assertEqual(instruction_for("natural", "Spanish"), SPANISH_NATURAL)
        self.assertIsNone(instruction_for("nonexistent", "Spanish"))

    def test_the_manga_prompt_adds_the_language_notes(self):
        from manga_lens.languages import prompt_notes
        text = instruction_for("manga", "Spanish", prompt_notes(SPANISH))
        self.assertIn("natural Spanish", text)
        self.assertIn("¡Ay!", text)
        # other templates ignore the notes, and a language without notes gives ""
        self.assertEqual(instruction_for("base", "Spanish", "x"), SPANISH_BASE)
        self.assertEqual(prompt_notes(object()), "")

    def test_the_glossary_header_is_byte_identical(self):
        server = FakeLlama()
        self.addCleanup(server.close)
        LlamaJsonTranslator(server.client).translate(["田中さん"], Context(glossary={"田中": "Tanaka"}))
        system = server.bodies[0]["messages"][0]["content"]
        self.assertEqual(system, SPANISH_BASE + "\nGlossary (use exactly these Spanish renderings for these terms):\n田中 = Tanaka")

    def test_default_variant_uses_the_spanish_base_prompt(self):
        server = FakeLlama()
        self.addCleanup(server.close)
        LlamaJsonTranslator(server.client, PromptVariant()).translate(["あ"], Context())
        self.assertEqual(server.bodies[0]["messages"][0]["content"], SPANISH_BASE)

    def test_postprocess_examples(self):
        self.assertEqual(SPANISH.postprocess("Qué haces?"), "¿Qué haces?")
        self.assertEqual(SPANISH.postprocess("Hola！"), "¡Hola!")

    def test_mismatched_inverted_marks_are_rebuilt(self):
        self.assertEqual(SPANISH.postprocess("¿De verdad!?"), "¡¿De verdad?!")
        self.assertEqual(SPANISH.postprocess("¿¡Qué?!"), "¡¿Qué?!")
        self.assertEqual(SPANISH.postprocess("Ya es esta hora?!"), "¡¿Ya es esta hora?!")
        self.assertEqual(SPANISH.postprocess("¡Lo digo,!"), "¡Lo digo!")
        # an inner question inside an exclamation is left alone
        self.assertEqual(SPANISH.postprocess("¡Además, ¿por qué?!"), "¡Además, ¿por qué?!")
        self.assertEqual(SPANISH.postprocess("¿Eh?"), "¿Eh?")

    def test_syllables_and_casing(self):
        self.assertEqual(SPANISH.syllables("murciélago"), ["mur", "cié", "la", "go"])
        self.assertEqual(SPANISH.upper("ñandú"), "ÑANDÚ")


class TestAnotherLanguageEndToEnd(TranslatorBase):
    def test_the_prompt_and_the_output_follow_the_language(self):
        f = self.fake(lambda c, n: FakeLlama.reply({k: "Ahoy" for k in FakeLlama.entry(c)}))
        translator = LlamaJsonTranslator(f.client, PromptVariant(), language=Pirate())
        result = translator.translate(["あ"], Context(glossary={"あ": "Aye"}))
        self.assertEqual(result, ["Ahoy arr"])
        system = f.bodies[0]["messages"][0]["content"]
        self.assertIn("into Pirate English", system)
        self.assertIn("these Pirate English renderings", system)
        self.assertNotIn("Spanish", system)

    def test_the_typesetter_uses_the_language_for_casing(self):
        from manga_lens.typesetters.classic import ClassicTypesetter
        from manga_lens.typesetters.config import TypesetterConfig
        page = blank_page(300, 200)
        block = Block(Box(100, 60, 60, 60), target="Hello There")
        typesetter = ClassicTypesetter(TypesetterConfig(font="builtin"), Pirate())
        typesetter.load()
        typesetter.compose(page, [block])
        state = typesetter._fonts(typesetter.language)[0]
        self.assertEqual(state.normalize("Hello There")[0], "hello there")      # Pirate.upper lower-cases

    def test_a_font_missing_the_required_glyphs_is_reported(self):
        from manga_lens.typesetters.config import TypesetterConfig
        from manga_lens.typesetters.fonts import resolve_fonts

        class Greek(Pirate):
            required_glyphs = "αβγ"
        state = resolve_fonts(TypesetterConfig(font="builtin"), Greek())[0]
        self.assertEqual(state.missing_glyphs(), "".join(sorted("αβγ")))
        self.assertEqual(resolve_fonts(TypesetterConfig(font="builtin"), SPANISH)[0].missing_glyphs(), "")


if __name__ == "__main__":
    unittest.main()
