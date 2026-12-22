"""Native messaging host, its registration, translator profiles and the shutdown route. No browser, no models."""
import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from manga_lens import host, host_install, paths, profiles
from manga_lens.config import load_config
from manga_lens.errors import ConfigError

from .test_server import Base

MANIFEST = Path(__file__).resolve().parents[2] / "extension" / "src" / "manifest.json"
KEY = json.loads(MANIFEST.read_text(encoding="utf-8"))["key"]


def frame(obj) -> bytes:
    body = json.dumps(obj).encode()
    return struct.pack("=I", len(body)) + body


def unframe(data: bytes) -> dict:
    (n,) = struct.unpack("=I", data[:4])
    return json.loads(data[4:4 + n])


class TempHome(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        patcher = mock.patch.dict(os.environ, {"MANGA_LENS_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)


class TestProfiles(unittest.TestCase):
    def test_a_profile_replaces_the_whole_translator_table(self):
        with tempfile.TemporaryDirectory() as d:
            user = Path(d) / "config.toml"
            user.write_text('[translator]\nadapter = "llama-json"\nmodel = "gemma-4-e4b"\nextra_args = ["-x"]\n'
                            '[typesetter]\nuppercase = false\n', encoding="utf-8")
            fast = load_config(user, "fast")
            self.assertEqual(fast.translator.model, "index-translate-2b")
            self.assertNotIn("extra_args", fast.translator.options)
            self.assertFalse(fast.typesetter.options["uppercase"])         # other sections still come from the user
            quality = load_config(user, "quality")
            self.assertEqual(quality.translator.model, "gemma-4-e4b")
            self.assertEqual(quality.translator.options["extra_args"], ["-ot", "token_embd=CPU"])
            self.assertEqual(quality.translator.options["prompt"], "manga")

    def test_no_profile_keeps_the_user_translator(self):
        self.assertEqual(load_config(None).translator.model, "index-translate-2b")

    def test_an_unknown_profile_is_a_config_error(self):
        with self.assertRaises(ConfigError):
            load_config(None, "turbo")

    def test_every_profile_model_is_in_the_manifest(self):
        from manga_lens.models import load_manifest
        manifest = load_manifest()
        for name in profiles.names():
            manifest.model(profiles.model_of(name))

    def test_profiles_cannot_be_changed_by_callers(self):
        t = profiles.translator_table("quality")
        t["model"] = "x"
        t["extra_args"].append("y")
        self.assertEqual(profiles.translator_table("quality")["model"], "gemma-4-e4b")
        self.assertEqual(profiles.translator_table("quality")["extra_args"], ["-ot", "token_embd=CPU"])


class TestShutdownRoute(Base):
    def test_health_reports_the_profile(self):
        srv = self.start_server(lambda: self.engine, profile="quality")
        self.assertTrue(srv.wait_ready(15))
        self.assertEqual(self.request("GET", "/v1/health", token=False, port=srv.port).json()["profile"], "quality")

    def test_shutdown_needs_the_token_and_sets_the_flag(self):
        self.assertEqual(self.request("POST", "/v1/shutdown", token=False).status, 401)
        self.assertFalse(self.srv.stop_requested.is_set())
        self.assertEqual(self.request("POST", "/v1/shutdown?x=1").status, 400)
        self.assertEqual(self.request("POST", "/v1/shutdown").status, 202)
        self.assertTrue(self.srv.stop_requested.is_set())

    def test_health_proves_the_token_without_revealing_it(self):
        import hashlib
        import hmac

        from .test_server import TOKEN
        nonce = "ab" * 16
        r = self.request("GET", f"/v1/health?nonce={nonce}", token=False)
        self.assertEqual(r.status, 200)
        body = json.loads(r.body)
        want = hmac.new(TOKEN.encode(), f"manga-lens-proof:{nonce}:{self.port}".encode(), hashlib.sha256).hexdigest()
        self.assertEqual(body["proof"], want)
        self.assertNotIn(TOKEN, r.body.decode())
        other = json.loads(self.request("GET", "/v1/health?nonce=" + "cd" * 16, token=False).body)["proof"]
        self.assertNotEqual(other, want, "a different nonce, a different proof")
        for bad in ("short", "ZZ" * 16, "a" * 200):
            self.assertEqual(self.request("GET", f"/v1/health?nonce={bad}", token=False).status, 400)
        self.assertNotIn("proof", json.loads(self.request("GET", "/v1/health", token=False).body))

    def test_shutdown_from_a_web_page_is_refused(self):
        r = self.request("POST", "/v1/shutdown", hdr={"Origin": "https://evil.example"})
        self.assertEqual(r.status, 403)
        self.assertFalse(self.srv.stop_requested.is_set())


class TestFraming(unittest.TestCase):
    def test_round_trip(self):
        out = io.BytesIO()
        host.write_message(out, {"a": "ñ"})
        self.assertEqual(host.read_message(io.BytesIO(out.getvalue())), {"a": "ñ"})

    def test_end_of_stream_and_short_messages(self):
        self.assertIsNone(host.read_message(io.BytesIO(b"")))
        self.assertIsNone(host.read_message(io.BytesIO(struct.pack("=I", 10) + b"{}")))

    def test_huge_or_non_object_messages_are_errors(self):
        with self.assertRaises(host.HostError):
            host.read_message(io.BytesIO(struct.pack("=I", 10**9)))
        with self.assertRaises(host.HostError):
            host.read_message(io.BytesIO(frame([1, 2])))


class FakeMachine:
    """A pretend engine process: spawn() writes the state file as `manga-lens serve` would."""

    def __init__(self, installed=("index-translate-2b", "gemma-4-e4b")):
        self.procs: dict[int, dict] = {}
        self.next_pid = 100
        self.installed_models = set(installed)
        self.spawned: list[list[str]] = []
        self.killed: list[int] = []
        self.shutdowns = 0
        self.names: dict[int, str] = {}
        self.dies_at_once = False
        self.ignores_shutdown = False
        self.t = 0.0

    def system(self) -> host.System:
        return host.System(alive=lambda pid: pid in self.procs, name=lambda pid: self.names.get(pid, "python.exe"),
                           kill=self.kill, spawn=self.spawn, http=self.http, sleep=self.sleep, clock=lambda: self.t,
                           python="py", installed=lambda key: key in self.installed_models)

    def sleep(self, s):
        self.t += s

    def spawn(self, args, log_path):
        self.spawned.append(args)
        pid = self.next_pid
        self.next_pid += 1
        if self.dies_at_once:
            return pid
        profile = args[args.index("--profile") + 1]
        owner = args[args.index("--owner") + 1] if "--owner" in args else "terminal"
        self.procs[pid] = {"port": int(args[args.index("--port") + 1]), "profile": profile}
        self.serve_writes_state = lambda: self.write_state(pid, profile, owner)
        return pid

    def write_state(self, pid, profile, owner):
        """What `manga-lens serve` writes once it listens."""
        paths.engine_state_path().parent.mkdir(parents=True, exist_ok=True)
        paths.engine_state_path().write_text(json.dumps({"pid": pid, "port": 8777, "profile": profile, "owner": owner}))

    def kill(self, pid):
        self.killed.append(pid)
        self.procs.pop(pid, None)

    def http(self, method, port, route, token=None, timeout=2.0):
        live = [p for p in self.procs.values() if p["port"] == port]
        if not live:
            return 0, {}
        if route == "/v1/health":
            if getattr(self, "serve_writes_state", None):         # the engine listens: serve records itself
                self.serve_writes_state()
                self.serve_writes_state = None
            return 200, {"status": "loading", "profile": live[0]["profile"]}
        if route == "/v1/shutdown":
            self.shutdowns += 1
            if token != paths.token_path().read_text().strip():
                return 401, {}
            if not self.ignores_shutdown:
                for pid in [k for k, v in self.procs.items() if v["port"] == port]:
                    del self.procs[pid]
                paths.engine_state_path().unlink(missing_ok=True)
            return 202, {}
        return 404, {}


class TestEngineControl(TempHome):
    def setUp(self):
        super().setUp()
        self.m = FakeMachine()
        self.ctl = host.EngineControl(self.m.system())

    def test_status_when_nothing_runs(self):
        st = self.ctl.status()
        self.assertTrue(st["ok"])
        self.assertFalse(st["running"])
        self.assertEqual(st["status"], "off")
        self.assertGreaterEqual(len(st["token"]), 20)
        self.assertEqual({p["name"] for p in st["profiles"]}, set(profiles.names()))
        self.assertTrue(all(p["installed"] for p in st["profiles"]))

    def test_start_runs_serve_with_the_profile_isolated(self):
        st = self.ctl.start("quality")
        self.assertTrue(st["running"])
        self.assertEqual(st["profile"], "quality")
        self.assertEqual(self.m.spawned, [["py", "-I", "-m", "manga_lens", "serve", "--port", "8777", "--profile", "quality",
                                           "--owner", "host"]])

    def test_start_with_the_same_profile_does_nothing(self):
        self.ctl.start("fast")
        self.ctl.start("fast")
        self.assertEqual(len(self.m.spawned), 1)

    def test_start_with_another_profile_restarts(self):
        self.ctl.start("fast")
        st = self.ctl.start("quality")
        self.assertEqual(self.m.shutdowns, 1)
        self.assertEqual(st["profile"], "quality")
        self.assertEqual(len(self.m.procs), 1)

    def test_stop_asks_the_engine_with_the_token(self):
        self.ctl.start("fast")
        st = self.ctl.stop()
        self.assertFalse(st["running"])
        self.assertEqual(self.m.killed, [])
        self.assertFalse(paths.engine_state_path().exists())

    def test_an_engine_that_does_not_stop_is_killed(self):
        self.ctl.start("fast")
        self.m.ignores_shutdown = True
        self.ctl.stop()
        self.assertEqual(self.m.killed, [100])

    def test_a_reused_pid_of_another_program_is_never_killed(self):
        self.ctl.start("fast")
        self.m.ignores_shutdown = True
        self.m.names[100] = "notepad.exe"
        self.ctl.stop()
        self.assertEqual(self.m.killed, [])

    def test_a_reused_pid_never_leaves_the_engine_stuck_in_starting(self):
        # the engine was killed from Task Manager (engine.json left behind) and Windows gave its pid to chrome.exe
        self.m.write_state(555, "fast", "host")
        self.m.procs[555] = {"port": 1, "profile": None}
        self.m.names[555] = "chrome.exe"
        self.assertEqual(self.ctl.status()["status"], "off")
        self.assertFalse(paths.engine_state_path().exists(), "the stale record is deleted")
        self.assertTrue(self.ctl.start("fast")["running"])
        self.assertEqual(self.m.killed, [])

    def test_an_engine_started_from_a_terminal_is_left_alone(self):
        self.m.procs[7] = {"port": 8777, "profile": None}
        self.m.write_state(7, None, "terminal")                     # serve always records itself, owner "terminal"
        for action in (lambda: self.ctl.start("fast"), lambda: self.ctl.start("quality"), self.ctl.stop,
                       lambda: self.ctl.restart("fast")):
            with self.assertRaises(host.HostError) as cm:
                action()
            self.assertEqual(cm.exception.code, "foreign")
        self.assertEqual((self.m.spawned, self.m.killed, self.m.shutdowns), ([], [], 0))

    def test_a_just_spawned_engine_counts_as_starting_until_the_grace_ends(self):
        self.m.procs[300] = {"port": 9, "profile": "fast"}          # alive, not listening on 8777 yet
        self.ctl._record_start(300, "fast")
        st = self.ctl.status()
        self.assertEqual((st["status"], st["owner"]), ("starting", "host"))
        self.m.t += host.START_GRACE_S + 1
        self.assertEqual(self.ctl.status()["status"], "off")

    def test_a_load_failure_is_reported_until_the_next_start(self):
        paths.engine_error_path().parent.mkdir(parents=True, exist_ok=True)
        paths.engine_error_path().write_text(json.dumps({"message": "model file is damaged", "at": 1}))
        st = self.ctl.status()
        self.assertEqual((st["status"], st["message"]), ("error", "model file is damaged"))
        self.ctl.start("fast")
        self.assertFalse(paths.engine_error_path().exists())
        self.assertNotIn("message", self.ctl.status())

    def test_only_one_start_or_stop_at_a_time(self):
        lock = paths.data_dir() / "host.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text("")
        with self.assertRaises(host.HostError) as cm:
            self.ctl.start("fast")
        self.assertEqual(cm.exception.code, "busy")
        old = os.path.getmtime(lock) - host.LOCK_STALE_S - 5        # left by a host that died
        os.utime(lock, (old, old))
        self.assertTrue(self.ctl.start("fast")["running"])
        self.assertFalse(lock.exists(), "released after the command")

    def test_stop_when_nothing_runs(self):
        self.assertFalse(self.ctl.stop()["running"])
        self.assertEqual(self.m.shutdowns, 0)

    def test_a_stale_state_file_is_ignored(self):
        paths.engine_state_path().parent.mkdir(parents=True, exist_ok=True)
        paths.engine_state_path().write_text(json.dumps({"pid": 4242, "port": 8777, "profile": "fast"}))
        self.assertEqual(self.ctl.status()["status"], "off")
        self.assertFalse(paths.engine_state_path().exists())
        self.assertEqual(len(self.ctl.start("quality") and self.m.spawned), 1)

    def test_a_missing_model_or_unknown_profile_is_refused(self):
        self.m.installed_models.discard("gemma-4-e4b")
        with self.assertRaises(host.HostError) as cm:
            self.ctl.start("quality")
        self.assertEqual(cm.exception.code, "missingModel")
        with self.assertRaises(host.HostError) as cm:
            self.ctl.start("turbo")
        self.assertEqual(cm.exception.code, "badProfile")
        self.assertEqual(self.m.spawned, [])

    def test_an_engine_that_dies_at_once_is_reported(self):
        self.m.dies_at_once = True
        with self.assertRaises(host.HostError) as cm:
            self.ctl.start("fast")
        self.assertEqual(cm.exception.code, "startFailed")

    def test_serve_one_answers_errors_as_messages(self):
        for msg, code in (({"cmd": "nope"}, "badRequest"), ({"cmd": "start"}, "badProfile")):
            out = io.BytesIO()
            host.serve_one(io.BytesIO(frame(msg)), out, self.ctl)
            reply = unframe(out.getvalue())
            self.assertFalse(reply["ok"])
            self.assertEqual(reply["error"], code)

    def test_serve_one_hides_internal_errors(self):
        class Broken(host.EngineControl):
            def status(self):
                raise RuntimeError("C:/secret/path")
        out = io.BytesIO()
        with self.assertLogs("manga_lens.host", "ERROR"):
            host.serve_one(io.BytesIO(frame({"cmd": "status"})), out, Broken(self.m.system()))
        reply = unframe(out.getvalue())
        self.assertEqual(reply["error"], "internal")
        self.assertNotIn("secret", reply["message"])

    def test_serve_one_with_a_status_request(self):
        out = io.BytesIO()
        host.serve_one(io.BytesIO(frame({"cmd": "status"})), out, self.ctl)
        self.assertTrue(unframe(out.getvalue())["ok"])


class FakeRegistry:
    HKEY_CURRENT_USER = "HKCU"
    REG_SZ = 1

    def __init__(self):
        self.values = {}

    class _Key:
        def __init__(self, reg, path):
            self.reg, self.path = reg, path

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def CreateKey(self, root, path):  # noqa: N802 - winreg's names
        return self._Key(self, path)

    def SetValueEx(self, key, name, _reserved, kind, value):  # noqa: N802
        self.values[key.path] = value

    def DeleteKey(self, root, path):  # noqa: N802
        if path not in self.values:
            raise OSError("missing")
        del self.values[path]


class TestHostInstall(TempHome):
    def test_extension_id_from_a_key(self):
        ext = host_install.extension_id(KEY)
        self.assertEqual(len(ext), 32)
        self.assertTrue(set(ext) <= set("abcdefghijklmnop"))
        with self.assertRaises(ValueError):
            host_install.extension_id("not base64!")

    def test_the_repository_manifest_has_a_fixed_key(self):
        self.assertEqual(host_install.extension_id_from_manifest(MANIFEST), host_install.extension_id(KEY))

    def test_a_manifest_without_key_is_an_error(self):
        m = self.home / "manifest.json"
        m.write_text("{}")
        with self.assertRaises(ValueError):
            host_install.extension_id_from_manifest(m)

    def test_only_valid_ids_are_accepted(self):
        for bad in ("", "x" * 32, "a" * 31, "chrome-extension://" + "a" * 32):
            with self.assertRaises(ValueError):
                host_install.host_manifest(Path("h.cmd"), bad)

    def test_windows_registration(self):
        reg = FakeRegistry()
        done = host_install.install("a" * 32, python="C:/py/python.exe", registry=reg, platform="win32")
        self.assertEqual(done, ["chrome", "edge"])
        manifest_path = Path(reg.values[r"Software\Google\Chrome\NativeMessagingHosts\com.manga_lens.engine"])
        manifest = json.loads(manifest_path.read_text())
        self.assertEqual(manifest["allowed_origins"], ["chrome-extension://" + "a" * 32 + "/"])
        self.assertEqual(manifest["type"], "stdio")
        launcher = Path(manifest["path"]).read_text()
        self.assertIn(f'set "MANGA_LENS_HOME={self.home}"', launcher)
        self.assertIn("-I -m manga_lens.host", launcher)
        host_install.uninstall(registry=reg, platform="win32")
        self.assertEqual(reg.values, {})
        self.assertFalse(manifest_path.exists())

    def test_paths_that_would_break_the_launcher_are_refused(self):
        with self.assertRaises(ValueError):
            host_install.write_launcher(self.home, 'C:/a"b/python.exe')
        with mock.patch.dict(os.environ, {"MANGA_LENS_MODELS": "D:/100%/models"}), self.assertRaises(ValueError):
            host_install.write_launcher(self.home, "C:/py/python.exe")

    def test_models_folder_is_passed_on(self):
        with mock.patch.dict(os.environ, {"MANGA_LENS_MODELS": "D:/models"}):
            text = host_install.write_launcher(self.home, "C:/py/python.exe", "win32").read_text()
            sh = host_install.write_launcher(self.home, "/usr/bin/python3", "linux").read_text()
        self.assertIn('set "MANGA_LENS_MODELS=D:/models"', text)
        self.assertIn("MANGA_LENS_MODELS='D:/models'", sh)
        self.assertTrue(sh.startswith("#!/bin/sh"))


if __name__ == "__main__":
    unittest.main()


class TestCommands(TempHome):
    """handle(): every command the popup can send, and the replies for bad ones."""

    def setUp(self):
        super().setUp()
        self.m = FakeMachine()
        self.ctl = host.EngineControl(self.m.system())

    def test_stop_and_restart_through_handle(self):
        self.ctl.handle({"cmd": "start", "profile": "fast"})
        restarted = self.ctl.handle({"cmd": "restart", "profile": "quality"})
        self.assertEqual(restarted["profile"], "quality")
        self.assertEqual(self.m.shutdowns, 1)
        stopped = self.ctl.handle({"cmd": "stop"})
        self.assertFalse(stopped["running"])

    def test_restart_with_the_same_profile_still_restarts(self):
        self.ctl.handle({"cmd": "start", "profile": "fast"})
        self.ctl.handle({"cmd": "restart", "profile": "fast"})
        self.assertEqual(len(self.m.spawned), 2)

    def test_a_profile_that_is_not_text_is_refused(self):
        for bad in (None, 3, ["fast"], {"name": "fast"}):
            with self.assertRaises(host.HostError) as e:
                self.ctl.handle({"cmd": "start", "profile": bad})
            self.assertEqual(e.exception.code, "badProfile")

    def test_an_empty_message_gets_no_reply(self):
        out = io.BytesIO()
        self.assertEqual(host.serve_one(io.BytesIO(b""), out, self.ctl), 0)
        self.assertEqual(out.getvalue(), b"")


class TestProcessHelpers(TempHome):
    """The real process helpers, on this machine (no engine involved)."""

    def test_this_process_is_alive_and_is_python(self):
        self.assertTrue(host._pid_alive(os.getpid()))
        self.assertTrue(host._process_name(os.getpid()).startswith("python"))

    def test_impossible_pids(self):
        self.assertFalse(host._pid_alive(0))
        self.assertFalse(host._pid_alive(-5))
        self.assertEqual(host._process_name(2**31 - 7), "")

    def test_spawn_runs_detached_with_output_in_the_log_and_rotates_a_big_log(self):
        import sys
        import time
        log_path = self.home / "logs" / "engine.log"
        log_path.parent.mkdir(parents=True)
        log_path.write_bytes(b"x" * (host.LOG_LIMIT + 1))
        pid = host._spawn([sys.executable, "-I", "-c", "print('hello from the child')"], log_path)
        self.assertGreater(pid, 0)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and b"hello" not in log_path.read_bytes():
            time.sleep(0.1)
        self.assertIn(b"hello from the child", log_path.read_bytes())
        self.assertTrue(log_path.with_suffix(".old.log").exists(), "the big log was kept as .old.log")
        while time.monotonic() < deadline and host._pid_alive(pid):
            time.sleep(0.1)
        self.assertFalse(host._pid_alive(pid))

    def test_http_reports_status_codes_and_unreachable_ports(self):
        import http.server
        import socket
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                ok = self.headers.get("Authorization") == "Bearer good-token"
                body = b'{"ok": true}' if ok else b""
                self.send_response(202 if ok else 401)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]
        self.assertEqual(host._http("POST", port, "/v1/shutdown", "good-token"), (202, {"ok": True}))
        self.assertEqual(host._http("POST", port, "/v1/shutdown", "bad"), (401, {}))
        with socket.socket() as s:                         # a port nobody listens on
            s.bind(("127.0.0.1", 0))
            free = s.getsockname()[1]
        self.assertEqual(host._http("GET", free, "/v1/health", timeout=1), (0, {}))


class TestServeRecords(TempHome):
    """What `manga-lens serve` leaves for the native host: its owner while it runs, its load error, no stale local.json."""

    def _serve(self, *extra):
        import threading

        from manga_lens import cli
        result = {}
        t = threading.Thread(target=lambda: result.setdefault("code", cli.main(
            ["serve", "--fake-engine", "--delay", "0", "--port", "0", *extra])), daemon=True)
        t.start()
        return t, result

    def _wait(self, cond, timeout=20):
        import time
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_a_host_engine_records_its_owner_and_removes_its_local_json_on_exit(self):
        ext = self.home / "ext"
        t, result = self._serve("--owner", "host", "--extension-dir", str(ext))
        self.assertTrue(self._wait(lambda: paths.engine_state_path().exists() and (ext / "local.json").exists()))
        st = json.loads(paths.engine_state_path().read_text())
        self.assertEqual(st["owner"], "host")
        token = paths.token_path().read_text().strip()
        self.assertEqual(host._http("POST", st["port"], "/v1/shutdown", token)[0], 202)
        t.join(20)
        self.assertEqual(result.get("code"), 0)
        self.assertFalse(paths.engine_state_path().exists())
        self.assertFalse((ext / "local.json").exists())

    def test_a_load_failure_is_written_for_the_host(self):
        from manga_lens.errors import MangaLensError

        class Broken:
            def __init__(self, *a):
                raise MangaLensError("the translation model is damaged; run setup again")
        with mock.patch("manga_lens.server.fake.FakeEngine", Broken), self.assertLogs("manga_lens", "ERROR"):
            t, result = self._serve()
            t.join(20)
        self.assertEqual(result.get("code"), 1)
        msg = json.loads(paths.engine_error_path().read_text())["message"]
        self.assertIn("damaged", msg)
        self.assertEqual(host.EngineControl(FakeMachine().system()).status()["status"], "error")
