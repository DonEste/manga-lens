"""Resource limits, slow clients, loading/stop races and failure handling of the HTTP server."""
from __future__ import annotations

import socket
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from manga_lens.errors import TranslatorUnavailable
from manga_lens.server import handler as handler_module
from manga_lens.server.app import create_server
from manga_lens.server.limits import ByteBudget

from .test_server import TOKEN, Base, EngineStub, T, make_image


class TestStopWhileLoading(unittest.TestCase):
    def test_an_engine_that_finishes_loading_after_stop_is_closed(self):
        import tempfile
        release = threading.Event()
        closed = threading.Event()

        class Engine(EngineStub):
            def close(self):
                closed.set()

        def factory():
            release.wait(10)
            return Engine()
        with tempfile.TemporaryDirectory() as d:
            srv = create_server(factory, TOKEN, cache_dir=Path(d) / "c", glossary_path=Path(d) / "g.json").start()
            stopper = threading.Thread(target=srv.stop)
            stopper.start()
            time.sleep(0.2)
            release.set()
            stopper.join(15)
            self.assertFalse(stopper.is_alive())
        self.assertTrue(closed.wait(5), "the engine that finished loading after stop() was never closed")

    def test_stop_closes_a_loaded_engine_once(self):
        import tempfile
        calls = []

        class Engine(EngineStub):
            def close(self):
                calls.append(1)
        with tempfile.TemporaryDirectory() as d:
            srv = create_server(Engine, TOKEN, cache_dir=Path(d) / "c", glossary_path=Path(d) / "g.json").start()
            self.assertTrue(srv.wait_ready(T))
            srv.stop()
        self.assertEqual(calls, [1])


class TestLimits(Base):
    def test_excess_connections_are_refused_with_503(self):
        srv = self.start_server(lambda: self.engine, max_connections=2, cache_dir=Path(self._tmp.name) / "c2")
        self.assertTrue(srv.wait_ready(T))
        held = [socket.create_connection(("127.0.0.1", srv.port), timeout=T) for _ in range(2)]
        try:
            time.sleep(0.3)
            with socket.create_connection(("127.0.0.1", srv.port), timeout=T) as s:
                data = s.recv(4096)
            self.assertIn(b"503", data.split(b"\r\n")[0])
            self.assertIn(b'"busy"', data)
        finally:
            for s in held:
                s.close()
        time.sleep(0.5)
        self.assertEqual(self.request("GET", "/v1/health", token=False, port=srv.port).status, 200)

    def test_images_beyond_the_byte_budget_are_refused_before_being_read(self):
        srv = self.start_server(lambda: self.engine, max_queued_bytes=500, cache_dir=Path(self._tmp.name) / "c3")
        self.assertTrue(srv.wait_ready(T))
        r = self.translate(data=make_image(200, 200), srv_port=srv.port)
        self.assertEqual((r.status, r.json()["error"]), (503, "busy"))
        self.assertEqual(self.engine.calls, [])

    def test_the_budget_is_returned_after_each_request(self):
        before = self.srv.budget.used
        self.check_image(self.translate(w=24), 24)
        self.assertEqual(self.srv.budget.used, before)

    def test_the_queue_limit_defaults_to_32(self):
        self.assertEqual(self.srv.queue.max_jobs, 32)

    def test_a_declared_large_body_without_a_token_is_not_drained(self):
        head = (f"POST /v1/translate HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n"
                f"Content-Length: 50000000\r\n\r\n").encode()
        started = time.monotonic()
        with socket.create_connection(("127.0.0.1", self.port), timeout=T) as s:
            s.sendall(head + b"x" * 1000)
            data = s.recv(4096)
        self.assertIn(b"401", data.split(b"\r\n")[0])
        self.assertLess(time.monotonic() - started, 3.0)

    def test_a_client_that_never_finishes_its_headers_is_dropped(self):
        with mock.patch.object(handler_module, "HEADER_DEADLINE", 0.5):
            with socket.create_connection(("127.0.0.1", self.port), timeout=T) as s:
                s.sendall(b"GET /v1/health HTTP/1.0\r\nHost: 127.")
                started = time.monotonic()
                try:
                    closed = s.recv(10) == b""
                except OSError:
                    closed = True
        self.assertTrue(closed)
        self.assertLess(time.monotonic() - started, 5.0)

    def test_a_client_that_stalls_in_the_body_is_dropped(self):
        with mock.patch.object(handler_module, "BODY_DEADLINE", 0.5):
            head = (f"POST /v1/translate HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\nAuthorization: Bearer {TOKEN}\r\n"
                    f"Content-Length: 1000\r\n\r\n").encode()
            with socket.create_connection(("127.0.0.1", self.port), timeout=T) as s:
                s.sendall(head + b"x" * 10)
                started = time.monotonic()
                data = b""
                try:
                    while chunk := s.recv(4096):
                        data += chunk
                except OSError:
                    pass
        self.assertLess(time.monotonic() - started, 5.0)
        self.assertEqual(self.engine.calls, [])

    def test_byte_budget_arithmetic(self):
        budget = ByteBudget(100)
        self.assertTrue(budget.reserve(60))
        self.assertFalse(budget.reserve(60))
        budget.release(60)
        self.assertTrue(budget.reserve(100))


class TestFailures(Base):
    def test_a_translator_outage_is_an_error_and_is_not_cached(self):
        self.engine.fail_with = TranslatorUnavailable("llama-server is down")
        first = self.translate(w=26)
        self.assertEqual((first.status, first.json()["error"]), (500, "engine_error"))
        self.assertNotIn(b"llama-server", first.body)
        key = self.srv.key(make_image(26), self.srv.glossary.snapshot()[1])
        self.assertEqual(self.request("GET", f"/v1/texts?key={key}").status, 404)
        self.assertIsNone(self.srv.cache.get(key))
        self.engine.fail_with = None
        self.check_image(self.translate(w=26), 26)

    def test_the_glossary_rejects_absurdly_nested_json_with_400(self):
        body = b'{"terms": ' + b"[" * 60000 + b"]" * 60000 + b"}"
        r = self.request("PUT", "/v1/glossary", body)
        self.assertEqual((r.status, r.json()["error"]), (400, "bad_request"))

    def test_error_responses_never_contain_the_exception_text(self):
        self.engine.fail_with = RuntimeError("C:/secret/path/model.bin")
        r = self.translate(w=27)
        self.assertEqual(r.status, 500)
        self.assertNotIn(b"secret", r.body)


if __name__ == "__main__":
    unittest.main()
