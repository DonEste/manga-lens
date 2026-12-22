"""Locations of user data and the offline switches for the model libraries."""
from __future__ import annotations

import os
from pathlib import Path

DATA_DIR_NAME = ".manga-lens"


def data_dir() -> Path:
    """Per-user folder holding the token, cache, glossary, config and downloaded models."""
    override = os.environ.get("MANGA_LENS_HOME")
    return Path(override) if override else Path.home() / DATA_DIR_NAME


def token_path() -> Path:
    return data_dir() / "token"


def cache_dir() -> Path:
    return data_dir() / "cache"


def glossary_path() -> Path:
    return data_dir() / "glossary.json"


def config_path() -> Path:
    return data_dir() / "config.toml"


def logs_dir() -> Path:
    return data_dir() / "logs"


def engine_error_path() -> Path:
    """Why the last engine started by the host failed to load (read by the native host for the popup)."""
    return data_dir() / "engine-error.json"


def engine_state_path() -> Path:
    """{pid, port, profile} of the running `manga-lens serve`; written at start, removed at exit."""
    return data_dir() / "engine.json"


def force_offline() -> None:
    """Models are read from disk only. Must run before transformers / huggingface_hub are imported."""
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ.setdefault("HAYAI_DISABLE_COMPILE", "1")   # Hayai's code tries torch.compile otherwise
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
