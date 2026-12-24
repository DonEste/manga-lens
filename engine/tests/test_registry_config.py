"""Config parsing, the adapter registry, and swapping a stage through configuration only."""
from __future__ import annotations

import sys
import tempfile
import textwrap
import types
import unittest
from pathlib import Path

from manga_lens import registry
from manga_lens.config import load_config, parse_config
from manga_lens.errors import ConfigError
from manga_lens.factory import build_pipeline
from manga_lens.models import ModelStore, load_manifest
from manga_lens.types import Context


class DummyTranslator:
    """A third-party style translator: reverses every text. Needs no model."""

    fingerprint = "dummy-1"

    def __init__(self, options):
        self.options = options

    def load(self):
        pass

    def close(self):
        pass

    def translate(self, texts, context):
        return [t[::-1] for t in texts]


def make_dummy(ctx: registry.BuildContext) -> DummyTranslator:
    return DummyTranslator(ctx.options)


class TestConfig(unittest.TestCase):
    def test_defaults_name_the_five_builtin_adapters(self):
        cfg = load_config()
        self.assertEqual({k: v.adapter for k, v in cfg.stages().items()},
                         {"detector": "rfdetr", "reader": "multilingual", "translator": "llama-json",
                          "eraser": "lama", "typesetter": "classic"})
        self.assertEqual(cfg.translator.model, "index-translate-2b")
        self.assertEqual(cfg.detector.options["device"], "cuda")
        self.assertTrue(cfg.pipeline.overlap)

    def test_every_default_model_exists_in_the_manifest(self):
        manifest = load_manifest()
        models = [stage.model for stage in load_config().stages().values() if stage.model]
        self.assertEqual(len(models), 4)
        for key in models:
            self.assertEqual(manifest.model(key).key, key)

    def test_setup_and_doctor_know_the_second_reader_models(self):
        from manga_lens.doctor import wanted_models
        from manga_lens.models import ModelStore
        with tempfile.TemporaryDirectory() as d:
            wanted = wanted_models(load_config(), load_manifest(), ModelStore([Path(d)]))
            p = Path(d) / "c.toml"
            p.write_text('[reader]\nlatin_model = ""\n')
            without = wanted_models(load_config(p), load_manifest(), ModelStore([Path(d)]))
        self.assertEqual(wanted - without, {"pp-ocrv6-medium-rec", "pp-ocrv6-small-det"})
        self.assertIn("hayai-ocr-v2.7", without)

    def test_user_file_overrides_options_and_adapter(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text('[translator]\nadapter = "x.y:Make"\nmodel = "other"\nfoo = 1\n[pipeline]\noverlap = false\n')
            cfg = load_config(p)
        self.assertEqual((cfg.translator.adapter, cfg.translator.model, cfg.translator.options), ("x.y:Make", "other", {"foo": 1}))
        self.assertFalse(cfg.pipeline.overlap)
        self.assertEqual(cfg.reader.adapter, "multilingual")

    def test_gemma_translators_and_extra_server_arguments(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text('[translator]\nmodel = "gemma-4-e4b"\nprompt = "manga"\n'
                         'extra_args = ["-ot", "token_embd=CPU"]\n')
            pipe = build_pipeline(load_config(p))
        server = pipe.translator.server
        self.assertEqual(server.args_extra, ["-ot", "token_embd=CPU"])
        self.assertIn("Spanish specifics", pipe.translator.instruction(pipe.translator.language, "ja"))
        manifest = load_manifest()
        for key in ("gemma-4-e2b", "gemma-4-e4b", "gemma-4-12b"):
            self.assertEqual(manifest.model(key).role, "translator")

    def test_options_of_the_old_adapter_do_not_leak_into_the_new_one(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text('[translator]\nadapter = "x.y:Make"\n')
            cfg = load_config(p)
        self.assertEqual(cfg.translator.options, {})
        self.assertIsNone(cfg.translator.model)

    def test_config_errors_name_the_problem(self):
        with self.assertRaises(ConfigError):
            parse_config({"nonsense": {}})
        with self.assertRaises(ConfigError):
            parse_config({"pipeline": {"overlap": "yes"}})
        with self.assertRaises(ConfigError):
            parse_config({"pipeline": {"bogus": 1}})
        with self.assertRaises(ConfigError):
            load_config("/definitely/not/here.toml")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.toml"
            p.write_text("[translator\n")
            with self.assertRaises(ConfigError):
                load_config(p)


class TestRegistry(unittest.TestCase):
    def tearDown(self):
        registry.unregister("translator", "dummy")

    def test_unknown_adapter_lists_the_available_ones(self):
        with self.assertRaises(ConfigError) as ctx:
            registry.resolve("translator", "nope")
        self.assertIn("llama-json", str(ctx.exception))

    def test_dotted_path_adapters_are_imported_lazily(self):
        factory = registry.resolve("translator", f"{__name__}:make_dummy")
        self.assertIs(factory, make_dummy)

    def test_malformed_dotted_paths_are_rejected(self):
        for name in ("no_such_module_xyz:f", f"{__name__}:missing", "justaword"):
            with self.assertRaises(ConfigError):
                registry.resolve("translator", name)

    def test_builtin_adapters_are_not_imported_until_selected(self):
        for mod in [m for m in sys.modules if m.startswith("manga_lens.translators.llama_json")]:
            del sys.modules[mod]
        registry.resolve("typesetter", "classic")
        self.assertNotIn("manga_lens.translators.llama_json", sys.modules)

    def test_registered_factory_wins(self):
        registry.register("translator", "dummy", make_dummy)
        self.assertIs(registry.resolve("translator", "dummy"), make_dummy)

    def test_options_are_type_checked(self):
        from manga_lens.typesetters.config import TypesetterConfig
        ok = registry.options_into(TypesetterConfig, {"uppercase": False, "fonts": ["a.ttf"]}, "[typesetter]")
        self.assertEqual((ok.uppercase, ok.fonts), (False, ("a.ttf",)))
        with self.assertRaises(ConfigError):
            registry.options_into(TypesetterConfig, {"uppercase": "no"}, "[typesetter]")
        with self.assertRaises(ConfigError):
            registry.options_into(TypesetterConfig, {"uppercse": True}, "[typesetter]")


class TestSwapTranslatorThroughConfigOnly(unittest.TestCase):
    """The architecture promise: a new translator is a config edit, with no change to the pipeline."""

    def test_pipeline_uses_the_configured_dummy(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_text(textwrap.dedent(f'''
                [translator]
                adapter = "{__name__}:make_dummy"
                shout = true
                [typesetter]
                adapter = "classic"
                font = "builtin"
                [pipeline]
                warmup = false
            '''))
            cfg = load_config(p)
        pipeline = build_pipeline(cfg, load_manifest(), ModelStore([Path("/nonexistent")]))
        self.assertIsInstance(pipeline.translator, DummyTranslator)
        self.assertEqual(pipeline.translator.options, {"shout": True})
        self.assertEqual(pipeline.translator.translate(["abc"], Context()), ["cba"])

    def test_fingerprint_of_the_swapped_stage_changes_the_pipeline_version(self):
        from tests.test_pipeline import engine
        a, _ = engine()
        b, _ = engine()
        b.translator.fingerprint = "dummy-1"
        b.version = b._compute_version()
        self.assertNotEqual(a.version, b.version)

    def test_modules_made_on_the_fly_can_be_adapters_too(self):
        mod = types.ModuleType("fake_adapter_pkg")
        mod.create = make_dummy
        sys.modules["fake_adapter_pkg"] = mod
        self.addCleanup(sys.modules.pop, "fake_adapter_pkg")
        self.assertIs(registry.resolve("translator", "fake_adapter_pkg:create"), make_dummy)


class TestAdapterValidation(unittest.TestCase):
    def tearDown(self):
        registry.unregister("reader", "broken")
        registry.unregister("translator", "needs-model")

    def build(self, stage, name, model=None):
        return registry.build(stage, name, model, {}, load_manifest(), ModelStore([Path("/nonexistent")]))

    def test_an_adapter_that_misses_protocol_members_is_rejected_when_built(self):
        class NotAReader:
            fingerprint = "x"

            def load(self): ...
            def close(self): ...
        registry.register("reader", "broken", lambda ctx: NotAReader())
        with self.assertRaises(ConfigError) as ctx:
            self.build("reader", "broken")
        self.assertIn("read", str(ctx.exception))
        self.assertIn("Reader", str(ctx.exception))

    def test_a_valid_third_party_adapter_passes(self):
        registry.register("translator", "ok", make_dummy)
        self.addCleanup(registry.unregister, "translator", "ok")
        self.assertIsInstance(self.build("translator", "ok"), DummyTranslator)

    def test_weights_need_a_model_in_the_config(self):
        registry.register("translator", "needs-model", lambda ctx: ctx.weights())
        with self.assertRaises(ConfigError) as ctx:
            self.build("translator", "needs-model")
        self.assertIn('model = "..."', str(ctx.exception))

    def test_the_manifest_decides_which_file_holds_the_weights(self):
        manifest = load_manifest()
        self.assertEqual(manifest.model("index-translate-2b").weights, "Index-Translate-2B.Q4_K_M.gguf")
        self.assertEqual(manifest.model("lama-manga").weights, "lama-manga.safetensors")
        self.assertEqual(manifest.model("hayai-ocr-v2.7").weights, "model.safetensors")

    def test_a_model_with_several_files_and_no_weights_entry_is_clear_about_it(self):
        import os
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            manifest = Path(d) / "m.toml"
            manifest.write_text(textwrap.dedent('''
                [models.two]
                repo = "a/b"
                revision = "0123456789012345678901234567890123456789"
                files = [{ name = "a", size = 1, sha256 = "00" }, { name = "b", size = 1, sha256 = "00" }]
            '''))
            with mock.patch.dict(os.environ, {"MANGA_LENS_MANIFEST": str(manifest)}):
                loaded = load_manifest()
            registry.register("translator", "needs-model", lambda ctx: ctx.weights())
            with self.assertRaises(ConfigError) as ctx:
                registry.build("translator", "needs-model", "two", {}, loaded, ModelStore([Path(d)]))
            self.assertIn("weights", str(ctx.exception))

    def test_building_a_pipeline_does_not_need_the_model_files(self):
        pipeline = build_pipeline(load_config(), load_manifest(), ModelStore([Path("/nonexistent")]))
        self.addCleanup(pipeline.close)
        self.assertTrue(pipeline.translator.fingerprint)


class TestFailFast(unittest.TestCase):
    def test_serve_stops_on_a_bad_config_before_listening(self):
        from manga_lens.cli import main
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "c.toml"
            bad.write_text('[translator]\nadapter = "no-such-adapter"\n')
            ext = Path(d) / "ext"
            code = main(["serve", "--config", str(bad), "--port", "0", "--extension-dir", str(ext),
                         "--token-file", str(Path(d) / "token")])
            self.assertEqual(code, 2)
            self.assertFalse((ext / "local.json").exists())


if __name__ == "__main__":
    unittest.main()
