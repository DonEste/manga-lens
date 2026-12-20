"""`manga-lens serve` when it cannot work: the port is taken or the engine does not load."""
from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from manga_lens.cli import main
from manga_lens.errors import ModelNotFoundError
from manga_lens.server.app import create_server
from manga_lens.server.fake import FakeEngine


class TestServeFailures(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        env = mock.patch.dict("os.environ", {"MANGA_LENS_HOME": home.name})
        env.start()
        self.addCleanup(env.stop)

    def serve(self, *args: str) -> tuple[int, str]:
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), \
                mock.patch("manga_lens.cli.signal.signal"):
            code = main(["serve", "--fake-engine", "--delay", "0", *args])
        return code, err.getvalue()

    def test_a_second_server_on_the_same_port_is_refused(self):
        first = create_server(lambda: FakeEngine(0), "token-123456", cache_dir=self.home / "cache")
        first.start()
        self.addCleanup(first.stop)
        ext = self.home / "ext"
        code, err = self.serve("--port", str(first.port), "--extension-dir", str(ext))
        self.assertEqual(code, 2)
        self.assertIn("already in use", err)
        self.assertFalse((ext / "local.json").exists())      # the running server keeps its extension settings

    def test_an_engine_that_does_not_load_ends_the_command(self):
        with mock.patch("manga_lens.server.fake.FakeEngine", side_effect=ModelNotFoundError("run setup")), \
                self.assertLogs("manga_lens.server", "ERROR") as logs:
            code, _ = self.serve("--port", "0")
        self.assertEqual(code, 1)
        self.assertIn("run setup", logs.output[0])
        self.assertNotIn("Traceback", logs.output[0])


if __name__ == "__main__":
    unittest.main()
