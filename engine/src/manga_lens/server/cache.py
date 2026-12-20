from __future__ import annotations

import json
import os
import re
import secrets
import threading
import zlib
from collections import OrderedDict
from pathlib import Path

from .. import paths

KEY_RE = re.compile(r"[0-9a-f]{64}")

_TMP_PREFIX = ".tmp-"


def image_mime_type(data: bytes) -> str | None:
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return None


def is_valid_key(key) -> bool:
    return isinstance(key, str) and KEY_RE.fullmatch(key) is not None


class DiskCache:
    def __init__(self, folder: Path | str | None = None, limit_bytes: int = 2 * 1024**3):
        self.folder = Path(folder) if folder else paths.cache_dir()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.limit = int(limit_bytes)
        self._lock = threading.RLock()
        self._index: OrderedDict[str, int] = OrderedDict()
        self._total = 0
        self._scan()


    @property
    def total_size(self) -> int:
        return self._total

    def __len__(self) -> int:
        return len(self._index)

    def __contains__(self, key) -> bool:
        return key in self._index


    def get(self, key: str):
        self._require_valid(key)
        with self._lock:
            if key not in self._index:
                return None
            try:
                meta = self._read_meta(key)
                webp = self._path(key, "webp").read_bytes()
                if (len(webp) != meta["size"] or zlib.crc32(webp) != meta["crc"]
                        or image_mime_type(webp) is None):
                    raise ValueError("corrupt entry")
            except (OSError, ValueError, KeyError, TypeError):
                self._discard(key)
                return None
            self._touch(key)
            return webp, meta["texts"]

    def get_texts(self, key: str):
        self._require_valid(key)
        with self._lock:
            if key not in self._index:
                return None
            try:
                texts = self._read_meta(key)["texts"]
            except (OSError, ValueError, KeyError, TypeError):
                self._discard(key)
                return None
            self._touch(key)
            return texts

    def put(self, key: str, webp: bytes, texts: list) -> bool:
        self._require_valid(key)
        meta = json.dumps({"v": 1, "size": len(webp), "crc": zlib.crc32(webp), "texts": texts},
                          ensure_ascii=False).encode("utf-8")
        total = len(webp) + len(meta)
        if total > self.limit:
            return False
        with self._lock:
            try:
                self._write(self._path(key, "webp"), webp)
                self._write(self._path(key, "json"), meta)
            except OSError:
                self._delete_files(key)
                self._total -= self._index.pop(key, 0)
                return False
            self._total -= self._index.pop(key, 0)
            self._index[key] = total
            self._total += total
            self._evict()
            return True


    @staticmethod
    def _require_valid(key):
        if not is_valid_key(key):
            raise ValueError("invalid cache key")

    def _path(self, key: str, ext: str) -> Path:
        return self.folder / f"{key}.{ext}"

    def _read_meta(self, key: str) -> dict:
        meta = json.loads(self._path(key, "json").read_bytes().decode("utf-8"))
        if not (isinstance(meta, dict) and isinstance(meta["size"], int) and isinstance(meta["crc"], int)
                and isinstance(meta["texts"], list)):
            raise ValueError("invalid metadata")
        return meta

    def _write(self, dest: Path, data: bytes) -> None:
        tmp = self.folder / f"{_TMP_PREFIX}{secrets.token_hex(8)}"
        try:
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, dest)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

    def _touch(self, key: str) -> None:
        self._index.move_to_end(key)
        try:
            os.utime(self._path(key, "json"))
        except OSError:
            pass

    def _delete_files(self, key: str) -> None:

        for ext in ("json", "webp"):
            try:
                self._path(key, ext).unlink()
            except OSError:
                pass

    def _discard(self, key: str) -> None:
        self._total -= self._index.pop(key, 0)
        self._delete_files(key)

    def _evict(self) -> None:
        while self._total > self.limit and self._index:
            key, size = self._index.popitem(last=False)
            self._total -= size
            self._delete_files(key)

    def _scan(self) -> None:
        entries = []
        jsons = set()
        for p in self.folder.iterdir():
            name = p.name
            try:
                if name.startswith(_TMP_PREFIX):
                    p.unlink()
                elif p.suffix == ".json" and is_valid_key(p.stem):
                    jsons.add(p.stem)
                    webp = self._path(p.stem, "webp")
                    if webp.exists():
                        st = p.stat()
                        entries.append((st.st_mtime, p.stem, st.st_size + webp.stat().st_size))
                    else:
                        p.unlink()
            except OSError:
                continue
        for p in self.folder.glob("*.webp"):
            if is_valid_key(p.stem) and p.stem not in jsons:
                try:
                    p.unlink()
                except OSError:
                    pass
        for _, key, size in sorted(entries):
            self._index[key] = size
            self._total += size
        self._evict()
