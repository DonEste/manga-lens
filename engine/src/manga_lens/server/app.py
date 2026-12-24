"""The server application: owns the engine, the job queue, the caches and the glossary; the handler only speaks HTTP."""
from __future__ import annotations

import hashlib
import hmac
import logging
import threading
from collections import OrderedDict
from collections.abc import Callable

import numpy as np

from ..errors import MangaLensError
from ..types import Context, Engine
from .cache import DiskCache
from .glossary import GlossaryStore
from .handler import Handler
from .images import decode_image, encode_webp, texts_of
from .limits import BoundedHTTPServer, ByteBudget
from .queue import JobQueue
from .sessions import Sessions

log = logging.getLogger("manga_lens.server")

MAX_TIMINGS = 64


class Server:
    def __init__(self, engine_factory: Callable[[], Engine], token: str, cache_dir=None,
                 cache_limit: int = 2 * 1024**3, port: int = 0, max_pending: int = 32, max_sessions: int = 16,
                 max_pages: int = 50, glossary_path=None, max_connections: int = 48,
                 max_queued_bytes: int = 256 * 1024**2, loader_wait: float = 60.0,
                 profile: str | None = None):
        if not isinstance(token, str) or len(token) < 8:
            raise ValueError("the token must have at least 8 characters")
        self._token = token.encode("utf-8")
        self._factory = engine_factory
        self.cache = DiskCache(cache_dir, cache_limit)
        self.sessions = Sessions(max_sessions, max_pages)
        if glossary_path is None:
            from .. import paths
            glossary_path = paths.glossary_path()
        self.glossary = GlossaryStore(glossary_path)
        self.engine: Engine | None = None
        self.timings: OrderedDict[str, dict] = OrderedDict()
        self._state = "loading"
        self._stopping = False
        self._state_lock = threading.Lock()
        self._ready = threading.Event()
        self._loader_wait = loader_wait
        self.budget = ByteBudget(max_queued_bytes)
        self.queue = JobQueue(self._process, max_pending)
        self.httpd = BoundedHTTPServer(("127.0.0.1", port), Handler, max_connections)
        self.httpd.app = self
        self.port = self.httpd.server_address[1]
        self._threads: list[threading.Thread] = []
        self.profile = profile                     # translator preset shown in /v1/health (profiles.py)
        self.stop_requested = threading.Event()    # set by POST /v1/shutdown
        self.error_message = ""                     # why the engine failed to load (shown by the extension's popup)

    @property
    def status(self) -> str:
        return self._state

    def start(self) -> Server:
        for target, name in ((self._load_engine, "engine-loader"), (self.httpd.serve_forever, "http")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        return self

    def stop(self) -> None:
        """Stop serving and close the engine, also when it is still loading (the loader closes it when done)."""
        with self._state_lock:
            self._stopping = True
            engine = self.engine
        self.httpd.shutdown()
        self.httpd.server_close()
        self.queue.close()
        for t in self._threads:
            t.join(self._loader_wait if t.name == "engine-loader" else 5)
        if engine is not None:
            self._close_engine(engine)

    @staticmethod
    def _close_engine(engine) -> None:
        try:
            engine.close()
        except Exception:
            log.error("could not close the engine", exc_info=True)

    def wait_ready(self, timeout: float = 10.0) -> bool:
        self._ready.wait(timeout)
        return self._state == "ready"

    def key(self, data: bytes, glossary_digest: str = "", target: str = "") -> str:
        """Cache key: anything that changes the output (engine version, language, glossary, image bytes) is part of it."""
        h = hashlib.sha256()
        h.update(self.engine.version.encode("utf-8"))
        h.update(b"\0")
        h.update(glossary_digest.encode("utf-8"))
        h.update(b"\0")
        h.update(target.encode("utf-8"))
        h.update(b"\0")
        h.update(data)
        return h.hexdigest()

    def proof(self, nonce: str) -> str:
        """HMAC-SHA256 of the nonce and the port, keyed with the token (see GET /v1/health?nonce=)."""
        return hmac.new(self._token, f"manga-lens-proof:{nonce}:{self.port}".encode("ascii"), hashlib.sha256).hexdigest()

    def token_ok(self, received: str) -> bool:
        return hmac.compare_digest(received.encode("utf-8", "surrogateescape"), self._token)

    def _load_engine(self) -> None:
        try:
            engine = self._factory()
            _ = engine.version
        except Exception as e:
            if isinstance(e, MangaLensError):        # its message already tells the user what to do
                log.error("the engine failed to load: %s", e)
            else:
                log.error("the engine failed to load", exc_info=True)
            with self._state_lock:
                self._state = "error"
                self.error_message = (str(e) if isinstance(e, MangaLensError) else
                                      f"{type(e).__name__}: see logs/engine.log")[:300]
            self._ready.set()
            return
        with self._state_lock:
            keep = not self._stopping
            if keep:
                self.engine = engine
                self._state = "ready"
        if not keep:
            self._close_engine(engine)       # stop() was called while loading: nobody else will close it
        self._ready.set()

    def _process(self, payload: dict, cancelled):
        arr = decode_image(payload["data"])
        ctx = self.sessions.context(payload["session"], payload["page"])
        ctx = Context(ctx.pages, payload["glossary"], target=payload["target"])
        output, blocks = self.engine.process(arr, ctx, cancelled)
        tm = getattr(self.engine, "timings", None)
        if isinstance(tm, dict):
            self.timings[payload["key"]] = {k: round(float(v), 1) for k, v in tm.items()}
            while len(self.timings) > MAX_TIMINGS:
                self.timings.popitem(last=False)
        if (not isinstance(output, np.ndarray) or output.dtype != np.uint8 or output.ndim != 3
                or output.shape != arr.shape):
            raise RuntimeError("the engine returned an image with an unexpected format or size")
        webp = encode_webp(output)
        texts = texts_of(blocks)
        self.cache.put(payload["key"], webp, texts)
        self.sessions.record(payload["session"], payload["page"], [(t["source"], t["target"]) for t in texts])
        return webp, texts


def create_server(engine_factory, token: str, **kw) -> Server:
    return Server(engine_factory, token, **kw)
