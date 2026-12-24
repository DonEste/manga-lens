"""HTTP server: security, validation, queueing, cache, sessions, glossary. Uses a stub engine, no models."""
import http.client
import io
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, features

from manga_lens.server.app import create_server
from manga_lens.server.fake import FakeEngine
from manga_lens.server.sessions import Sessions
from manga_lens.types import Block, Box, Cancelled

TOKEN = "token-de-prueba-1234567890"
EXT = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
T = 15
AVIF = features.check("avif")


def wait_until(cond, timeout=T):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.002)
    return False


def color_of(w):
    return ((w * 37) % 200 + 30, (w * 91) % 200 + 30, (w * 53) % 200 + 30)


def make_image(w, h=30, fmt="PNG", color=None, **kw):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color or color_of(w)).save(buf, fmt, **kw)
    return buf.getvalue()


class EngineStub:
    version = "t1"

    def close(self):
        pass

    def __init__(self):
        self.timings = {}
        self.lock = threading.Lock()
        self.calls = []
        self.glossaries = []
        self.started, self.cancel_seen = {}, {}
        self.gates = {}
        self.fails = set()
        self.fail_with = None
        self.targets = []

    def ev(self, d, k):
        with self.lock:
            return d.setdefault(k, threading.Event())

    def close_gate(self, w):
        self.gates[w] = threading.Event()

    def open_gate(self, w):
        self.gates[w].set()

    def process(self, image, context, cancelled):
        h, w = image.shape[:2]
        with self.lock:
            self.calls.append({"w": w, "h": h, "ctx": [list(p) for p in context.pages],
                                  "pixel": tuple(int(x) for x in image[0, 0])})
        self.glossaries.append(dict(context.glossary))
        self.targets.append(context.target)
        self.ev(self.started, w).set()
        gate = self.gates.get(w)
        if gate is not None:
            while not gate.wait(0.005):
                if cancelled():
                    self.ev(self.cancel_seen, w).set()
                    raise Cancelled("cancelled")
        if self.fail_with is not None:
            raise self.fail_with
        if w in self.fails:
            raise RuntimeError("engine-secret")
        return 255 - image, [Block(Box(1, 2, 3, 4), source=f"src{w}", target=f"tgt{w}")]

    @property
    def widths(self):
        return [c["w"] for c in self.calls]


