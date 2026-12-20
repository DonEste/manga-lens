"""The llama-server supervisor against a fake executable: start-up crash, readiness, restart, proxies."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from manga_lens.errors import TranslatorUnavailable
from manga_lens.runtime import llama_server
from manga_lens.runtime.llama_server import LlamaServer, LlamaServerError
from manga_lens.translators.llama_json import LlamaJsonTranslator
from manga_lens.types import Context

SCRIPT = str(Path(__file__).with_name("fake_llama_server.py"))


class FakeLlamaServer(LlamaServer):
    """Same supervision code; only the command line differs."""

    def _command(self, model, device):
        return [sys.executable, SCRIPT, "--port", str(self.port), "--api-key-file", self._key_file]


class SupervisorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)   # Windows may still hold the log for a moment
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        patcher = mock.patch.dict(os.environ, {"MANGA_LENS_HOME": str(home), "FAKE_LLAMA_MODE": "ok"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.model = home / "model.gguf"
        self.model.write_bytes(b"x")

    def server(self, **kw) -> FakeLlamaServer:
        kw.setdefault("startup_timeout", 20.0)
        server = FakeLlamaServer(self.model, sys.executable, device=None, **kw)
        self.addCleanup(server.close)
        return server


class TestStartup(SupervisorTest):
    def test_a_crash_at_start_reports_the_exit_code_and_keeps_the_log(self):
        os.environ["FAKE_LLAMA_MODE"] = "crash"
        server = self.server()
        with self.assertRaises(LlamaServerError) as ctx:
            server.start()
        self.assertIn("exit code 7", str(ctx.exception))
        self.assertIn("cannot load the model", server.log_path.read_text(encoding="utf-8", errors="replace"))
        self.assertNotIn("cannot load the model", str(ctx.exception))     # details go to the console and the log

    def test_the_crash_log_survives_the_next_start(self):
        os.environ["FAKE_LLAMA_MODE"] = "crash"
        server = self.server()
        with self.assertRaises(LlamaServerError):
            server.start()
        os.environ["FAKE_LLAMA_MODE"] = "ok"
        server.start()
        self.assertIn("cannot load the model", server.log_path.read_text(encoding="utf-8", errors="replace"))

    def test_the_tail_of_the_log_is_logged_on_a_crash(self):
        os.environ["FAKE_LLAMA_MODE"] = "crash"
        with self.assertLogs("manga_lens.llama", "ERROR") as logs, self.assertRaises(LlamaServerError):
            self.server().start()
        self.assertIn("cannot load the model", "\n".join(logs.output))

    def test_it_becomes_ready_and_answers(self):
        server = self.server()
        server.start()
        self.assertTrue(server.alive())
        answer = server.post("/v1/chat/completions", {"messages": [{"role": "user", "content": '{"00": "a"}'}]})
        self.assertIn("choices", answer)

    def test_a_server_that_never_gets_ready_times_out_and_is_stopped(self):
        os.environ.update(FAKE_LLAMA_MODE="slow-start", FAKE_LLAMA_DELAY="30")
        server = self.server(startup_timeout=1.5)
        with self.assertRaises(LlamaServerError) as ctx:
            server.start()
        self.assertIn("not ready in time", str(ctx.exception))
        self.assertFalse(server.alive())

    def test_a_missing_model_file_is_reported(self):
        server = FakeLlamaServer(self.model.with_name("nope.gguf"), sys.executable, device=None)
        with self.assertRaises(LlamaServerError):
            server.start()

    def test_a_missing_executable_is_reported_with_the_remedy(self):
        server = LlamaServer(self.model, None, device=None)
        with mock.patch.object(llama_server, "find_llama_server", return_value=None), \
                self.assertRaises(LlamaServerError) as ctx:
            server.start()
        self.assertIn("manga-lens setup", str(ctx.exception))


class TestRestart(SupervisorTest):
    def test_ensure_running_restarts_a_dead_process(self):
        server = self.server()
        server.start()
        old = server.pid
        server.process.kill()
        server.process.wait(10)
        server.ensure_running(20)
        self.assertNotEqual(server.pid, old)
        self.assertEqual(server.restarts, 1)
        self.assertTrue(server.alive())

    def test_ensure_running_does_nothing_when_alive(self):
        server = self.server()
        server.start()
        pid = server.pid
        server.ensure_running()
        self.assertEqual((server.pid, server.restarts), (pid, 0))

    def test_a_closed_server_is_not_restarted(self):
        server = self.server()
        server.start()
        server.close()
        with self.assertRaises(LlamaServerError):
            server.ensure_running()

    def test_the_translator_recovers_when_the_process_dies_mid_session(self):
        server = self.server()
        server.start()
        translator = LlamaJsonTranslator(server)
        server.process.kill()
        server.process.wait(10)
        self.assertEqual(translator.translate(["あ"], Context()), ["Hola1"])
        self.assertEqual(server.restarts, 1)

    def test_the_translator_gives_up_when_the_restart_fails(self):
        server = self.server()
        server.start()
        translator = LlamaJsonTranslator(server)
        server.process.kill()
        server.process.wait(10)
        os.environ["FAKE_LLAMA_MODE"] = "crash"
        with self.assertRaises(TranslatorUnavailable):
            translator.translate(["あ"], Context())

    def test_close_stops_the_process(self):
        server = self.server()
        server.start()
        process = server.process
        server.close()
        self.assertIsNotNone(process.poll())


class TestProxies(SupervisorTest):
    def test_requests_ignore_the_system_proxy(self):
        server = self.server()
        server.start()
        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9"}):
            answer = server.post("/v1/chat/completions", {"messages": [{"role": "user", "content": '{"00": "a"}'}]})
            self.assertIn("choices", answer)
        # An opener built with an empty ProxyHandler has no proxy handler at all (the default one is replaced).
        self.assertFalse([h for h in llama_server._OPENER.handlers if isinstance(h, urllib.request.ProxyHandler)])


if __name__ == "__main__":
    unittest.main()
