"""Downloads models and the llama.cpp runtime listed in ``models.toml``: HTTPS only, verified, installed atomically."""
from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import stat
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from . import paths
from .errors import MangaLensError
from .models import Manifest, ModelStore, RuntimeInfo

CHUNK = 1 << 20
USER_AGENT = "manga-lens-setup"
MAX_ZIP_FILES = 2000
MAX_ZIP_BYTES = 2 * 1024**3
Progress = Callable[[str, int, int], None]


class DownloadError(MangaLensError):
    pass


@dataclass
class Plan:
    """What `setup` would fetch: files with their destination and size."""

    items: list[tuple[str, str, int, str, Path]]       # (label, url, size, sha256, destination)

    @property
    def total_bytes(self) -> int:
        return sum(i[2] for i in self.items)


class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects (Hugging Face and GitHub redirect to a CDN) but never to a plain-HTTP URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise DownloadError(f"refusing to follow a redirect to a non-HTTPS URL: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HttpsOnlyRedirects)


def _require_https(url: str) -> None:
    if not url.lower().startswith("https://"):
        raise DownloadError(f"refusing a non-HTTPS URL: {url}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def download_verified(url: str, dest: Path, size: int, sha256: str, progress: Progress | None = None,
                      opener: Callable | None = None) -> None:
    """Stream ``url`` to a temporary file next to ``dest``, check size and sha256, then rename into place.

    Nothing is left at ``dest`` unless the content is exactly what the manifest says.
    """
    _require_https(url)
    if not sha256:
        raise DownloadError(f"no sha256 is pinned for {dest.name}; refusing to install an unverified file")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{secrets.token_hex(6)}.part")
    h = hashlib.sha256()
    done = 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with (opener or _OPENER.open)(req, timeout=60) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(CHUNK)
                if not chunk:
                    break
                done += len(chunk)
                if done > size:
                    raise DownloadError(f"{dest.name}: the server sent more than the expected {size} bytes")
                h.update(chunk)
                f.write(chunk)
                if progress:
                    progress(dest.name, done, size)
            f.flush()
            os.fsync(f.fileno())
        if done != size:
            raise DownloadError(f"{dest.name}: expected {size} bytes, received {done}")
        if h.hexdigest() != sha256.lower():
            raise DownloadError(f"{dest.name}: sha256 mismatch (the file was corrupted or has changed upstream)")
        os.replace(tmp, dest)
    except urllib.error.URLError as e:
        raise DownloadError(f"{dest.name}: download failed: {e.reason}") from e
    except OSError as e:
        raise DownloadError(f"{dest.name}: {e}") from e
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def safe_extract(archive: Path, dest: Path) -> list[Path]:
    """Extract a zip refusing absolute paths, ``..`` escapes, symlinks and absurd sizes (zip-slip, zip bombs)."""
    dest = dest.resolve()
    written: list[Path] = []
    with zipfile.ZipFile(archive) as z:
        infos = z.infolist()
        if len(infos) > MAX_ZIP_FILES:
            raise DownloadError("the archive has too many entries")
        if sum(i.file_size for i in infos) > MAX_ZIP_BYTES:
            raise DownloadError("the archive is too large when extracted")
        for info in infos:
            name = info.filename
            target = (dest / name).resolve()
            if name.startswith(("/", "\\")) or ":" in name.split("/")[0] or not target.is_relative_to(dest):
                raise DownloadError(f"unsafe path in the archive: {name!r}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise DownloadError(f"symbolic link in the archive: {name!r}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            written.append(target)
    return written


def plan_models(manifest: Manifest, store: ModelStore, keys: Iterable[str]) -> Plan:
    items = []
    for key in keys:
        model = manifest.model(key)
        if store.find(model) is not None:
            continue
        root = store.download_root
        folder = ModelStore.snapshot(root, model)
        for f in model.files:
            dest = folder / f.name
            if dest.is_file() and dest.stat().st_size == f.size:
                continue
            items.append((f"{model.key}/{f.name}", model.url(f), f.size, f.sha256, dest))
    return Plan(items)


def install_models(plan: Plan, progress: Progress | None = None, opener: Callable | None = None) -> None:
    for _label, url, size, sha256, dest in plan.items:
        download_verified(url, dest, size, sha256, progress, opener)


def runtime_dir(info: RuntimeInfo) -> Path:
    return paths.data_dir() / "runtime" / f"llama-{info.version}"


def install_runtime(info: RuntimeInfo, progress: Progress | None = None, opener: Callable | None = None) -> Path:
    """Fetch the llama.cpp release zip, verify it, extract it safely and return the llama-server path."""
    folder = runtime_dir(info)
    exe = next(iter(sorted(folder.glob(f"**/{info.executable}"))), None) if folder.is_dir() else None
    if exe is not None:
        return exe
    _require_https(info.url)
    if not info.sha256:
        raise DownloadError("the llama.cpp archive has no pinned sha256 in models.toml; refusing to install it")
    folder.parent.mkdir(parents=True, exist_ok=True)
    archive = folder.parent / f".llama-{info.version}.{secrets.token_hex(6)}.zip"
    staging = folder.parent / f".llama-{info.version}.{secrets.token_hex(6)}.tmp"
    try:
        download_verified(info.url, archive, info.size, info.sha256, progress, opener)
        safe_extract(archive, staging)
        found = next(iter(sorted(staging.glob(f"**/{info.executable}"))), None)
        if found is None:
            raise DownloadError(f"{info.executable} is not in the archive")
        os.replace(staging, folder)
    finally:
        try:
            archive.unlink()
        except OSError:
            pass
        shutil.rmtree(staging, ignore_errors=True)
    return next(iter(sorted(folder.glob(f"**/{info.executable}"))))
