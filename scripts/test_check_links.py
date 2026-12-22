"""Unit tests of check_links.py."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import check_links


class TestBrokenLinks(unittest.TestCase):
    def test_finds_missing_files_and_ignores_external_links_anchors_and_code(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "docs").mkdir()
            (root / "docs" / "a.md").write_text("x", encoding="utf-8")
            (root / "img.png").write_bytes(b"")
            md = root / "README.md"
            md.write_text(
                "[ok](docs/a.md) [ok anchor](docs/a.md#part) ![img](img.png) [web](https://example.com)\n"
                "[mail](mailto:a@b.c) [here](#top) [missing](docs/nope.md) ![gone](gone.png)\n"
                "`[in code](nothing.md)`\n```\n[in block](nothing.md)\n```\n",
                encoding="utf-8")
            self.assertEqual(check_links.broken_links(md), ["docs/nope.md", "gone.png"])

    def test_the_repository_has_no_broken_links(self):
        self.assertEqual([(str(p), check_links.broken_links(p)) for p in check_links.markdown_files()
                          if check_links.broken_links(p)], [])


if __name__ == "__main__":
    unittest.main()
