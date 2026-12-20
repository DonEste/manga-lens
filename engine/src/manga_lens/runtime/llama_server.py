"""Supervises a local ``llama-server`` process (OpenAI-compatible HTTP API on 127.0.0.1) and talks to it."""
from __future__ import annotations

import http.client
import io
import json
import logging
import os
import re
import secrets
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from .. import paths
from ..registry import resolve_path
from ..types import Cancelled
from .job_object import make_job_object

log = logging.getLogger("manga_lens.llama")
# 127.0.0.1 only; a system proxy must never see these requests (they carry the llama-server key and page texts).
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
LOG_TAIL_BYTES = 2000
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EXE_NAME = "llama-server.exe" if sys.platform == "win32" else "llama-server"


class LlamaServerError(RuntimeError):
    pass


def find_llama_server(explicit: str | Path | None = None) -> Path | None:
    """Lookup order: explicit path, MANGA_LENS_LLAMA_SERVER, the runtime folder written by `setup`, PATH."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("MANGA_LENS_LLAMA_SERVER")
    if env:
        candidates.append(Path(env))
    runtime = paths.data_dir() / "runtime"
    if runtime.is_dir():
        candidates += sorted(runtime.glob(f"**/{EXE_NAME}"))
    on_path = shutil.which("llama-server")
    if on_path:
        candidates.append(Path(on_path))
    for c in candidates:
        if c.is_file():
            return c
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pick_device(exe: Path) -> str | None:
    try:
        r = subprocess.run([str(exe), "--list-devices"], capture_output=True, text=True,
                           timeout=60, creationflags=NO_WINDOW,
                           encoding="utf-8", errors="replace")
    except Exception:
        return None
    devs = re.findall(r"^\s*((?:Vulkan|CUDA)\d+):\s*(.+?)\s*\(", r.stdout + r.stderr, re.M)
    for name, desc in devs:
        if "nvidia" in desc.lower():
            return name
    return None


class LlamaServer:
    def __init__(self, model: str | Path, exe: str | Path | None,
                 context: int = 6144, gpu_layers: int = 99, device: str | None = "auto",
                 startup_timeout: float = 120.0, args_extra: list[str] | None = None,
                 server_hint: str = "") -> None:
        self.model = model       # a path, or a callable returning one (resolved when starting)
        self.exe = Path(exe) if exe else None
        self.server_hint = server_hint
        self.context = context
        self.gpu_layers = gpu_layers
        self.device = device
        self.startup_timeout = startup_timeout
        self.args_extra = args_extra or []
        self.port = 0
        self.key = ""
        self.process: subprocess.Popen | None = None
        self._job = None
        self._key_file: str | None = None
        self._log = None
        self._closed = False
        self._lock = threading.RLock()
        self.restarts = 0
        self.log_path = paths.logs_dir() / "llama-server.log"

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def pid(self) -> int | None:
        return self.process.pid if self.process else None

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None


    def start(self) -> None:
        with self._lock:
            self._closed = False
            self._spawn()

    def find_exe(self) -> Path | None:
        """The executable: the one given, or whatever the usual lookup finds now."""
        if self.exe is not None and self.exe.is_file():
            return self.exe
        return find_llama_server(self.server_hint or None)

    def _spawn(self, timeout: float | None = None) -> None:
        exe = self.find_exe()
        if exe is None:
            raise LlamaServerError("llama-server not found. Run `manga-lens setup`, set MANGA_LENS_LLAMA_SERVER, "
                                   "or put llama-server on PATH.")
        self.exe = exe
        model = Path(resolve_path(self.model))
        if not model.exists():
            raise LlamaServerError(f"model file not found: {model}")
        self._stop_process()
        dev = self.device
        if dev == "auto":
            dev = pick_device(self.exe)
        self.port = _free_port()
        self.key = secrets.token_urlsafe(24)
        fd, self._key_file = tempfile.mkstemp(prefix="llama-key-", suffix=".txt")
        with os.fdopen(fd, "w") as f:
            f.write(self.key)
        cmd = self._command(model, dev)
        env = dict(os.environ)
        self.process = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=self._open_log(),
            creationflags=NO_WINDOW, env=env, cwd=str(self.exe.parent))
        try:
            self._job = make_job_object()
            self._job.assign(self.process)
        except Exception:
            self._stop_process()
            raise
        self._wait_ready(timeout or self.startup_timeout)

    def _command(self, model: Path, device: str | None) -> list[str]:
        cmd = [str(self.exe), "-m", str(model), "--host", "127.0.0.1", "--port", str(self.port),
               "--api-key-file", self._key_file, "-c", str(self.context), "-ngl", str(self.gpu_layers),
               "-np", "1", "--no-webui", "--no-slots", "-fa", "on", "--reasoning", "off",
               "--no-warmup", "-ctk", "q8_0", "-ctv", "q8_0", "-fit", "off"]
        if device:
            cmd += ["--device", device]
        return cmd + self.args_extra

    def _open_log(self):
        d = paths.logs_dir()
        d.mkdir(parents=True, exist_ok=True)
        self.log_path = d / "llama-server.log"
        # Append: a respawn must not wipe the output of the crash that caused it.
        self._log = open(self.log_path, "ab")
        self._log.write(f"\n--- start {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n".encode())
        self._log.flush()
        return self._log

    def _log_tail(self) -> str:
        try:
            with open(self.log_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - LOG_TAIL_BYTES))
                return f.read().decode("utf-8", errors="replace").strip()
        except OSError:
            return ""

    def _wait_ready(self, timeout: float) -> None:
        limit = time.monotonic() + timeout
        while time.monotonic() < limit:
            if not self.alive():
                code = self.process.returncode if self.process else None
                log.error("llama-server exited during start-up with code %s. Last log lines:\n%s", code, self._log_tail())
                self._stop_process()
                raise LlamaServerError(f"llama-server exited during start-up (exit code {code}); see {self.log_path}")
            try:
                with _OPENER.open(f"{self.url}/health", timeout=2) as r:
                    if r.status == 200:
                        return
            except urllib.error.HTTPError as e:
                if e.code != 503:
                    raise LlamaServerError(f"/health answered {e.code}") from e
            except OSError:
                pass
            time.sleep(0.25)
        log.error("llama-server was not ready after %.0f s. Last log lines:\n%s", timeout, self._log_tail())
        self._stop_process()
        raise LlamaServerError(f"llama-server was not ready in time; see {self.log_path}")

    def ensure_running(self, timeout: float | None = None) -> None:
        """Restart the process if it died; ``timeout`` bounds the wait for it to become ready."""
        with self._lock:
            if self._closed:
                raise LlamaServerError("server closed")
            if not self.alive():
                self.restarts += 1
                self._spawn(timeout)

    def _stop_process(self) -> None:
        p, self.process = self.process, None
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(5)
        if self._job is not None:
            self._job.close()
            self._job = None
        if self._key_file:
            try:
                os.remove(self._key_file)
            except OSError:
                pass
            self._key_file = None
        log_file, self._log = self._log, None
        if log_file:
            log_file.close()
            self._log = None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._stop_process()

    def __enter__(self) -> LlamaServer:
        self.start()
        return self

    def __exit__(self, *a) -> None:
        self.close()


    def post(self, path: str, body: dict, timeout: float = 120.0, cancelled: Callable[[], bool] | None = None) -> dict:
        return post_json(self.url, self.key, path, body, timeout, cancelled)


class HttpLlamaClient:
    """An OpenAI-compatible server that somebody else runs (``url`` option)."""

    def __init__(self, url: str, key: str = "x") -> None:
        self.url, self.key = url.rstrip("/"), key

    def ensure_running(self, timeout: float | None = None) -> None:
        pass

    def post(self, path: str, body: dict, timeout: float = 120.0, cancelled: Callable[[], bool] | None = None) -> dict:
        return post_json(self.url, self.key, path, body, timeout, cancelled)


def post_json(url: str, key: str, path: str, body: dict, timeout: float,
              cancelled: Callable[[], bool] | None = None) -> dict:
    """POST JSON and return the decoded answer.

    ``http.client`` never uses proxies. While the model is generating, the answer is awaited in short steps so that
    ``cancelled()`` can abort: closing the connection tells llama-server to stop generating.
    Raises ``urllib.error.HTTPError`` for status >= 400, ``TimeoutError`` after ``timeout`` seconds, ``Cancelled``.
    """
    parts = urlsplit(url)
    connection_class = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    deadline = time.monotonic() + timeout
    conn = connection_class(parts.hostname, parts.port, timeout=min(10.0, timeout))
    try:
        conn.request("POST", path, json.dumps(body).encode("utf-8"),
                     {"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        sock = conn.sock
        while not _readable(sock):
            if cancelled is not None and cancelled():
                raise Cancelled("cancelled")
            if time.monotonic() > deadline:
                raise TimeoutError("the model server did not answer in time")
        sock.settimeout(max(1.0, deadline - time.monotonic()))
        response = conn.getresponse()
        data = response.read()
        if response.status >= 400:
            raise urllib.error.HTTPError(url + path, response.status, response.reason, response.headers, io.BytesIO(data))
        return json.loads(data.decode("utf-8"))
    finally:
        conn.close()


def _readable(sock) -> bool:
    if getattr(sock, "pending", None) and sock.pending() > 0:
        return True
    ready, _, _ = select.select([sock], [], [], 0.1)
    return bool(ready)
