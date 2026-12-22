"""Command line: ``manga-lens serve | setup | doctor``."""
from __future__ import annotations

import argparse
import errno
import json
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path

from . import __version__, paths, profiles
from .config import Config, load_config
from .errors import MangaLensError
from .models import ModelStore, load_manifest

DEFAULT_PORT = 8777


def _add_config(p: argparse.ArgumentParser) -> None:
    p.add_argument("--config", default=None, help="config.toml (default: ~/.manga-lens/config.toml if it exists)")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="manga-lens", description="Local manga page translator.")
    ap.add_argument("--version", action="version", version=f"manga-lens {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    s = sub.add_parser("serve", help="run the local HTTP server used by the browser extension")
    _add_config(s)
    s.add_argument("--port", type=int, default=DEFAULT_PORT, help="0 picks a free port")
    s.add_argument("--token-file", default=None, help="access token file (default: ~/.manga-lens/token)")
    s.add_argument("--cache-dir", default=None, help="page cache folder (default: ~/.manga-lens/cache)")
    s.add_argument("--cache-limit-mb", type=int, default=2048)
    s.add_argument("--max-pending", type=int, default=32)
    s.add_argument("--profile", choices=profiles.names(), default=None,
                   help="translator preset (replaces [translator] of the config): fast or quality")
    s.add_argument("--extension-dir", default=None,
                   help="write local.json ({port, token}) here so the unpacked extension finds the server")
    s.add_argument("--owner", choices=("terminal", "host"), default="terminal", help=argparse.SUPPRESS)  # set by the native host
    s.add_argument("--fake-engine", action="store_true", help="test engine: draws a frame instead of translating")
    s.add_argument("--delay", type=float, default=0.5, help="seconds the fake engine takes per page")

    u = sub.add_parser("setup", help="download the models and the llama.cpp runtime listed in models.toml")
    _add_config(u)
    u.add_argument("--yes", "-y", action="store_true", help="do not ask for confirmation")
    u.add_argument("--all", action="store_true", help="every model in the manifest, not only the configured ones")
    u.add_argument("--no-runtime", action="store_true", help="skip llama.cpp")
    u.add_argument("--profile", action="append", choices=profiles.names(), default=None,
                   help="also download the translator of this profile (repeatable)")

    h = sub.add_parser("install-host", help="let the browser extension start and stop the engine (native messaging)")
    group = h.add_mutually_exclusive_group(required=True)
    group.add_argument("--extension-id", help="id of the extension allowed to use the host")
    group.add_argument("--manifest", help="the extension's manifest.json (the id is computed from its key)")
    group.add_argument("--uninstall", action="store_true", help="remove the registration")

    d = sub.add_parser("doctor", help="check the GPU, models, llama-server and fonts")
    _add_config(d)
    d.add_argument("--verify", action="store_true", help="also verify the sha256 of every model file (slow)")
    return ap


def _load_config(path: str | None, profile: str | None = None) -> Config:
    if path is None and paths.config_path().is_file():
        path = str(paths.config_path())
    return load_config(path, profile)


def write_engine_state(path: Path, port: int, profile: str | None, owner: str = "terminal") -> None:
    """Records the running engine for the native host: only an engine with owner "host" may be stopped by it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"pid": os.getpid(), "port": port, "profile": profile, "owner": owner}), encoding="utf-8")
    os.replace(tmp, path)


def _write_engine_error(message: str) -> None:
    try:
        paths.engine_error_path().parent.mkdir(parents=True, exist_ok=True)
        paths.engine_error_path().write_text(json.dumps({"message": message, "at": time.time()}), encoding="utf-8")
    except OSError:
        pass


def _remove_local_json(directory: Path, port: int, token: str) -> None:
    """Removes the local.json this server wrote, so a later engine started elsewhere is not shadowed by it."""
    path = directory / "local.json"
    try:
        if json.loads(path.read_text(encoding="utf-8")) == {"port": port, "token": token}:
            path.unlink()
    except (OSError, ValueError):
        pass


def remove_engine_state(path: Path) -> None:
    """Removes the state file if it is still ours (a newer engine may have replaced it)."""
    try:
        if json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
            path.unlink()
    except (OSError, ValueError, AttributeError):
        pass


# ---------------------------------------------------------------- serve
def cmd_serve(a: argparse.Namespace) -> int:
    from .server.app import create_server
    from .server.auth import load_or_create_token, write_local_json
    from .server.fake import FakeEngine

    token_file = Path(a.token_file) if a.token_file else paths.token_path()
    token = load_or_create_token(token_file)
    if a.fake_engine:
        factory = lambda: FakeEngine(a.delay)  # noqa: E731
    else:
        from .factory import build_pipeline
        paths.force_offline()
        pipeline = build_pipeline(_load_config(a.config, a.profile), load_manifest(), ModelStore())   # config errors stop us here

        def factory():
            return pipeline.load()

    try:
        srv = create_server(factory, token, cache_dir=a.cache_dir, cache_limit=a.cache_limit_mb * 1024 * 1024,
                            port=a.port, max_pending=a.max_pending, profile=a.profile)
    except OSError as e:
        if e.errno not in (errno.EADDRINUSE, errno.EACCES):
            raise
        raise MangaLensError(f"port {a.port} is already in use. Is manga-lens running in another window? "
                             "Close it first, or choose another port with --port.") from e
    if a.extension_dir:
        write_local_json(Path(a.extension_dir), srv.port, token)
    srv.start()
    state = paths.engine_state_path()
    write_engine_state(state, srv.port, a.profile, a.owner)
    paths.engine_error_path().unlink(missing_ok=True)
    print(f"Listening on http://127.0.0.1:{srv.port} (token file: {token_file}). Ctrl+C to stop.", flush=True)

    stop = threading.Event()
    for name in ("SIGINT", "SIGBREAK", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, lambda *_: stop.set())
            except (ValueError, OSError):
                pass
    try:
        while not stop.wait(0.5) and srv.status != "error" and not srv.stop_requested.is_set():
            pass                                                  # a failed engine must not keep the port
    finally:
        failed = srv.status == "error"
        if failed:
            _write_engine_error(srv.error_message or "the engine failed to load")
        remove_engine_state(state)
        if a.extension_dir:
            _remove_local_json(Path(a.extension_dir), srv.port, token)
        srv.stop()
        print("Server stopped.", flush=True)
    return 1 if failed else 0


# ---------------------------------------------------------------- setup
def _mb(n: int) -> str:
    return f"{n / 2**20:.0f} MiB"


def cmd_setup(a: argparse.Namespace) -> int:
    from . import installer
    from .factory import build_pipeline
    config = _load_config(a.config)
    manifest, store = load_manifest(), ModelStore()
    wanted_models = {c.model for c in config.stages().values() if c.model}
    wanted_models |= {profiles.model_of(p) for p in a.profile or ()}
    keys = sorted(manifest.models) if a.all else sorted(wanted_models)
    plan = installer.plan_models(manifest, store, keys)
    runtime = None
    if not a.no_runtime:
        pipeline = build_pipeline(config, manifest, store)
        try:
            wanted = {getattr(st, "missing_runtime", None) for st in pipeline.stages.values()} - {None}
        finally:
            pipeline.close()
        for key in sorted(wanted):
            info = manifest.runtimes.get(key)
            if info is None:
                continue
            if info.platform and info.platform != sys.platform:
                print(f"Note: {info.description} is only provided for {info.platform}; install the {key} "
                      "runtime for your platform yourself (see the README).")
            else:
                runtime = info
    if not plan.items and runtime is None:
        print("Nothing to download: everything is already in place.")
        return 0
    total = plan.total_bytes + (runtime.size if runtime else 0)
    print(f"About to download {len(plan.items) + (1 if runtime else 0)} file(s), {_mb(total)} in total:")
    for label, url, size, _sha, dest in plan.items:
        print(f"  {label}  {_mb(size)}\n    from {url}\n    to   {dest}")
    if runtime:
        print(f"  llama.cpp {runtime.version}  {_mb(runtime.size)}\n    from {runtime.url}")
    if not a.yes:
        if not sys.stdin.isatty():
            print("Not a terminal: pass --yes to download without asking.", file=sys.stderr)
            return 2
        if input("Download now? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Cancelled.")
            return 1
    last = {"name": None, "pct": -1}

    def progress(name: str, done: int, size: int) -> None:
        pct = int(done * 100 / size) if size else 100
        if name != last["name"] or pct >= last["pct"] + 5 or done == size:
            last.update(name=name, pct=pct)
            print(f"  {name}: {pct}%", flush=True)

    installer.install_models(plan, progress)
    if runtime:
        exe = installer.install_runtime(runtime, progress)
        print(f"llama-server installed at {exe}")
    print("Done. Run `manga-lens doctor` to check the installation.")
    return 0


# ---------------------------------------------------------------- install-host
def cmd_install_host(a: argparse.Namespace) -> int:
    from . import host_install
    if a.uninstall:
        host_install.uninstall()
        print("Native messaging host removed.")
        return 0
    try:
        ext_id = a.extension_id or host_install.extension_id_from_manifest(Path(a.manifest))
        browsers = host_install.install(ext_id)
    except (OSError, ValueError) as e:
        raise MangaLensError(str(e)) from e
    print(f"Native messaging host registered for {', '.join(browsers) or 'no browser'} (extension {ext_id}).")
    return 0


# ---------------------------------------------------------------- doctor
def cmd_doctor(a: argparse.Namespace) -> int:
    from . import doctor
    config = _load_config(a.config)
    checks = doctor.run_checks(config, load_manifest(), ModelStore(), a.verify)
    print(doctor.format_report(checks))
    return 1 if any(c.status == doctor.FAIL for c in checks) else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    try:
        commands = {"serve": cmd_serve, "setup": cmd_setup, "doctor": cmd_doctor, "install-host": cmd_install_host}
        return commands[args.command](args)
    except MangaLensError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