class Resp:
    def __init__(self, status, hdr, body):
        self.status, self.hdr, self.body = status, hdr, body

    def json(self):
        return json.loads(self.body)

    def image(self):
        return Image.open(io.BytesIO(self.body)).convert("RGB")


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache_dir = Path(self._tmp.name) / "cache"
        self.engine = EngineStub()
        self.srv = self.start_server(lambda: self.engine)
        self.port = self.srv.port
        self.assertTrue(self.srv.wait_ready(T))

    def start_server(self, factory, **kw):
        kw.setdefault("cache_dir", self.cache_dir)
        kw.setdefault("glossary_path", Path(self._tmp.name) / "glossary.json")
        srv = create_server(factory, TOKEN, **kw).start()
        self.addCleanup(srv.stop)
        return srv


    def request(self, method, route, body=None, hdr=None, token=True, port=None):
        port = port or self.port
        h = {"Host": f"127.0.0.1:{port}"}
        if token:
            h["Authorization"] = "Bearer " + TOKEN
        h.update(hdr or {})
        h = {k: v for k, v in h.items() if v is not None}
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=T * 2)
        try:
            c.request(method, route, body=body, headers=h)
            r = c.getresponse()
            return Resp(r.status, {k.lower(): v for k, v in r.getheaders()}, r.read())
        finally:
            c.close()

    def translate(self, w=None, data=None, session=None, page=None, prio=None, id=None, hdr=None, srv_port=None):
        q = [f"{k}={v}" for k, v in (("session", session), ("page", page), ("priority", prio), ("id", id))
             if v is not None]
        data = data if data is not None else make_image(w)
        return self.request("POST", "/v1/translate" + ("?" + "&".join(q) if q else ""), data, hdr, port=srv_port)

    def launch(self, **kw):
        r = {}

        def f():
            r["resp"] = self.translate(**kw)
        h = threading.Thread(target=f, daemon=True)
        h.start()
        return h, r

    def raw(self, data: bytes, half_close=False) -> tuple[int, bytes]:
        with socket.create_connection(("127.0.0.1", self.port), timeout=T * 2) as s:
            s.sendall(data)
            if half_close:
                s.shutdown(socket.SHUT_WR)
            buf = b""
            while True:
                try:
                    chunk = s.recv(65536)
                except ConnectionResetError:
                    break
                if not chunk:
                    break
                buf += chunk
        head, _, body = buf.partition(b"\r\n\r\n")
        return int(head.split()[1]), body

    def raw_request(self, w, id, extra=""):
        data = make_image(w)
        hdr = (f"POST /v1/translate?id={id} HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n"
               f"Authorization: Bearer {TOKEN}\r\nContent-Length: {len(data)}\r\n{extra}\r\n").encode()
        return hdr + data

    def check_image(self, resp, w, h=30, tol=14):
        self.assertEqual(resp.status, 200, resp.body[:200])
        self.assertEqual(resp.hdr["content-type"], "image/webp")
        im = resp.image()
        self.assertEqual(im.size, (w, h))
        expected = [255 - c for c in color_of(w)]
        real = im.getpixel((w // 2, h // 2))
        for a, b in zip(expected, real):
            self.assertLessEqual(abs(a - b), tol, (w, expected, real))

    def pending(self, n):
        self.assertTrue(wait_until(lambda: self.srv.queue.pending() == n), f"pendientes != {n}")

    def active(self, n):
        self.assertTrue(wait_until(lambda: self.srv.queue.active() == n), f"activas != {n}")

    def occupy(self, w=21, **kw):
        self.engine.close_gate(w)
        h, r = self.launch(w=w, **kw)
        self.assertTrue(self.engine.ev(self.engine.started, w).wait(T))
        return h, r


class TestSecurity(Base):
    def test_health_needs_no_token(self):
        r = self.request("GET", "/v1/health", token=False)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json(), {"status": "ready", "version": "t1", "profile": None})

    def test_a_missing_wrong_or_malformed_token_is_rejected(self):
        img = make_image(20)
        cases = [None, "Bearer wrong", "Bearer " + TOKEN[:-1], "Bearer " + TOKEN + "x", "Bearer", "Basic " + TOKEN,
                 TOKEN, "bearer " + TOKEN, "Bearer  " + TOKEN]
        for hdr in cases:
            with self.subTest(hdr=hdr):
                r = self.request("POST", "/v1/translate", img, {"Authorization": hdr}, token=False)
                self.assertEqual(r.status, 401)
                self.assertEqual(r.json()["error"], "unauthorized")
        for route, m in (("/v1/cancel?id=a", "POST"), ("/v1/texts?key=" + "a" * 64, "GET"), ("/v1/otra", "GET")):
            self.assertEqual(self.request(m, route, token=False).status, 401, route)
        self.assertEqual(self.engine.calls, [])

    def test_a_401_is_readable_with_an_unread_body(self):
        r = self.request("POST", "/v1/translate", b"\0" * (48 * 1024), token=False)
        self.assertEqual(r.status, 401)

    def test_a_large_body_without_a_token_is_refused_without_reading_it(self):
        try:
            status = self.request("POST", "/v1/translate", b"\0" * (3 * 1024 * 1024), token=False).status
        except ConnectionError:      # the server may close while the client is still sending
            status = 401
        self.assertEqual(status, 401)
        self.assertEqual(self.engine.widths, [])

    def test_only_loopback_host_names_are_accepted(self):
        for host in ("evil.com", f"evil.com:{self.port}", "127.0.0.1.evil.com", "localhost:1", "0.0.0.0", "[::1]",
                     "localhost.evil.com", ""):
            with self.subTest(host=host):
                r = self.request("GET", "/v1/health", hdr={"Host": host}, token=False)
                self.assertEqual(r.status, 403)
        for host in (f"localhost:{self.port}", f"127.0.0.1:{self.port}", "LOCALHOST", "127.0.0.1"):
            with self.subTest(host=host):
                self.assertEqual(self.request("GET", "/v1/health", hdr={"Host": host}, token=False).status, 200)
        status, _ = self.raw(b"GET /v1/health HTTP/1.0\r\n\r\n")
        self.assertEqual(status, 403)

    def test_only_extension_origins_are_accepted(self):
        for origin in ("https://evil.com", "http://localhost:3000", "null", "chrome-extension://", "chrome-extension://a/b",
                       "moz-extension://abc", EXT + ".evil.com"):
            with self.subTest(origin=origin):
                r = self.request("GET", "/v1/health", hdr={"Origin": origin}, token=False)
                self.assertEqual(r.status, 403)
                self.assertNotIn("access-control-allow-origin", r.hdr)
        r = self.request("GET", "/v1/health", hdr={"Origin": EXT}, token=False)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.hdr["access-control-allow-origin"], EXT)
        self.assertNotIn("access-control-allow-origin", self.request("GET", "/v1/health", token=False).hdr)
        r = self.translate(w=22, hdr={"Origin": EXT})
        self.assertEqual(r.hdr["access-control-allow-origin"], EXT)
        self.assertEqual(self.request("POST", "/v1/translate", b"x", {"Origin": "https://evil.com"}).status, 403)

    def test_cors_preflight(self):
        pre = {"Origin": EXT, "Access-Control-Request-Method": "POST",
               "Access-Control-Request-Headers": "authorization,content-type",
               "Access-Control-Request-Private-Network": "true"}
        r = self.request("OPTIONS", "/v1/translate", hdr=pre, token=False)
        self.assertEqual(r.status, 204)
        self.assertEqual(r.hdr["access-control-allow-origin"], EXT)
        self.assertIn("authorization", r.hdr["access-control-allow-headers"].lower())
        self.assertIn("POST", r.hdr["access-control-allow-methods"])
        self.assertEqual(r.hdr["access-control-allow-private-network"], "true")
        for origin in ("https://evil.com", None):
            hdr = dict(pre, Origin=origin)
            r = self.request("OPTIONS", "/v1/translate", hdr=hdr, token=False)
            self.assertEqual(r.status, 403)
            self.assertNotIn("access-control-allow-origin", r.hdr)
        r = self.request("OPTIONS", "/v1/translate", hdr=dict(pre, Host="evil.com"), token=False)
        self.assertEqual(r.status, 403)

    def test_it_only_listens_on_loopback(self):
        self.assertEqual(self.srv.httpd.server_address[0], "127.0.0.1")

    def test_an_unknown_route_is_404(self):
        self.assertEqual(self.request("GET", "/v1/nada").status, 404)
        self.assertEqual(self.request("GET", "/v1/translate").status, 404)


