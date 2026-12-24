"""HTTP layer: validates host, origin and token, parses the request, and calls the application."""
from __future__ import annotations

import json
import logging
import re
import select
import socket
import threading
import uuid
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

from .. import languages
from ..types import Cancelled
from .cache import image_mime_type, is_valid_key
from .errors import HttpError, ImageDecodeError
from .glossary import GlossaryError, parse_document
from .images import inspect_image
from .limits import abort_connection
from .queue import DuplicateId, QueueFull

log = logging.getLogger("manga_lens.server.http")

MAX_BODY = 30 * 1024 * 1024
MAX_DRAIN = 64 * 1024 * 1024      # unread body bytes swallowed after an error (authenticated callers only)
MAX_DRAIN_ANONYMOUS = 64 * 1024   # the same, before the caller proved to know the token
HEADER_DEADLINE = 10.0            # seconds to receive the request line and headers
BODY_DEADLINE = 120.0             # seconds to receive the whole body
DRAIN_DEADLINE = 20.0
MAX_GLOSSARY_BODY = 128 * 1024
ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
HOST_RE = re.compile(r"(127\.0\.0\.1|localhost)(?::([0-9]{1,5}))?", re.IGNORECASE)
ORIGIN_RE = re.compile(r"chrome-extension://[A-Za-z0-9]+")


