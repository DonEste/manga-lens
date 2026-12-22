"""The local access token and the ``local.json`` file the browser extension reads to find the server."""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path


def load_or_create_token(path: Path) -> str:
    """Read the token, creating it (random, owner-only permissions) on first use. Never print the result."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(path.parent, 0o700)                  # the data folder holds the token, cache and logs: owner only
    if not path.exists():
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_urlsafe(32))
        except FileExistsError:
            pass
    return path.read_text(encoding="utf-8").strip()


def write_local_json(directory: Path, port: int, token: str) -> Path:
    """Atomically write ``{"port", "token"}`` into the extension folder (the extension is loaded unpacked from there)."""
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / "local.json"
    tmp = directory / f".local.json.{secrets.token_hex(6)}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)   # it holds the token: owner only on POSIX
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"port": port, "token": token}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return dest
