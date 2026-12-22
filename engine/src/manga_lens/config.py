"""Typed settings read from ``config.toml``, with defaults and clear validation errors."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from .errors import ConfigError

DEFAULT_CONFIG_PATH = Path(__file__).with_name("default_config.toml")
STAGE_NAMES = ("detector", "reader", "translator", "eraser", "typesetter")


@dataclass
class PipelineSettings:
    overlap: bool = True
    halo_dilation: int = 4
    warmup: bool = True
    vram_limit_mib: float = 2400.0


@dataclass
class StageConfig:
    adapter: str
    model: str | None = None
    options: dict = field(default_factory=dict)


@dataclass
class Config:
    target_language: str
    pipeline: PipelineSettings
    detector: StageConfig
    reader: StageConfig
    translator: StageConfig
    eraser: StageConfig
    typesetter: StageConfig

    def stages(self) -> dict[str, StageConfig]:
        return {name: getattr(self, name) for name in STAGE_NAMES}


def _merge(base: dict, user: dict) -> dict:
    out = dict(base)
    for stage, table in user.items():
        if stage in STAGE_NAMES and isinstance(table, dict) and "adapter" in table:
            out[stage] = dict(table)                   # a new adapter does not inherit the old one's options
        elif isinstance(table, dict) and isinstance(out.get(stage), dict):
            out[stage] = {**out[stage], **table}
        else:
            out[stage] = table
    return out


def _stage(name: str, table: object) -> StageConfig:
    if not isinstance(table, dict):
        raise ConfigError(f"[{name}] must be a table")
    options = dict(table)
    adapter = options.pop("adapter", None)
    if not isinstance(adapter, str) or not adapter:
        raise ConfigError(f"[{name}] needs adapter = \"...\"")
    model = options.pop("model", None)
    if model is not None and not isinstance(model, str):
        raise ConfigError(f"[{name}] model must be a string")
    return StageConfig(adapter, model or None, options)


def parse_config(data: dict) -> Config:
    unknown = set(data) - set(STAGE_NAMES) - {"pipeline", "target_language"}
    if unknown:
        raise ConfigError(f"unknown section(s) in config: {', '.join(sorted(unknown))}")
    raw = data.get("pipeline", {})
    if not isinstance(raw, dict):
        raise ConfigError("[pipeline] must be a table")
    known = {f.name: f for f in fields(PipelineSettings)}
    bad = set(raw) - set(known)
    if bad:
        raise ConfigError(f"unknown key(s) in [pipeline]: {', '.join(sorted(bad))}; allowed: {', '.join(known)}")
    settings = PipelineSettings()
    for key, value in raw.items():
        want = type(getattr(settings, key))
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) if want is float else isinstance(value, want)
        if not ok:
            raise ConfigError(f"[pipeline] {key} must be {want.__name__}")
        setattr(settings, key, want(value))
    stages = {}
    for name in STAGE_NAMES:
        if name not in data:
            raise ConfigError(f"missing [{name}] section")
        stages[name] = _stage(name, data[name])
    language = data.get("target_language", "es")
    if not isinstance(language, str) or not language:
        raise ConfigError("target_language must be a language code such as \"es\"")
    return Config(language, settings, **stages)


def load_config(path: Path | str | None = None, profile: str | None = None) -> Config:
    """Defaults, overlaid with the user's file when given (a missing explicit file is an error), then with the
    translator of `profile` (profiles.py) when given."""
    data = tomllib.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    if path is not None:
        p = Path(path)
        try:
            user = tomllib.loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ConfigError(f"config file not found: {p}") from None
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"invalid TOML in {p}: {e}") from None
        data = _merge(data, user)
    if profile is not None:
        from .profiles import translator_table
        data = _merge(data, {"translator": translator_table(profile)})
    return parse_config(data)
