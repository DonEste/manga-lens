"""Registers the native messaging host (host.py) with Chrome and Edge for the current user.

Writes a small launcher and the host manifest into ``<data dir>/native`` and points the browser at the manifest
(Windows: a registry value under HKCU; Linux and macOS: a JSON file in the browser's profile folder). Only the
extension whose id is in ``allowed_origins`` can start the host.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
from pathlib import Path

from . import paths

HOST_NAME = "com.manga_lens.engine"

# Windows: registry keys (under HKEY_CURRENT_USER) that point at the manifest.
WINDOWS_KEYS = {
    "chrome": r"Software\Google\Chrome\NativeMessagingHosts",
    "edge": r"Software\Microsoft\Edge\NativeMessagingHosts",
}
# Linux / macOS: folders that hold the manifest itself.
POSIX_DIRS = {
    "linux": {"chrome": "~/.config/google-chrome/NativeMessagingHosts",
              "chromium": "~/.config/chromium/NativeMessagingHosts"},
    "darwin": {"chrome": "~/Library/Application Support/Google/Chrome/NativeMessagingHosts",
               "chromium": "~/Library/Application Support/Chromium/NativeMessagingHosts"},
}


def extension_id(public_key_b64: str) -> str:
    """Chrome's extension id for the ``key`` of a manifest: sha256 of the key, first 16 bytes, hex digits a-p."""
    der = base64.b64decode(public_key_b64, validate=True)
    return "".join(chr(ord("a") + int(c, 16)) for c in hashlib.sha256(der).hexdigest()[:32])


def extension_id_from_manifest(manifest: Path) -> str:
    key = json.loads(manifest.read_text(encoding="utf-8")).get("key")
    if not isinstance(key, str):
        raise ValueError(f"{manifest} has no \"key\": the extension id would change with its folder")
    return extension_id(key)


def native_dir() -> Path:
    return paths.data_dir() / "native"


def write_launcher(folder: Path, python: str, platform: str = sys.platform) -> Path:
    """The program Chrome runs. It sets MANGA_LENS_HOME so the host finds the same data folder as the installer."""
    folder.mkdir(parents=True, exist_ok=True)
    env = {"MANGA_LENS_HOME": str(paths.data_dir())}
    if os.environ.get("MANGA_LENS_MODELS"):
        env["MANGA_LENS_MODELS"] = os.environ["MANGA_LENS_MODELS"]
    for value in (*env.values(), python):
        if any(c in value for c in '"%\'\n\r'):
            raise ValueError(f"unsupported character in path: {value!r}")
    if platform == "win32":
        path = folder / "manga-lens-host.cmd"
        lines = ["@echo off", *(f'set "{k}={v}"' for k, v in env.items()), f'"{python}" -I -m manga_lens.host %*']
        path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    else:
        path = folder / "manga-lens-host.sh"
        exports = " ".join(f"{k}='{v}'" for k, v in env.items())
        path.write_text(f"#!/bin/sh\n{exports} exec '{python}' -I -m manga_lens.host \"$@\"\n", encoding="utf-8")
        path.chmod(0o755)
    return path


def host_manifest(launcher: Path, ext_id: str) -> dict:
    if len(ext_id) != 32 or not all("a" <= c <= "p" for c in ext_id):
        raise ValueError(f"not an extension id: {ext_id!r}")
    return {
        "name": HOST_NAME,
        "description": "manga-lens: starts and stops the local translation engine",
        "path": str(launcher),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{ext_id}/"],
    }


def _winreg():
    import winreg
    return winreg


def install(ext_id: str, python: str | None = None, registry=None, platform: str = sys.platform) -> list[str]:
    """Writes launcher and manifest and registers them. Returns where it was registered."""
    folder = native_dir()
    launcher = write_launcher(folder, python or sys.executable, platform)
    manifest = folder / f"{HOST_NAME}.json"
    manifest.write_text(json.dumps(host_manifest(launcher, ext_id), indent=2), encoding="utf-8")
    done = []
    if platform == "win32":
        reg = registry or _winreg()
        for browser, key in WINDOWS_KEYS.items():
            with reg.CreateKey(reg.HKEY_CURRENT_USER, f"{key}\\{HOST_NAME}") as k:
                reg.SetValueEx(k, "", 0, reg.REG_SZ, str(manifest))
            done.append(browser)
    else:
        for browser, d in POSIX_DIRS.get(platform, {}).items():
            target = Path(d).expanduser()
            target.mkdir(parents=True, exist_ok=True)
            (target / f"{HOST_NAME}.json").write_text(manifest.read_text(encoding="utf-8"), encoding="utf-8")
            done.append(browser)
    return done


def uninstall(registry=None, platform: str = sys.platform) -> None:
    if platform == "win32":
        reg = registry or _winreg()
        for key in WINDOWS_KEYS.values():
            try:
                reg.DeleteKey(reg.HKEY_CURRENT_USER, f"{key}\\{HOST_NAME}")
            except OSError:
                pass
    else:
        for d in POSIX_DIRS.get(platform, {}).values():
            (Path(d).expanduser() / f"{HOST_NAME}.json").unlink(missing_ok=True)
    for name in (f"{HOST_NAME}.json", "manga-lens-host.cmd", "manga-lens-host.sh"):
        (native_dir() / name).unlink(missing_ok=True)