class Handler(BaseHTTPRequestHandler):
    server_version = "MangaLens/1"
    protocol_version = "HTTP/1.0"
    timeout = 30

    def log_message(self, *args):
        pass

    # A slow sender must not hold a thread for ever: ``timeout`` bounds each read, these timers bound the total.
    def setup(self) -> None:
        super().setup()
        self._timer: threading.Timer | None = None
        self._authenticated = False
        self._reserved = 0
        self._arm(HEADER_DEADLINE)

    def handle(self) -> None:
        try:
            super().handle()
        except OSError:                   # connection aborted by the client or by one of our deadlines
            pass

    def finish(self) -> None:
        self._disarm()
        try:
            super().finish()
        except OSError:                   # the connection was already aborted (deadline or client gone)
            pass

    def _arm(self, seconds: float) -> None:
        self._disarm()
        self._timer = threading.Timer(seconds, abort_connection, (self.connection,))
        self._timer.daemon = True
        self._timer.start()

    def _disarm(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    @property
    def app(self):
        return self.server.app

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_OPTIONS(self):
        self._dispatch("OPTIONS")


    def _dispatch(self, method: str) -> None:
        self._disarm()                  # headers arrived in time
        self._origin = None
        cl = (self.headers.get("Content-Length") or "").strip()

        self._unread = int(cl) if re.fullmatch(r"[0-9]{1,15}", cl) else 0
        try:
            self._validate_host()
            self._origin = self._validate_origin()
            route, params = self._parse()
            if method == "OPTIONS":
                return self._preflight()
            if route == "/v1/health" and method == "GET":
                return self._health(params)
            self._authenticate()
            if route == "/v1/translate" and method == "POST":
                return self._translate(params)
            if route == "/v1/cancel" and method == "POST":
                return self._cancel(params)
            if route == "/v1/texts" and method == "GET":
                return self._texts(params)
            if route == "/v1/glossary" and method == "GET":
                return self._glossary_get(params)
            if route == "/v1/glossary" and method == "PUT":
                return self._glossary_put(params)
            if route == "/v1/shutdown" and method == "POST":
                return self._shutdown(params)
            raise HttpError(404, "not_found", "Unknown route")
        except HttpError as e:
            self._error(e)
        except (ConnectionError, TimeoutError, OSError):
            pass
        except Exception:
            log.error("internal failure", exc_info=True)
            self._error(HttpError(500, "internal_error", "Internal server error; see the console of manga-lens serve"))
        finally:
            self.app.budget.release(self._reserved)
            self._reserved = 0
            self._drain()

    def _validate_host(self) -> None:
        m = HOST_RE.fullmatch(self.headers.get("Host", "").strip())
        if not m or (m.group(2) is not None and int(m.group(2)) != self.app.port):
            raise HttpError(403, "host_not_allowed", "Host not allowed")

    def _validate_origin(self):
        origin = self.headers.get("Origin")
        if origin is None:
            return None
        if not ORIGIN_RE.fullmatch(origin):
            raise HttpError(403, "origin_not_allowed", "Origin not allowed")
        return origin

    def _parse(self):
        parts = urlsplit(self.path)
        try:
            pairs = parse_qs(parts.query, keep_blank_values=True, strict_parsing=bool(parts.query),
                             max_num_fields=10)
        except ValueError:
            raise HttpError(400, "bad_request", "Malformed parameters") from None
        params = {}
        for k, v in pairs.items():
            if len(v) != 1:
                raise HttpError(400, "bad_request", f"Repeated parameter: {k[:20]}")
            params[k] = v[0]
        return parts.path, params

    def _authenticate(self) -> None:
        hdr = self.headers.get("Authorization", "")
        schema, _, value = hdr.partition(" ")
        if schema != "Bearer" or not self.app.token_ok(value):
            raise HttpError(401, "unauthorized", "Missing or wrong token")
        self._authenticated = True


    def _send(self, status: int, mime: str, body: bytes, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.send_header("Vary", "Origin")
        if self._origin:
            self.send_header("Access-Control-Allow-Origin", self._origin)
            self.send_header("Access-Control-Expose-Headers", "X-Cache-Key, X-Cache, X-Timings")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        self.wfile.flush()

    def _json(self, status: int, obj, extra=None) -> None:
        self._send(status, "application/json; charset=utf-8", json.dumps(obj, ensure_ascii=False).encode("utf-8"), extra)

    def _error(self, e: HttpError) -> None:
        try:
            self._json(e.status, {"error": e.code, "message": e.message})
        except OSError:
            pass

    def _drain(self) -> None:
        n = self._unread
        if 0 < n <= (MAX_DRAIN if self._authenticated else MAX_DRAIN_ANONYMOUS):
            self._arm(DRAIN_DEADLINE)
            try:
                while n > 0:
                    chunk = self.rfile.read(min(n, 1 << 20))
                    if not chunk:
                        break
                    n -= len(chunk)
            except OSError:
                pass
        self._unread = 0

    def _preflight(self) -> None:
        if not self._origin:
            raise HttpError(403, "origin_not_allowed", "Preflight is only for Chrome extensions")
        extra = {"Access-Control-Allow-Methods": "GET, POST, PUT, OPTIONS",
                 "Access-Control-Allow-Headers": "Authorization, Content-Type, X-Cache-Key",
                 "Access-Control-Max-Age": "600"}
        if self.headers.get("Access-Control-Request-Private-Network", "").lower() == "true":
            extra["Access-Control-Allow-Private-Network"] = "true"
        self._send(204, "text/plain", b"", extra)


    def _health(self, params) -> None:
        app = self.app
        self._only(params, ("nonce",))
        # Public route: no error text, paths or anything else about this machine.
        body = {"status": app.status, "version": getattr(app.engine, "version", None), "profile": app.profile}
        nonce = params.get("nonce")
        if nonce is not None:
            # Proof that this server knows the token, without revealing it: the extension checks it before it sends the
            # token or any image, so a program that took the port while manga-lens was closed gets neither.
            if not re.fullmatch(r"[0-9a-f]{32,128}", nonce):
                raise HttpError(400, "bad_request", "Invalid parameter 'nonce'")
            body["proof"] = app.proof(nonce)
        self._json(200, body)

    def _shutdown(self, params) -> None:
        """Asks `manga-lens serve` to stop (the native host uses it to stop or restart the engine)."""
        self._only(params, ())
        self.app.stop_requested.set()
        self._send(202, "text/plain", b"")

    def _int_param(self, params, name, minimum, maximum, default):
        v = params.get(name)
        if v is None:
            return default
        if not re.fullmatch(r"[0-9]{1,9}", v) or not (minimum <= int(v) <= maximum):
            raise HttpError(400, "bad_request", f"Invalid parameter '{name}'")
        return int(v)

    def _id_param(self, params, name, default):
        v = params.get(name)
        if v is None:
            return default
        if not ID_RE.fullmatch(v):
            raise HttpError(400, "bad_request", f"Invalid parameter '{name}'")
        return v

    def _only(self, params, allowed) -> None:
        extra = set(params) - set(allowed)
        if extra:
            raise HttpError(400, "bad_request", "Unknown parameter")

    def _read_body(self, limit: int = MAX_BODY, budget=None) -> bytes:
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            raise HttpError(400, "bad_request", "Content-Length is required (not chunked)")
        cl = self.headers.get("Content-Length")
        if cl is None or not re.fullmatch(r"[0-9]{1,15}", cl.strip()):
            raise HttpError(400, "bad_request", "A valid Content-Length is missing")
        n = int(cl)
        self._unread = n
        if n == 0:
            raise HttpError(400, "bad_request", "Empty body")
        if n > limit:
            raise HttpError(413, "body_too_large", f"The body exceeds {limit // 1024} KB")
        if budget is not None:
            if not budget.reserve(n):
                raise HttpError(503, "busy", "Too many images are waiting")
            self._reserved = n
        self._arm(BODY_DEADLINE)
        parts, rest = [], n
        while rest > 0:
            chunk = self.rfile.read(min(rest, 1 << 20))
            if not chunk:
                self._unread = 0
                raise HttpError(400, "bad_request", "Incomplete body")
            parts.append(chunk)
            rest -= len(chunk)
            self._unread = rest
        self._disarm()
        return b"".join(parts)

    def _client_gone(self) -> bool:
        try:
            ready, _, _ = select.select([self.connection], [], [], 0)
            return bool(ready) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def _translate(self, params) -> None:
        app = self.app
        if app.status == "loading":
            raise HttpError(503, "loading", "The engine is still loading")
        if app.status == "error":
            raise HttpError(503, "engine_failed", "The engine failed to load; see the console of manga-lens serve")
        self._only(params, ("session", "page", "priority", "id", "target"))
        session = self._id_param(params, "session", None)
        page = self._int_param(params, "page", 0, 1_000_000, None)
        priority = self._int_param(params, "priority", 0, 1, 0)
        id_ = self._id_param(params, "id", None) or uuid.uuid4().hex
        target = params.get("target", "")
        if target and target not in languages.available():
            raise HttpError(400, "bad_language", f"'target' must be one of {', '.join(languages.available())}")
        if session is not None and target:
            session = f"{session}:{target}"          # earlier pages are only useful context in the same language
        data = self._read_body(budget=app.budget)
        inspect_image(data)
        glossary, glossary_digest = app.glossary.snapshot()
        key = app.key(data, glossary_digest, target)
        extra = {"X-Cache-Key": key}

        hit = app.cache.get(key)
        if hit is not None:
            webp, texts = hit
            app.sessions.record(session, page, [(t["source"], t["target"]) for t in texts])
            return self._send(200, image_mime_type(webp) or "image/webp", webp, {**extra, "X-Cache": "hit"})

        payload = {"data": data, "session": session, "page": page, "key": key, "glossary": glossary,
                   "target": target}
        try:
            sub = app.queue.submit(id_, key, priority, payload)
        except DuplicateId:
            raise HttpError(400, "bad_request", "A request with that id is already active") from None
        except QueueFull:
            raise HttpError(503, "busy", "Too many images queued") from None
        del payload, data
        while not sub.wait(0.1):
            if self._client_gone():
                app.queue.cancel(id_)
                return
        try:
            webp, texts = sub.get()
        except Cancelled:
            raise HttpError(409, "cancelled", "Request cancelled") from None
        except ImageDecodeError:
            raise HttpError(415, "corrupt_image", "The image could not be decoded") from None
        except Exception:
            log.error("the engine failed on a page", exc_info=True)
            raise HttpError(500, "engine_error", "The engine failed on this image; see the console of manga-lens serve") from None
        app.sessions.record(session, page, [(t["source"], t["target"]) for t in texts])
        tm = app.timings.pop(key, None)
        if tm:
            extra = {**extra, "X-Timings": json.dumps(tm)}
        self._send(200, image_mime_type(webp) or "image/webp", webp, {**extra, "X-Cache": "miss"})

    def _cancel(self, params) -> None:
        self._only(params, ("id",))
        id_ = self._id_param(params, "id", None)
        if id_ is None:
            raise HttpError(400, "bad_request", "Missing 'id'")
        if not self.app.queue.cancel(id_):
            raise HttpError(404, "not_found", "No active request with that id")
        self._json(200, {"cancelled": True})

    def _texts(self, params) -> None:
        self._only(params, ("key",))
        key = self.headers.get("X-Cache-Key") or params.get("key")
        if not is_valid_key(key):
            raise HttpError(400, "bad_request", "Invalid key")
        texts = self.app.cache.get_texts(key)
        if texts is None:
            raise HttpError(404, "not_found", "No texts for that key")
        self._json(200, texts)

    def _glossary_get(self, params) -> None:
        self._only(params, ())
        terms, _ = self.app.glossary.snapshot()
        self._json(200, {"terms": terms})

    def _glossary_put(self, params) -> None:
        self._only(params, ())
        data = self._read_body(MAX_GLOSSARY_BODY)
        try:
            terms = parse_document(data)
        except GlossaryError as e:
            raise HttpError(400, "bad_request", str(e)) from None
        try:
            self.app.glossary.replace(terms)
        except OSError:
            log.error("could not write the glossary", exc_info=True)
            raise HttpError(500, "internal_error", "The glossary could not be saved") from None
        self._json(200, {"terms": terms})
