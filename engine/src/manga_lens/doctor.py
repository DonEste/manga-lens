"""``manga-lens doctor``: checks everything the engine needs and says what to do about what is missing."""
from __future__ import annotations

import sys

from .config import Config
from .errors import MangaLensError
from .installer import sha256_file
from .models import Manifest, ModelStore
from .types import FAIL, OK, WARN, Check

__all__ = ["FAIL", "OK", "WARN", "Check", "run_checks", "format_report"]


def check_python() -> Check:
    v = sys.version_info
    ok = v >= (3, 11)
    return Check("python", OK if ok else FAIL, f"{v.major}.{v.minor}.{v.micro}" + ("" if ok else " (3.11 or newer is required)"))


def check_gpu() -> list[Check]:
    try:
        import torch
    except ImportError:
        return [Check("torch", WARN, "not installed; install the extra: pip install \"manga-lens[models]\"")]
    out = [Check("torch", OK, torch.__version__)]
    if not torch.cuda.is_available():
        out.append(Check("gpu", WARN, "no CUDA device; set device = \"cpu\" in config.toml (much slower)"))
        return out
    p = torch.cuda.get_device_properties(0)
    out.append(Check("gpu", OK, f"{p.name}, {p.total_memory // 2**20} MiB"))
    return out


def check_models(manifest: Manifest, store: ModelStore, config: Config, verify: bool = False) -> list[Check]:
    try:
        wanted = wanted_models(config, manifest, store)
    except MangaLensError:                       # reported by check_stages
        wanted = {cfg.model for cfg in config.stages().values() if cfg.model}
    out = []
    for key in sorted(wanted):
        try:
            model = manifest.model(key)
        except MangaLensError as e:
            out.append(Check(f"model {key}", FAIL, str(e)))
            continue
        folder = store.find(model)
        if folder is None:
            out.append(Check(f"model {key}", FAIL, "not on disk; run `manga-lens setup`"))
            continue
        if verify:
            bad = [f.name for f in model.files if sha256_file(folder / f.name) != f.sha256]
            if bad:
                out.append(Check(f"model {key}", FAIL, f"sha256 mismatch: {', '.join(bad)}"))
                continue
        out.append(Check(f"model {key}", OK, str(folder)))
    return out


def wanted_models(config: Config, manifest: Manifest, store: ModelStore) -> set[str]:
    """Every model the configured pipeline uses: the ``model`` of each stage and the stages' ``extra_models``."""
    from .factory import build_pipeline
    pipeline = build_pipeline(config, manifest, store)
    try:
        extra = {key for stage in pipeline.stages.values() for key in getattr(stage, "extra_models", ())}
    finally:
        pipeline.close()
    return {cfg.model for cfg in config.stages().values() if cfg.model} | extra


def check_stages(config: Config, manifest: Manifest, store: ModelStore) -> list[Check]:
    """Build the configured pipeline and ask each stage that has a ``diagnose()`` hook for its own checks."""
    from .factory import build_pipeline
    try:
        pipeline = build_pipeline(config, manifest, store)
    except MangaLensError as e:
        return [Check("configuration", FAIL, str(e))]
    try:
        out = [Check("configuration", OK, f"target language {config.target_language!r}")]
        for stage in pipeline.stages.values():
            hook = getattr(stage, "diagnose", None)
            if hook is not None:
                out.extend(hook())
        return out
    finally:
        pipeline.close()


def run_checks(config: Config, manifest: Manifest, store: ModelStore, verify: bool = False) -> list[Check]:
    return [check_python(), *check_gpu(), *check_models(manifest, store, config, verify),
            *check_stages(config, manifest, store)]


def format_report(checks: list[Check]) -> str:
    mark = {OK: "[ ok ]", WARN: "[warn]", FAIL: "[FAIL]"}
    return "\n".join(f"{mark[c.status]} {c.name}: {c.detail}" for c in checks)
