"""Exceptions with messages meant to be shown to the user."""
from __future__ import annotations


class MangaLensError(Exception):
    """Base class for errors that carry a user-facing message."""


class ConfigError(MangaLensError):
    """The configuration file is invalid or names something that does not exist."""


class ModelNotFoundError(MangaLensError):
    """A model listed in the manifest is not on disk. Run ``manga-lens setup``."""


class FontNotFoundError(MangaLensError):
    """No usable font could be found for the typesetter."""


class StageError(MangaLensError):
    """A pipeline stage broke the contract of its protocol (for example, returned the wrong number of items)."""


class TranslatorUnavailable(MangaLensError):
    """The translation backend could not answer (crashed, unreachable, out of time). The page must not be cached."""


class WarmUpError(MangaLensError):
    """The engine loaded but could not process its test page, so it would fail on every real one."""
