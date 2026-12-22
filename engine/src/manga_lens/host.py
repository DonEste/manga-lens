"""Chrome native messaging host: lets the extension start, stop and restart the engine and choose its profile.

Chrome starts this program for each message (``chrome.runtime.sendNativeMessage``) and only for the extension listed
in the host manifest (see :mod:`manga_lens.host_install`). Messages are JSON, each preceded by its length as a
4-byte native-endian integer, on stdin and stdout. Nothing else may be written to stdout.

Requests: ``{"cmd": "status"}``, ``{"cmd": "start", "profile": "fast"}``, ``{"cmd": "stop"}``,
``{"cmd": "restart", "profile": "quality"}``. Replies always have ``ok``; failures add ``error`` (a code) and
``message``. The reply to every command is the engine state:
``{ok, running, status, port, profile, token, profiles: [{name, model, installed}], version}``.

The host must stay light: it never imports torch or the pipeline.
"""
from __future__ import annotations

import json
import logging
import os
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, paths, profiles

DEFAULT_PORT = 8777
MAX_MESSAGE = 64 * 1024            # what the extension sends is tiny
LOG_LIMIT = 5 * 1024 * 1024
LOCK_STALE_S = 150          # a lock older than this was left by a host that died
START_GRACE_S = 120         # a just-spawned engine counts as "starting" this long before it listens
log = logging.getLogger("manga_lens.host")


class HostError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------- framing
def read_message(stream) -> dict | None:
    """One message from Chrome, or None when the stream ended."""
    head = stream.read(4)
    if len(head) < 4:
        return None
    (size,) = struct.unpack("=I", head)
    if size > MAX_MESSAGE:
        raise HostError("tooBig", "message too large")
    body = stream.read(size)
    if len(body) < size:
        return None
    msg = json.loads(body.decode("utf-8"))
    if not isinstance(msg, dict):
        raise HostError("badRequest", "message must be a JSON object")
    return msg


def write_message(stream, obj: dict) -> None:
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    stream.write(struct.pack("=I", len(body)))
    stream.write(body)
    stream.flush()


# ---------------------------------------------------------------- process helpers
def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == 259                       # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                         # an exited child nobody has reaped yet (a zombie) is not running
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def _process_name(pid: int) -> str:
    """Executable name of `pid` (lower case), or "" if unknown."""
    if sys.platform == "win32":
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                                 text=True, timeout=10, creationflags=0x08000000).stdout
        except (OSError, subprocess.SubprocessError):
            return ""
        first = out.strip().split(",")[0].strip('"') if out.strip().startswith('"') else ""
        return first.lower()
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip().lower()
    except OSError:
        return ""


def _kill_tree(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=20,
                       creationflags=0x08000000)
    else:
        import signal
        try:     # the engine runs in its own session (start_new_session): end the whole group, llama-server included
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


