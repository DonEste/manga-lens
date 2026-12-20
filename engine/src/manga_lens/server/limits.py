"""Resource limits of the HTTP server: concurrent connections and the memory held by uploaded images."""
from __future__ import annotations

import os
import socket
import threading
from http.server import ThreadingHTTPServer

BUSY_RESPONSE = (b"HTTP/1.0 503 Service Unavailable\r\nContent-Type: application/json\r\nContent-Length: 44\r\n"
                 b"Connection: close\r\n\r\n" b'{"error":"busy","message":"Too many requests"}')


class ByteBudget:
    """Counts the bytes of request bodies that are in memory (being read or waiting in the queue)."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used = 0
        self._lock = threading.Lock()

    def reserve(self, n: int) -> bool:
        with self._lock:
            if self.used + n > self.limit:
                return False
            self.used += n
            return True

    def release(self, n: int) -> None:
        if n:
            with self._lock:
                self.used = max(0, self.used - n)


class BoundedHTTPServer(ThreadingHTTPServer):
    """A threading server that answers 503 immediately instead of starting more than ``max_connections`` threads."""

    daemon_threads = True
    request_queue_size = 128
    # On Windows SO_REUSEADDR lets two servers share a port, and requests may reach the wrong one.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, handler, max_connections: int = 48) -> None:
        self._slots = threading.BoundedSemaphore(max_connections)
        super().__init__(address, handler)

    def server_bind(self) -> None:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)      # only exists on Windows
        if exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):
            try:
                request.settimeout(1.0)
                request.sendall(BUSY_RESPONSE)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def abort_connection(connection: socket.socket) -> None:
    """Break a connection that is taking too long; the thread reading from it then fails and ends."""
    try:
        connection.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