class TestLimitsAndParameters(Base):
    def test_a_body_over_30_mb_is_rejected(self):
        r = self.request("POST", "/v1/translate", b"\0" * (30 * 1024 * 1024 + 1))
        self.assertEqual(r.status, 413)
        self.assertEqual(r.json()["error"], "body_too_large")
        self.assertEqual(self.engine.calls, [])

    def test_a_huge_content_length_is_rejected_without_reading(self):
        status, body = self.raw((f"POST /v1/translate HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n"
                                   f"Authorization: Bearer {TOKEN}\r\nContent-Length: 99999999999999\r\n\r\n").encode())
        self.assertEqual(status, 413)

    def test_empty_incomplete_and_chunked_bodies_are_rejected(self):
        self.assertEqual(self.request("POST", "/v1/translate", None).status, 400)
        base = f"POST /v1/translate HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\nAuthorization: Bearer {TOKEN}\r\n"
        status, _ = self.raw((base + "Content-Length: 1000\r\n\r\n").encode() + b"abc", half_close=True)
        self.assertEqual(status, 400)
        status, _ = self.raw((base + "Transfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n\r\n").encode())
        self.assertEqual(status, 400)
        status, _ = self.raw((base + "Content-Length: abc\r\n\r\n").encode())
        self.assertEqual(status, 400)
        status, _ = self.raw((base + "Content-Length: -5\r\n\r\n").encode())
        self.assertEqual(status, 400)

    def test_over_60_megapixels_is_rejected(self):
        buf = io.BytesIO()
        Image.new("1", (8000, 8000), 1).save(buf, "PNG")
        self.assertLess(len(buf.getvalue()), 30 * 1024 * 1024)
        r = self.translate(data=buf.getvalue())
        self.assertEqual(r.status, 413)
        self.assertEqual(r.json()["error"], "image_too_large")
        self.assertEqual(self.engine.calls, [])

    def test_just_under_the_pixel_limit_is_accepted(self):
        from manga_lens.server.images import inspect_image
        buf = io.BytesIO()
        Image.new("1", (7745, 7745), 1).save(buf, "PNG")
        self.assertEqual(inspect_image(buf.getvalue()), (7745, 7745))

    def test_a_side_longer_than_webp_allows_is_rejected(self):
        for width, mime, magia in ((16384, "image/jpeg", b"\xff\xd8\xff"), (65600, "image/png", b"\x89PNG")):
            with self.subTest(width=width):
                buf = io.BytesIO()
                Image.new("1", (width, 10), 1).save(buf, "PNG")
                data = buf.getvalue()
                r1 = self.translate(data=data)
                self.assertEqual(r1.status, 200, r1.body[:200])
                self.assertEqual(r1.hdr["content-type"], mime)
                self.assertEqual(r1.hdr["x-cache"], "miss")
                self.assertTrue(r1.body.startswith(magia))
                self.assertEqual(Image.open(io.BytesIO(r1.body)).size, (width, 10))
                r2 = self.translate(data=data)
                self.assertEqual(r2.hdr["x-cache"], "hit")
                self.assertEqual(r2.hdr["content-type"], mime)
                self.assertEqual(r2.body, r1.body)

    def test_only_png_is_accepted(self):
        # The extension re-encodes every image as PNG in Chrome; the engine never parses other formats from pages.
        self.check_image(self.translate(data=make_image(41, fmt="PNG")), 41)
        formats = [("JPEG", {"quality": 95}), ("WEBP", {"quality": 95})] + ([("AVIF", {"quality": 95})] if AVIF else [])
        for fmt, kw in formats:
            with self.subTest(fmt=fmt):
                self.assertEqual(self.translate(data=make_image(42, fmt=fmt, **kw)).status, 415)

    def test_a_png_signature_is_needed_before_anything_is_parsed(self):
        jpeg_named_png = make_image(30, fmt="JPEG")
        with mock.patch("manga_lens.server.images.Image.open") as opened:
            self.assertEqual(self.translate(data=jpeg_named_png).status, 415)
        opened.assert_not_called()

    def test_unsupported_formats_are_rejected(self):
        for name, data in (("gif", make_image(20, fmt="GIF")), ("bmp", make_image(20, fmt="BMP")),
                              ("text", b"hola, esto no es una imagen"), ("html", b"<html>" * 100)):
            with self.subTest(name):
                r = self.translate(data=data)
                self.assertEqual(r.status, 415)
                self.assertEqual(r.json()["error"], "unsupported_format")
        self.assertEqual(self.engine.calls, [])

    def test_a_truncated_image_is_rejected(self):
        rng = np.random.default_rng(1)
        buf = io.BytesIO()
        Image.fromarray(rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)).save(buf, "PNG")
        r = self.translate(data=buf.getvalue()[: len(buf.getvalue()) * 6 // 10])
        self.assertEqual(r.status, 415)
        self.assertEqual(r.json()["error"], "corrupt_image")
        self.check_image(self.translate(w=45), 45)

    def test_transparency_is_flattened_over_white(self):
        for mode, data in (("RGBA", Image.new("RGBA", (24, 24), (255, 0, 0, 0))),
                            ("LA", Image.new("LA", (25, 25), (0, 0))),
                            ("P", None)):
            with self.subTest(mode):
                if data is None:
                    data = Image.new("P", (26, 26), 0)
                    data.info["transparency"] = 0
                buf = io.BytesIO()
                data.save(buf, "PNG", transparency=0) if mode == "P" else data.save(buf, "PNG")
                self.assertEqual(self.translate(data=buf.getvalue()).status, 200)
                self.assertEqual(self.engine.calls[-1]["pixel"], (255, 255, 255))

    def test_invalid_parameters_are_rejected(self):
        img = make_image(20)
        bad = ["priority=2", "priority=-1", "priority=x", "page=abc", "page=-3", "page=99999999999",
                 "session=../../etc", "session=a%20b", "session=" + "a" * 65, "session=", "id=a/b", "id=" + "x" * 65,
                 "other=1", "page=1&page=2", "page=1&priority", "page=%00"]
        for q in bad:
            with self.subTest(q=q):
                r = self.request("POST", "/v1/translate?" + q, img)
                self.assertEqual(r.status, 400, q)
                self.assertEqual(r.json()["error"], "bad_request")
        self.assertEqual(self.engine.calls, [])
        ok = self.request("POST", "/v1/translate?session=S_1.x:y-z&page=0&priority=1&id=abc-1", img)
        self.assertEqual(ok.status, 200)

    def test_cancel_and_texts_validate_their_parameters(self):
        self.assertEqual(self.request("POST", "/v1/cancel").status, 400)
        self.assertEqual(self.request("POST", "/v1/cancel?id=../x").status, 400)
        self.assertEqual(self.request("POST", "/v1/cancel?id=nobody").status, 404)
        for key in ("", "zzz", "../../etc/passwd", "A" * 64, "a" * 63):
            with self.subTest(key=key):
                self.assertEqual(self.request("GET", "/v1/texts", hdr={"X-Cache-Key": key}).status, 400)
        self.assertEqual(self.request("GET", "/v1/texts?key=" + "a" * 64).status, 404)
        self.assertEqual(self.request("GET", "/v1/texts").status, 400)

    def test_an_active_id_cannot_be_reused(self):
        h, r = self.occupy(21, id="dup")
        resp = self.translate(w=22, id="dup")
        self.assertEqual(resp.status, 400)
        self.engine.open_gate(21)
        h.join(T)
        self.assertEqual(r["resp"].status, 200)


class TestEngineState(Base):
    def test_loading_then_ready(self):
        gate = threading.Event()

        def factory():
            gate.wait(T)
            return EngineStub()
        srv = self.start_server(factory)
        p = srv.port
        r = self.request("GET", "/v1/health", token=False, port=p)
        self.assertEqual(r.json()["status"], "loading")
        r = self.translate(w=20, srv_port=p)
        self.assertEqual((r.status, r.json()["error"]), (503, "loading"))
        gate.set()
        self.assertTrue(srv.wait_ready(T))
        self.assertEqual(self.request("GET", "/v1/health", token=False, port=p).json()["status"], "ready")
        self.check_image(self.translate(w=20, srv_port=p), 20)

    def test_a_failed_load_is_reported_without_details(self):
        def factory():
            raise RuntimeError("no GPU")
        srv = self.start_server(factory)
        self.assertFalse(srv.wait_ready(T))
        r = self.request("GET", "/v1/health", token=False, port=srv.port)
        self.assertEqual(r.json()["status"], "error")
        self.assertEqual(set(r.json()), {"status", "version", "profile"})       # nothing about the failure is public
        self.assertNotIn(b"no GPU", r.body)
        r = self.translate(w=20, srv_port=srv.port)
        self.assertEqual(r.status, 503)
        self.assertEqual(r.json()["error"], "engine_failed")
        self.assertNotIn(b"no GPU", r.body)

    def test_an_engine_error_on_one_image_does_not_kill_the_server(self):
        self.engine.fails.add(40)
        for _ in range(2):
            r = self.translate(w=40)
            self.assertEqual(r.status, 500)
            self.assertEqual(r.json()["error"], "engine_error")
            self.assertNotIn(b"engine-secret", r.body)
        self.assertEqual(self.engine.widths, [40, 40])
        self.check_image(self.translate(w=41), 41)
        self.assertEqual(self.request("GET", "/v1/health", token=False).json()["status"], "ready")

    def test_an_engine_that_returns_the_wrong_size_is_an_error(self):
        class Malo:
            version = "bad"
            timings = {}

            def close(self):
                pass

            def process(self, image, context, cancelled):
                return image[:-1], []
        srv = self.start_server(Malo, cache_dir=Path(self._tmp.name) / "c2")
        self.assertTrue(srv.wait_ready(T))
        self.assertEqual(self.translate(w=20, srv_port=srv.port).status, 500)

    def test_the_fake_engine_draws_a_frame(self):
        srv = self.start_server(lambda: FakeEngine(0.0), cache_dir=Path(self._tmp.name) / "c3")
        self.assertTrue(srv.wait_ready(T))
        r = self.translate(w=60, srv_port=srv.port)
        self.assertEqual(r.status, 200)
        im = r.image()
        self.assertEqual(im.size, (60, 30))
        red_px = im.getpixel((30, 0))
        self.assertGreater(red_px[0], 200)
        self.assertLess(red_px[1], 60)


class TestQueueInServer(Base):
    def test_priority_then_arrival_order(self):
        h0, r0 = self.occupy(21)
        threads = []
        for i, (w, prio) in enumerate([(22, 1), (23, 0), (24, 1), (25, 0)], start=1):
            threads.append(self.launch(w=w, prio=prio, id=f"r{w}"))
            self.pending(i)
        self.engine.open_gate(21)
        for h, _ in [(h0, r0)] + threads:
            h.join(T)
        self.assertEqual(self.engine.widths, [21, 23, 25, 22, 24])
        for (_thread, r), w in zip(threads, (22, 23, 24, 25)):
            self.check_image(r["resp"], w)

    def test_priority_upgrade_without_a_duplicate_job(self):
        h0, r0 = self.occupy(21)
        hb1, rb1 = self.launch(w=22, prio=1, id="b1")
        self.pending(1)
        hd, rd = self.launch(w=24, prio=1, id="d")
        self.pending(2)
        hb2, rb2 = self.launch(w=22, prio=0, id="b2")
        self.active(4)
        self.pending(2)
        self.engine.open_gate(21)
        for h in (h0, hb1, hd, hb2):
            h.join(T)
        self.assertEqual(self.engine.widths, [21, 22, 24])
        self.check_image(rb1["resp"], 22)
        self.check_image(rb2["resp"], 22)
        self.assertEqual(rb1["resp"].body, rb2["resp"].body)

    def test_identical_requests_are_deduplicated(self):
        h0, r0 = self.occupy(21)
        data = make_image(30)
        h1, r1 = self.launch(data=data, id="x1")
        h2, r2 = self.launch(data=data, id="x2")
        self.active(3)
        self.assertEqual(self.srv.queue.pending(), 1)
        self.engine.open_gate(21)
        for h in (h0, h1, h2):
            h.join(T)
        self.assertEqual(self.engine.widths.count(30), 1)
        self.check_image(r1["resp"], 30)
        self.assertEqual(r1["resp"].body, r2["resp"].body)

    def test_cancelling_one_request_keeps_the_other_with_the_same_image(self):
        h0, r0 = self.occupy(21)
        data = make_image(30)
        h1, r1 = self.launch(data=data, id="c1")
        h2, r2 = self.launch(data=data, id="c2")
        hs, rs = self.launch(w=31, id="only")
        self.active(4)
        self.assertEqual(self.request("POST", "/v1/cancel?id=c1").status, 200)
        h1.join(T)
        self.assertEqual((r1["resp"].status, r1["resp"].json()["error"]), (409, "cancelled"))
        self.assertEqual(self.request("POST", "/v1/cancel?id=only").status, 200)
        hs.join(T)
        self.assertEqual(rs["resp"].status, 409)
        self.engine.open_gate(21)
        for h in (h0, h2):
            h.join(T)
        self.check_image(r2["resp"], 30)
        self.assertNotIn(31, self.engine.widths)
        self.assertEqual(self.engine.widths.count(30), 1)

    def test_cancelling_a_running_request(self):
        h, r = self.occupy(21, id="running")
        h2, r2 = self.launch(w=22, id="next")
        self.pending(1)
        self.assertEqual(self.request("POST", "/v1/cancel?id=running").status, 200)
        h.join(T)
        self.assertEqual(r["resp"].status, 409)
        self.assertTrue(self.engine.ev(self.engine.cancel_seen, 21).wait(T))
        h2.join(T)
        self.check_image(r2["resp"], 22)

    def test_a_client_that_disconnects_while_running_does_not_block_the_queue(self):
        self.engine.close_gate(30)
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(self.raw_request(30, "ghost"))
        self.assertTrue(self.engine.ev(self.engine.started, 30).wait(T))
        s.close()
        self.assertTrue(self.engine.ev(self.engine.cancel_seen, 30).wait(T))
        self.check_image(self.translate(w=31), 31)
        self.assertTrue(wait_until(lambda: self.srv.queue.active() == 0))

    def test_a_client_that_disconnects_while_waiting_is_dropped(self):
        h0, r0 = self.occupy(21)
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(self.raw_request(33, "ghost"))
        self.pending(1)
        s.close()
        self.pending(0)
        self.engine.open_gate(21)
        h0.join(T)
        self.check_image(self.translate(w=34), 34)
        self.assertNotIn(33, self.engine.widths)

    def test_60_concurrent_requests_each_get_their_own_image(self):
        n = 60
        def width(i):
            return 20 + i
        results = {}
        barrier = threading.Barrier(n)
        srv = self.start_server(lambda: self.engine, max_pending=100, max_connections=100,
                                cache_dir=Path(self._tmp.name) / "c60")
        self.assertTrue(srv.wait_ready(T))

        def client(i):
            barrier.wait(T)
            results[i] = self.translate(w=width(i), session=f"s{i % 5}", page=i, id=f"id{i}", prio=i % 2,
                                        srv_port=srv.port)

        threads = [threading.Thread(target=client, args=(i,), daemon=True) for i in range(n)]
        [h.start() for h in threads]
        [h.join(60) for h in threads]
        self.assertEqual(len(results), n)
        for i in range(n):
            self.check_image(results[i], width(i))
            texts = self.request("GET", "/v1/texts", hdr={"X-Cache-Key": results[i].hdr["x-cache-key"]},
                                 port=srv.port).json()
            self.assertEqual(texts[0]["source"], f"src{width(i)}")
        self.assertEqual(sorted(self.engine.widths), sorted(width(i) for i in range(n)))


class TestCacheInServer(Base):
    def test_cache_hit_and_texts(self):
        r1 = self.translate(w=50)
        r2 = self.translate(w=50)
        self.assertEqual((r1.hdr["x-cache"], r2.hdr["x-cache"]), ("miss", "hit"))
        self.assertEqual(r1.body, r2.body)
        self.assertEqual(self.engine.widths, [50])
        t = self.request("GET", "/v1/texts", hdr={"X-Cache-Key": r1.hdr["x-cache-key"]})
        self.assertEqual(t.status, 200)
        self.assertEqual(t.json(), [{"box": {"x": 1, "y": 2, "width": 3, "height": 4}, "source": "src50", "target": "tgt50"}])
        self.assertEqual(self.request("GET", "/v1/texts?key=" + r1.hdr["x-cache-key"]).json(), t.json())

    def test_a_corrupt_cache_entry_is_recomputed(self):
        self.translate(w=51)
        for p in self.cache_dir.glob("*.webp"):
            p.write_bytes(b"junk")
        r2 = self.translate(w=51)
        self.assertEqual((r2.status, r2.hdr["x-cache"]), (200, "miss"))
        self.check_image(r2, 51)
        self.assertEqual(self.engine.widths, [51, 51])
        for p in self.cache_dir.glob("*.json"):
            p.write_bytes(b"{")
        self.assertEqual(self.translate(w=51).hdr["x-cache"], "miss")
        self.assertEqual(self.translate(w=51).hdr["x-cache"], "hit")

    def test_the_cache_survives_a_restart(self):
        r1 = self.translate(w=52)
        self.srv.stop()
        engine2 = EngineStub()
        srv2 = self.start_server(lambda: engine2)
        self.assertTrue(srv2.wait_ready(T))
        r2 = self.translate(w=52, srv_port=srv2.port)
        self.assertEqual(r2.hdr["x-cache"], "hit")
        self.assertEqual(r2.body, r1.body)
        self.assertEqual(engine2.calls, [])
        t = self.request("GET", "/v1/texts", hdr={"X-Cache-Key": r1.hdr["x-cache-key"]}, port=srv2.port)
        self.assertEqual(t.json()[0]["source"], "src52")

    def test_another_engine_version_does_not_reuse_entries(self):
        self.translate(w=53)
        self.srv.stop()
        engine2 = EngineStub()
        engine2.version = "t2"
        srv2 = self.start_server(lambda: engine2)
        self.assertTrue(srv2.wait_ready(T))
        self.assertEqual(self.translate(w=53, srv_port=srv2.port).hdr["x-cache"], "miss")
        self.assertEqual(engine2.widths, [53])

    def test_cache_limit_and_eviction_through_the_server(self):
        srv = self.start_server(lambda: self.engine, cache_dir=Path(self._tmp.name) / "small")
        self.assertTrue(srv.wait_ready(T))
        keys = [self.translate(w=60, srv_port=srv.port).hdr["x-cache-key"]]
        srv.cache.limit = srv.cache.total_size * 3 + 10
        keys += [self.translate(w=61 + i, srv_port=srv.port).hdr["x-cache-key"] for i in range(7)]
        self.assertLessEqual(srv.cache.total_size, srv.cache.limit)
        self.assertLess(len(srv.cache), 8)
        self.assertIn(keys[-1], srv.cache)
        self.assertNotIn(keys[0], srv.cache)


class TestTargetLanguage(Base):
    def ask(self, target, w=11, extra=""):
        return self.request("POST", f"/v1/translate?target={target}{extra}", make_image(w))

    def test_every_language_has_its_own_translation_in_the_cache(self):
        a, b, again = self.ask("de"), self.ask("en"), self.ask("de")
        self.assertEqual([r.status for r in (a, b, again)], [200] * 3)
        self.assertEqual(self.engine.targets, ["de", "en"])
        self.assertNotEqual(a.hdr["x-cache-key"], b.hdr["x-cache-key"])
        self.assertEqual((again.hdr["x-cache"], again.hdr["x-cache-key"]), ("hit", a.hdr["x-cache-key"]))

    def test_without_a_target_the_configured_language_applies(self):
        self.assertEqual(self.translate(w=11).status, 200)
        self.assertEqual(self.engine.targets, [""])

    def test_an_unknown_language_is_refused_before_reading_the_image(self):
        r = self.ask("xx")
        self.assertEqual((r.status, r.json()["error"]), (400, "bad_language"))
        self.assertIn("de, en, es", r.json()["message"])
        self.assertEqual(self.engine.calls, [])

    def test_pages_in_another_language_are_not_context(self):
        self.ask("de", 11, "&session=s&page=1")
        self.ask("en", 12, "&session=s&page=2")
        self.ask("de", 13, "&session=s&page=3")
        self.assertEqual([c["ctx"] for c in self.engine.calls], [[], [], [[("src11", "tgt11")]]])


class TestContext(Base):
    def pages(self, *ns):
        return [[(f"src{10 + n}", f"tgt{10 + n}")] for n in ns]

    def ctx_of(self, n):
        return next(c["ctx"] for c in self.engine.calls if c["w"] == 10 + n)

    def test_context_is_ordered_and_limited_to_three_pages(self):
        for n in range(1, 6):
            self.assertEqual(self.translate(w=10 + n, session="s1", page=n).status, 200)
        self.assertEqual(self.ctx_of(1), [])
        self.assertEqual(self.ctx_of(2), self.pages(1))
        self.assertEqual(self.ctx_of(3), self.pages(1, 2))
        self.assertEqual(self.ctx_of(4), self.pages(1, 2, 3))
        self.assertEqual(self.ctx_of(5), self.pages(2, 3, 4))

    def test_pages_out_of_order_and_separate_sessions(self):
        for n in (1, 2, 3, 4, 5):
            self.translate(w=10 + n, session="s1", page=n)
        self.translate(w=17, session="s1", page=7)
        self.translate(w=16, session="s1", page=6)
        self.assertEqual(self.ctx_of(7), self.pages(3, 4, 5))
        self.assertEqual(self.ctx_of(6), self.pages(3, 4, 5))
        self.translate(w=19, session="other", page=9)
        self.assertEqual(self.ctx_of(9), [])
        self.translate(w=18, page=8)
        self.assertEqual(self.ctx_of(8), [])

    def test_context_is_built_when_processing_starts(self):
        h, r = self.occupy(11, session="s1", page=1)
        h2, r2 = self.launch(w=12, session="s1", page=2)
        self.pending(1)
        self.engine.open_gate(11)
        h.join(T)
        h2.join(T)
        self.assertEqual(self.ctx_of(2), self.pages(1))

    def test_a_cache_hit_also_feeds_the_context(self):
        self.translate(w=11, session="a", page=1)
        self.assertEqual(self.translate(w=11, session="b", page=1).hdr["x-cache"], "hit")
        self.translate(w=12, session="b", page=2)
        self.assertEqual(self.ctx_of(2), self.pages(1))

    def test_context_is_not_part_of_the_cache_key(self):
        r1 = self.translate(w=12, session="a", page=2)
        self.translate(w=11, session="b", page=1)
        r2 = self.translate(w=12, session="b", page=2)
        self.assertEqual(r1.hdr["x-cache-key"], r2.hdr["x-cache-key"])
        self.assertEqual(r2.hdr["x-cache"], "hit")

    def test_session_and_page_limits(self):
        s = Sessions(max_sessions=2, max_pages=3)
        for n in range(6):
            s.record("a", n, [(f"j{n}", f"e{n}")])
        self.assertEqual(s.context("a", 100).pages, [[("j3", "e3")], [("j4", "e4")], [("j5", "e5")]])
        self.assertEqual(s.context("a", 4).pages, [[("j3", "e3")]])
        s.record("b", 1, [("x", "y")])
        s.record("c", 1, [("x", "y")])
        self.assertEqual(s.context("a", 100).pages, [])
        self.assertEqual(len(s.context("c", 2).pages), 1)
        s.record("d", 1, [("j" * 5000, "e" * 5000)] * 500)
        (source, target), = [p for p in s.context("d", 2).pages[0][:1]]
        self.assertLessEqual(len(source), 2000)
        self.assertLessEqual(len(s.context("d", 2).pages[0]), 200)


if __name__ == "__main__":
    unittest.main()
