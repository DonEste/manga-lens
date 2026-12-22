"""The token file and local.json: created once, never replaced, written atomically."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from manga_lens.server import auth


class TestTokenFile(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def test_created_once_random_and_kept(self):
        path = self.dir / "sub" / "token"
        first = auth.load_or_create_token(path)
        self.assertGreaterEqual(len(first), 40)
        self.assertEqual(auth.load_or_create_token(path), first)
        other = auth.load_or_create_token(self.dir / "token2")
        self.assertNotEqual(other, first)

    def test_an_existing_token_is_never_replaced(self):
        path = self.dir / "token"
        path.write_text("my-own-token\n", encoding="utf-8")
        self.assertEqual(auth.load_or_create_token(path), "my-own-token")

    def test_a_race_with_another_process_keeps_its_token(self):
        path = self.dir / "token"
        real_open = auth.os.open

        def racing_open(p, flags, mode=0o777):
            Path(p).write_text("written-by-the-other-process", encoding="utf-8")
            return real_open(p, flags, mode)            # O_EXCL now fails with FileExistsError
        with mock.patch.object(auth.os, "open", racing_open):
            self.assertEqual(auth.load_or_create_token(path), "written-by-the-other-process")


class TestLocalJson(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def test_written_with_port_and_token(self):
        dest = auth.write_local_json(self.dir / "ext", 8790, "tok")
        self.assertEqual(json.loads(dest.read_text(encoding="utf-8")), {"port": 8790, "token": "tok"})

    def test_a_failed_write_leaves_neither_a_partial_file_nor_a_temporary_one(self):
        (self.dir / "local.json").write_text('{"port": 1, "token": "old"}', encoding="utf-8")
        with mock.patch.object(auth.os, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            auth.write_local_json(self.dir, 8790, "new")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["local.json"])
        self.assertIn("old", (self.dir / "local.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(__import__("os").name == "posix", "POSIX permissions")
class TestPosixPermissions(unittest.TestCase):
    def test_token_folder_and_local_json_are_owner_only(self):
        import os
        import stat
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "data"
            auth.load_or_create_token(home / "token")
            self.assertEqual(stat.S_IMODE(os.stat(home).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(home / "token").st_mode), 0o600)
            dest = auth.write_local_json(Path(d) / "ext", 8777, "t" * 40)
            self.assertEqual(stat.S_IMODE(os.stat(dest).st_mode), 0o600)
