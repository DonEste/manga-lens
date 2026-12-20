"""Short per-session memory of the pages already translated, used as context for the next page."""
from __future__ import annotations

import threading
from collections import OrderedDict

from ..types import Context

MAX_CONTEXT_PAGES = 3


class Sessions:

    MAX_BLOCKS = 200
    MAX_CHARS = 2000

    def __init__(self, max_sessions: int = 16, max_pages: int = 50):
        self.max_sessions, self.max_pages = max_sessions, max_pages
        self._lock = threading.Lock()
        self._s: OrderedDict[str, OrderedDict[int, list[tuple[str, str]]]] = OrderedDict()

    def record(self, session, page, pairs) -> None:
        if session is None or page is None:
            return
        pairs = [(str(source)[: self.MAX_CHARS], str(target)[: self.MAX_CHARS]) for source, target in pairs[: self.MAX_BLOCKS]]
        with self._lock:
            pages = self._s.setdefault(session, OrderedDict())
            self._s.move_to_end(session)
            pages[page] = pairs
            pages.move_to_end(page)
            while len(pages) > self.max_pages:
                pages.popitem(last=False)
            while len(self._s) > self.max_sessions:
                self._s.popitem(last=False)

    def context(self, session, page) -> Context:
        if session is None or page is None:
            return Context()
        with self._lock:
            pages = self._s.get(session)
            if not pages:
                return Context()
            earlier = sorted(n for n in pages if n < page)[-MAX_CONTEXT_PAGES:]
            return Context(pages=[list(pages[n]) for n in earlier])
