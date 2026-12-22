"""Named translator presets that the extension can choose from (``manga-lens serve --profile NAME``).

A profile replaces the whole ``[translator]`` table of the configuration, so options of another model (such as
``extra_args``) never leak into it. Every other section of the user's config.toml still applies.
The numbers are measured on an RTX 3060 Laptop (6 GB); see docs/research/MODEL_COMPARISON.md.
"""
from __future__ import annotations

from types import MappingProxyType

from .errors import ConfigError

PROFILES = MappingProxyType({
    "fast": MappingProxyType({
        "adapter": "llama-json",
        "model": "index-translate-2b",
        "prompt": "base",
        "gpu_layers": 99,
    }),
    "quality": MappingProxyType({
        "adapter": "llama-json",
        "model": "gemma-4-e4b",
        "prompt": "manga",
        "gpu_layers": 99,
        "extra_args": ("-ot", "token_embd=CPU"),   # the word table stays in RAM so the rest fits in 6 GB
        "page_timeout": 120.0,
    }),
})


def names() -> tuple[str, ...]:
    return tuple(PROFILES)


def translator_table(name: str) -> dict:
    """The ``[translator]`` table of a profile, as config.toml would hold it."""
    try:
        table = PROFILES[name]
    except KeyError:
        raise ConfigError(f"unknown profile {name!r}; choose one of: {', '.join(PROFILES)}") from None
    return {k: list(v) if isinstance(v, tuple) else v for k, v in table.items()}


def model_of(name: str) -> str:
    return translator_table(name)["model"]
