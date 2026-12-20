"""Helper for adapters: a short hash of their settings and of the code that shapes their output."""
from __future__ import annotations

import hashlib
from pathlib import Path
from types import ModuleType


def fingerprint(settings: object, *modules: ModuleType) -> str:
    """Hash ``settings`` (any value with a stable ``repr``) together with the source files of ``modules``.

    Hashing the code means a change to an algorithm invalidates cached pages without anyone remembering to bump a version.
    """
    h = hashlib.sha256()
    h.update(repr(settings).encode("utf-8"))
    for module in modules:
        h.update(module.__name__.encode("utf-8"))
        path = getattr(module, "__file__", None)
        if path:
            try:
                h.update(Path(path).read_bytes())
            except OSError:
                pass
    return h.hexdigest()[:16]