def _spawn(args: list[str], log_path: Path) -> int:
    """Starts the engine detached from Chrome and from this host, with its output in `log_path`. Returns the pid."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if log_path.exists() and log_path.stat().st_size > LOG_LIMIT:
        try:
            os.replace(log_path, log_path.with_suffix(".old.log"))
        except OSError:
            pass                 # still open in a lingering process: keep appending
    out = open(log_path, "ab")   # noqa: SIM115 - the child keeps the handle
    try:
        kw: dict = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": subprocess.STDOUT, "cwd": str(paths.data_dir()),
                    "close_fds": True}
        if sys.platform == "win32":
            no_window, new_group, breakaway = 0x08000000, 0x00000200, 0x01000000
            try:      # outside Chrome's job object, so the engine is not closed together with this host
                return subprocess.Popen(args, creationflags=no_window | new_group | breakaway, **kw).pid
            except OSError:
                return subprocess.Popen(args, creationflags=no_window | new_group, **kw).pid
        return subprocess.Popen(args, start_new_session=True, **kw).pid
    finally:
        out.close()


def _http(method: str, port: int, route: str, token: str | None = None, timeout: float = 2.0) -> tuple[int, dict]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{route}", method=method, data=b"" if method == "POST" else None)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 - fixed loopback URL
            body = r.read()
            return r.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as e:
        return e.code, {}
    except (OSError, ValueError):
        return 0, {}


@dataclass
class System:
    """Everything the host does to the machine, replaceable in tests."""
    alive: Callable[[int], bool] = _pid_alive
    name: Callable[[int], str] = _process_name
    kill: Callable[[int], None] = _kill_tree
    spawn: Callable[[list[str], Path], int] = _spawn
    http: Callable[..., tuple[int, dict]] = _http
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    python: str = sys.executable
    installed: Callable[[str], bool] = field(default=None)   # type: ignore[assignment]


def _model_installed(key: str) -> bool:
    from .models import ModelStore, load_manifest
    try:
        info = load_manifest().model(key)
    except Exception:
        return False
    return not ModelStore().missing(info)


class EngineControl:
    def __init__(self, system: System | None = None, port: int = DEFAULT_PORT):
        self.sys = system or System()
        if self.sys.installed is None:
            self.sys.installed = _model_installed
        self.port = port

    # ---- state
    def _state(self) -> dict | None:
        """The engine recorded in engine.json, or None. A record whose process is gone, or whose pid now belongs to
        another program (Windows reuses pids), is stale and is deleted."""
        path = paths.engine_state_path()
        try:
            st = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(st, dict) or not isinstance(st.get("pid"), int) or not isinstance(st.get("port"), int):
            return None
        if self.sys.alive(st["pid"]) and self.sys.name(st["pid"]).startswith("python"):
            return st
        path.unlink(missing_ok=True)
        return None

    def _record_start(self, pid: int, profile: str) -> None:
        """Marks a just-spawned engine as starting until `serve` replaces the record with its own."""
        path = paths.engine_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"pid": pid, "port": self.port, "profile": profile, "owner": "host", "starting": self.sys.clock()}
        tmp = path.with_suffix(".host.tmp")
        tmp.write_text(json.dumps(rec), encoding="utf-8")
        os.replace(tmp, path)

    def _last_error(self) -> str | None:
        try:
            msg = json.loads(paths.engine_error_path().read_text(encoding="utf-8")).get("message")
        except (OSError, ValueError, AttributeError):
            return None
        return str(msg)[:300] if msg else None

    def _locked(self):
        """One start/stop at a time across host processes (two popups, the shortcut and a click)."""
        host = self

        class Lock:
            def __enter__(self):
                path = paths.data_dir() / "host.lock"
                path.parent.mkdir(parents=True, exist_ok=True)
                for _ in range(2):
                    try:
                        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
                        self.path = path
                        return self
                    except FileExistsError:
                        try:
                            if time.time() - path.stat().st_mtime > LOCK_STALE_S:
                                path.unlink(missing_ok=True)
                                continue
                        except OSError:
                            continue
                        raise HostError("busy", "the engine is already being started or stopped") from None
                raise HostError("busy", "the engine is already being started or stopped")

            def __exit__(self, *exc):
                self.path.unlink(missing_ok=True)
                return False
        del host
        return Lock()

    def _token(self) -> str:
        from .server.auth import load_or_create_token
        return load_or_create_token(paths.token_path())

    def status(self) -> dict:
        st = self._state()
        port = st["port"] if st else self.port
        code, health = self.sys.http("GET", port, "/v1/health")
        running = code == 200 and health.get("status") in ("loading", "ready", "error")
        starting = bool(st) and not running and (
            not isinstance(st.get("starting"), (int, float)) or self.sys.clock() - st["starting"] < START_GRACE_S)
        error = None if running or starting else self._last_error()
        reply_status = health.get("status", "off") if running else ("starting" if starting else ("error" if error else "off"))
        return {
            "ok": True,
            "running": running,
            "status": reply_status,
            **({"message": error} if error else {}),
            "owner": (st or {}).get("owner") if running or starting else None,
            "port": port,
            "profile": health.get("profile") if running else (st or {}).get("profile"),
            "token": self._token(),
            "profiles": [{"name": n, "model": profiles.model_of(n), "installed": self.sys.installed(profiles.model_of(n))}
                         for n in profiles.names()],
            "version": __version__,
        }

    # ---- commands
    def start(self, profile: str, force: bool = False) -> dict:
        if profile not in profiles.names():
            raise HostError("badProfile", f"unknown profile {profile!r}")
        if not self.sys.installed(profiles.model_of(profile)):
            raise HostError("missingModel", f"the {profile} model is not downloaded; run the installer again")
        with self._locked():
            return self._start(profile, force)

    def _start(self, profile: str, force: bool) -> dict:
        current = self.status()
        if current["running"] or current["status"] == "starting":
            if current["owner"] != "host":
                raise HostError("foreign", "an engine started from a terminal is running; close that window first")
            if current["profile"] == profile and not force:
                return current
            self._stop()
        paths.engine_error_path().unlink(missing_ok=True)
        args = [self.sys.python, "-I", "-m", "manga_lens", "serve", "--port", str(self.port), "--profile", profile,
                "--owner", "host"]
        pid = self.sys.spawn(args, paths.logs_dir() / "engine.log")
        self._record_start(pid, profile)
        log.info("engine started, pid %s, profile %s", pid, profile)
        deadline = self.sys.clock() + 20
        while self.sys.clock() < deadline:                 # until it listens (models load afterwards)
            if not self.sys.alive(pid):
                raise HostError("startFailed", "the engine stopped at once; see logs/engine.log in the data folder")
            if self.status()["running"]:
                break
            self.sys.sleep(0.5)
        return self.status()

    def stop(self) -> dict:
        with self._locked():
            return self._stop()

    def _stop(self) -> dict:
        st = self._state()
        if st is None:
            return self.status()
        if st.get("owner") != "host":
            raise HostError("foreign", "this engine was started from a terminal; close that window to stop it")
        pid, port = st["pid"], st["port"]
        code, _ = self.sys.http("POST", port, "/v1/shutdown", self._token())
        deadline = self.sys.clock() + (25 if code == 202 else 0)
        while self.sys.clock() < deadline and self.sys.alive(pid):
            self.sys.sleep(0.5)
        if self.sys.alive(pid):
            if not self.sys.name(pid).startswith("python"):
                paths.engine_state_path().unlink(missing_ok=True)
                raise HostError("notOurs", "the engine's process id now belongs to another program; not stopping it")
            self.sys.kill(pid)
            paths.engine_state_path().unlink(missing_ok=True)
        return self.status()

    def restart(self, profile: str) -> dict:
        return self.start(profile, force=True)

    def handle(self, msg: dict) -> dict:
        cmd = msg.get("cmd")
        profile = msg.get("profile")
        if cmd == "status":
            return self.status()
        if cmd == "stop":
            return self.stop()
        if cmd in ("start", "restart"):
            if not isinstance(profile, str):
                raise HostError("badProfile", "profile missing")
            return self.start(profile) if cmd == "start" else self.restart(profile)
        raise HostError("badRequest", "unknown command")


def serve_one(stdin, stdout, control: EngineControl | None = None) -> int:
    control = control or EngineControl()
    try:
        msg = read_message(stdin)
        if msg is None:
            return 0
        reply = control.handle(msg)
    except HostError as e:
        reply = {"ok": False, "error": e.code, "message": str(e)}
    except Exception as e:  # noqa: BLE001 - Chrome must always get an answer
        log.error("host failure", exc_info=True)
        reply = {"ok": False, "error": "internal", "message": f"{type(e).__name__}: see logs/host.log"}
    write_message(stdout, reply)
    return 0


def main() -> int:
    logs = paths.logs_dir()
    logs.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=logs / "host.log", level=logging.INFO, format="%(asctime)s %(message)s")
    return serve_one(sys.stdin.buffer, sys.stdout.buffer)


if __name__ == "__main__":
    sys.exit(main())
