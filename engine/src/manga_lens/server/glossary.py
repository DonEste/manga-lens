"""User glossary: terms the translator must render in a fixed way (names, places, honorifics).

Stored as ``{"terms": {"<source>": "<rendering>"}}``. Strict validation, because the file is user-editable and the
terms end up inside a prompt: limits on count and length, strings only, no control characters.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
from pathlib import Path

MAX_TERMS = 500
MAX_SOURCE_CHARS = 40
MAX_TARGET_CHARS = 60
MAX_FILE_BYTES = 128 * 1024
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]")


class GlossaryError(ValueError):
    """The glossary content is not acceptable; the message is safe to show to the user."""


def validate_terms(terms: object) -> dict[str, str]:
    if not isinstance(terms, dict):
        raise GlossaryError("'terms' must be an object mapping source terms to renderings")
    if len(terms) > MAX_TERMS:
        raise GlossaryError(f"at most {MAX_TERMS} terms are allowed")
    clean: dict[str, str] = {}
    for source, target in terms.items():
        if not isinstance(source, str) or not isinstance(target, str):
            raise GlossaryError("terms and renderings must be strings")
        source, target = source.strip(), target.strip()
        if not source or not target:
            raise GlossaryError("terms and renderings must not be empty")
        if len(source) > MAX_SOURCE_CHARS or len(target) > MAX_TARGET_CHARS:
            raise GlossaryError(f"a term is limited to {MAX_SOURCE_CHARS} characters and a rendering to {MAX_TARGET_CHARS}")
        if _CONTROL.search(source) or _CONTROL.search(target):
            raise GlossaryError("control characters are not allowed")
        clean[source] = target
    return clean


def parse_document(data: bytes) -> dict[str, str]:
    """``data`` is the JSON text of a request or file: ``{"terms": {...}}``, and nothing else."""
    if len(data) > MAX_FILE_BYTES:
        raise GlossaryError("the glossary is too large")
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):      # RecursionError: deeply nested brackets
        raise GlossaryError("the glossary is not valid JSON") from None
    if not isinstance(doc, dict) or set(doc) != {"terms"}:
        raise GlossaryError('expected {"terms": {...}}')
    return validate_terms(doc["terms"])


def digest(terms: dict[str, str]) -> str:
    """Stable hash of the terms (independent of order). Part of the page cache key."""
    canonical = json.dumps(sorted(terms.items()), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class GlossaryStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._terms = self._load()

    def _load(self) -> dict[str, str]:
        try:
            return parse_document(self.path.read_bytes())
        except (OSError, GlossaryError):
            return {}

    def snapshot(self) -> tuple[dict[str, str], str]:
        """Terms and their digest as they are now; a request keeps this snapshot for its whole life."""
        with self._lock:
            terms = dict(self._terms)
        return terms, digest(terms)

    def replace(self, terms: dict[str, str]) -> None:
        """Validate, write atomically (a crash never leaves a half-written file), then publish."""
        terms = validate_terms(terms)
        data = json.dumps({"terms": terms}, ensure_ascii=False, indent=2).encode("utf-8")
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(6)}.tmp")
            try:
                with open(tmp, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.path)
            except BaseException:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                raise
            self._terms = terms
