"""Glossary: validation, atomic persistence, HTTP endpoints, cache-key effect, and use by the translator."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from manga_lens.server import glossary as g
from manga_lens.translators.llama_json import LlamaJsonTranslator
from manga_lens.translators.prompts import PromptVariant, instruction_for
from manga_lens.types import Context

from .test_server import Base, make_image
from .test_translator import FakeLlama


class TestValidation(unittest.TestCase):
    def test_accepts_plain_terms(self):
        self.assertEqual(g.validate_terms({" 太郎 ": " Taro "}), {"太郎": "Taro"})

    def test_rejects_bad_content(self):
        for bad in (["x"], {"a": 1}, {1: "a"}, {"": "a"}, {"a": ""}, {"a" * 41: "b"}, {"a": "b" * 61},
                    {"a": "line\nbreak"}, {f"t{i}": "x" for i in range(g.MAX_TERMS + 1)}):
            with self.assertRaises(g.GlossaryError, msg=str(bad)[:40]):
                g.validate_terms(bad)

    def test_document_shape(self):
        self.assertEqual(g.parse_document(b'{"terms": {"a": "b"}}'), {"a": "b"})
        for bad in (b"not json", b"[]", b'{"terms": {}, "x": 1}', b'{"x": {}}', b"\xff\xfe", b" " * (g.MAX_FILE_BYTES + 1)):
            with self.assertRaises(g.GlossaryError):
                g.parse_document(bad)

    def test_digest_ignores_order_and_detects_changes(self):
        self.assertEqual(g.digest({"a": "1", "b": "2"}), g.digest({"b": "2", "a": "1"}))
        self.assertNotEqual(g.digest({"a": "1"}), g.digest({"a": "2"}))


class TestStore(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "sub" / "glossary.json"

    def test_round_trip_and_atomic_write(self):
        s = g.GlossaryStore(self.path)
        self.assertEqual(s.snapshot()[0], {})
        s.replace({"太郎": "Taro"})
        self.assertEqual(json.loads(self.path.read_text("utf-8")), {"terms": {"太郎": "Taro"}})
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["glossary.json"])
        self.assertEqual(g.GlossaryStore(self.path).snapshot()[0], {"太郎": "Taro"})

    def test_invalid_replace_keeps_the_old_content(self):
        s = g.GlossaryStore(self.path)
        s.replace({"a": "b"})
        with self.assertRaises(g.GlossaryError):
            s.replace({"a": ""})
        self.assertEqual(s.snapshot()[0], {"a": "b"})

    def test_corrupt_file_reads_as_empty(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{broken")
        self.assertEqual(g.GlossaryStore(self.path).snapshot()[0], {})

    def test_snapshot_is_a_copy(self):
        s = g.GlossaryStore(self.path)
        s.replace({"a": "b"})
        terms, _ = s.snapshot()
        terms["z"] = "z"
        self.assertEqual(s.snapshot()[0], {"a": "b"})


class TestEndpoints(Base):
    def test_get_empty_then_put_then_get(self):
        r = self.request("GET", "/v1/glossary")
        self.assertEqual((r.status, r.json()), (200, {"terms": {}}))
        body = json.dumps({"terms": {"太郎": "Taro"}}, ensure_ascii=False).encode()
        self.assertEqual(self.request("PUT", "/v1/glossary", body).json(), {"terms": {"太郎": "Taro"}})
        self.assertEqual(self.request("GET", "/v1/glossary").json(), {"terms": {"太郎": "Taro"}})

    def test_requires_the_token(self):
        self.assertEqual(self.request("GET", "/v1/glossary", token=False).status, 401)
        self.assertEqual(self.request("PUT", "/v1/glossary", b"{}", token=False).status, 401)

    def test_bad_bodies_are_400(self):
        for body in (b"nope", b'{"terms": []}', b'{"terms": {"a": ""}}', b'{"other": 1}'):
            r = self.request("PUT", "/v1/glossary", body)
            self.assertEqual((r.status, r.json()["error"]), (400, "bad_request"), body)
        self.assertEqual(self.request("PUT", "/v1/glossary", b"").status, 400)

    def test_oversized_body_is_413(self):
        r = self.request("PUT", "/v1/glossary", b" " * (200 * 1024))
        self.assertEqual(r.status, 413)

    def test_preflight_allows_put(self):
        r = self.request("OPTIONS", "/v1/glossary", hdr={"Origin": "chrome-extension://abcdefghijklmnopabcdefghijklmnop"},
                         token=False)
        self.assertEqual(r.status, 204)
        self.assertIn("PUT", r.hdr["access-control-allow-methods"])
        self.assertIn("X-Cache-Key", r.hdr["access-control-allow-headers"])

    def test_glossary_is_part_of_the_cache_key_and_reaches_the_engine(self):
        img = make_image(40)
        k1 = self.translate(data=img).hdr["x-cache-key"]
        self.assertEqual(self.translate(data=img).hdr["x-cache"], "hit")
        self.request("PUT", "/v1/glossary", b'{"terms": {"a": "b"}}')
        r = self.translate(data=img)
        self.assertEqual(r.hdr["x-cache"], "miss")
        self.assertNotEqual(r.hdr["x-cache-key"], k1)
        self.assertEqual(self.engine.glossaries[-1], {"a": "b"})
        self.request("PUT", "/v1/glossary", b'{"terms": {}}')
        self.assertEqual(self.translate(data=img).hdr["x-cache-key"], k1)


class TestTranslatorUsesTheGlossaryWithoutContext(unittest.TestCase):
    def _system_prompt(self, variant, context):
        f = FakeLlama()
        self.addCleanup(f.close)
        LlamaJsonTranslator(f.client, variant).translate(["太郎が来た"], context)
        return f.bodies[0]["messages"]

    def test_applied_with_zero_context_pages(self):
        msgs = self._system_prompt(PromptVariant(context_pages=0), Context(glossary={"太郎": "Taro"}))
        self.assertIn("太郎 = Taro", msgs[0]["content"])
        self.assertEqual([m["role"] for m in msgs], ["system", "user"])

    def test_empty_glossary_gives_the_plain_prompt(self):
        with_empty = self._system_prompt(PromptVariant(context_pages=0), Context(glossary={}))
        self.assertEqual(with_empty[0]["content"], instruction_for("base", "Spanish"))

    def test_only_terms_present_in_the_page_are_sent(self):
        msgs = self._system_prompt(PromptVariant(context_pages=0), Context(glossary={"太郎": "Taro", "花子": "Hanako"}))
        self.assertNotIn("Hanako", msgs[0]["content"])


if __name__ == "__main__":
    unittest.main()
