"""The vendored Hayai code must stay byte-identical to upstream (see vendor/VENDORED.md)."""
from __future__ import annotations

import hashlib
import re
import unittest
from pathlib import Path

import manga_lens

VENDOR = Path(manga_lens.__file__).resolve().parent / "vendor"


class TestVendoredCode(unittest.TestCase):
    def test_hashes_match_the_documented_unmodified_files(self):
        doc = (VENDOR / "VENDORED.md").read_text(encoding="utf-8")
        listed = dict(re.findall(r"\| `([^`]+)` \| `([0-9a-f]{64})` \|", doc))
        self.assertGreaterEqual(len(listed), 8)
        for name, expected in listed.items():
            actual = hashlib.sha256((VENDOR / "hayai" / name).read_bytes()).hexdigest()
            self.assertEqual(actual, expected, f"{name} was modified")
        present = {p.name for p in (VENDOR / "hayai").iterdir() if p.is_file()}
        self.assertEqual(present, set(listed))

    def test_documents_source_revision_and_licence(self):
        doc = (VENDOR / "VENDORED.md").read_text(encoding="utf-8")
        for needle in ("huggingface.co/JustANormalTinkerer", "b00317ed69fccee5f787187d913fcf8a96f37f65", "Apache-2.0"):
            self.assertIn(needle, doc)



if __name__ == "__main__":
    unittest.main()
