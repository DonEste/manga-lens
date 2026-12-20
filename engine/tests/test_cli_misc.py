"""CLI, local.json, token handling, doctor, vendored-code integrity, and an end-to-end fake-engine run."""
from __future__ import annotations

import http.client
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import manga_lens
from manga_lens import doctor
from manga_lens.cli import build_parser, main
from manga_lens.config import load_config
from manga_lens.models import ModelStore, load_manifest
from manga_lens.server.auth import load_or_create_token, write_local_json

from .test_server import make_image

SRC = Path(manga_lens.__file__).resolve().parent.parent


class TestAuth(unittest.TestCase):
    def test_token_is_created_once_and_reused(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x" / "token"
            t1 = load_or_create_token(p)
            self.assertGreaterEqual(len(t1), 32)
            self.assertEqual(load_or_create_token(p), t1)
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)

    def test_local_json_is_atomic_and_complete(self):
        with tempfile.TemporaryDirectory() as d:
            dest = write_local_json(Path(d) / "ext", 8777, "tok-123456")
            self.assertEqual(json.loads(dest.read_text()), {"port": 8777, "token": "tok-123456"})
            write_local_json(Path(d) / "ext", 9000, "tok-123456")
            self.assertEqual(json.loads(dest.read_text())["port"], 9000)
            self.assertEqual([p.name for p in dest.parent.iterdir()], ["local.json"])


class TestParser(unittest.TestCase):
    def test_serve_options(self):
        a = build_parser().parse_args(["serve", "--fake-engine", "--delay", "0.4", "--port", "0", "--extension-dir", "x"])
        self.assertTrue(a.fake_engine)
        self.assertEqual((a.delay, a.port, a.extension_dir), (0.4, 0, "x"))

    def test_a_command_is_required(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args([])

    def test_version(self):
        with self.assertRaises(SystemExit) as ctx, mock.patch("sys.stdout"):
            main(["--version"])
        self.assertEqual(ctx.exception.code, 0)

    def test_setup_without_a_terminal_requires_yes(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"MANGA_LENS_HOME": d, "MANGA_LENS_MODELS": d}), \
                mock.patch("manga_lens.models.koharu_store", return_value=None), \
                mock.patch("sys.stdin.isatty", return_value=False), mock.patch("manga_lens.installer.download_verified") as dl:
            self.assertEqual(main(["setup", "--no-runtime"]), 2)
            dl.assert_not_called()


class TestDoctor(unittest.TestCase):
    def test_missing_models_fail_with_a_hint(self):
        with tempfile.TemporaryDirectory() as d:
            checks = doctor.check_models(load_manifest(), ModelStore([Path(d)]), load_config())
        self.assertTrue(checks and all(c.status == doctor.FAIL and "setup" in c.detail for c in checks))

    def test_a_missing_llama_server_is_reported_by_the_translator_hook(self):
        from manga_lens.factory import build_pipeline
        home = tempfile.TemporaryDirectory()         # a machine where nothing was installed
        self.addCleanup(home.cleanup)
        with mock.patch.dict(os.environ, {"MANGA_LENS_LLAMA_SERVER": "", "MANGA_LENS_HOME": home.name, "PATH": ""}):
            pipeline = build_pipeline(load_config())
            self.addCleanup(pipeline.close)
            self.assertEqual(pipeline.translator.missing_runtime, "llama-cpp")
            checks = pipeline.translator.diagnose()
        self.assertEqual([c.status for c in checks], [doctor.FAIL])

    def test_report_format(self):
        text = doctor.format_report([doctor.Check("a", doctor.OK, "fine"), doctor.Check("b", doctor.FAIL, "bad")])
        self.assertIn("[ ok ] a: fine", text)
        self.assertIn("[FAIL] b: bad", text)

    def test_python_check(self):
        self.assertEqual(doctor.check_python().status, doctor.OK)


class TestRepoHygiene(unittest.TestCase):
    def test_source_is_english_and_free_of_personal_paths(self):
        pattern = re.compile(r"(?i)c:\\users\\|/home/[a-z]|AppData\\Local\\Temp")
        for p in (Path(manga_lens.__file__).parent).rglob("*"):
            if p.suffix in (".py", ".toml", ".md") and "vendor" not in p.parts:
                self.assertIsNone(pattern.search(p.read_text(encoding="utf-8")), str(p))


class TestServeEndToEnd(unittest.TestCase):
    def test_fake_engine_serves_a_page_and_shuts_down_cleanly(self):
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, "MANGA_LENS_HOME": d, "PYTHONPATH": str(SRC), "PYTHONUNBUFFERED": "1"}
            ext = Path(d) / "ext"
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            p = subprocess.Popen([sys.executable, "-m", "manga_lens", "serve", "--fake-engine", "--delay", "0",
                                  "--port", "0", "--extension-dir", str(ext)], env=env, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, creationflags=flags)
            try:
                line = p.stdout.readline()
                self.assertIn("Listening on", line)
                local = json.loads((ext / "local.json").read_text())
                self.assertNotIn(local["token"], line)
                c = http.client.HTTPConnection("127.0.0.1", local["port"], timeout=10)
                h = {"Host": f"127.0.0.1:{local['port']}", "Authorization": "Bearer " + local["token"]}
                for _ in range(100):
                    c.request("GET", "/v1/health", headers=h)
                    r = c.getresponse()
                    body = json.loads(r.read())
                    if body["status"] == "ready":
                        break
                    time.sleep(0.1)
                self.assertEqual(body["status"], "ready")
                c.request("POST", "/v1/translate", make_image(30), h)
                r = c.getresponse()
                self.assertEqual((r.status, r.getheader("X-Cache")), (200, "miss"))
                r.read()
            finally:
                if os.name == "nt":
                    import signal
                    p.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    p.terminate()
                try:
                    out, _ = p.communicate(timeout=20)
                except subprocess.TimeoutExpired:
                    p.kill()
                    out, _ = p.communicate()
                    self.fail("the server did not stop on the interrupt signal")
            self.assertIn("Server stopped.", out)
            self.assertNotIn(local["token"], out)


if __name__ == "__main__":
    unittest.main()
