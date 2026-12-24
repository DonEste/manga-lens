"""Maps ``(stage, adapter name)`` to a factory. Adapters are imported lazily, only when selected.

A factory is any callable ``factory(ctx: BuildContext) -> stage`` (a function, or a class whose ``__init__`` takes the
context). Third-party adapters can be named in ``config.toml`` as ``"package.module:Factory"`` with no registration,
or registered from code with :func:`register`.
"""
from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .languages import Language
from .languages.es import LANGUAGE as SPANISH
from .models import Manifest, ModelInfo, ModelStore
from .types import STAGE_PROTOCOLS

Factory = Callable[["BuildContext"], Any]

BUILTIN: dict[tuple[str, str], str] = {
    ("detector", "rfdetr"): "manga_lens.detectors.rfdetr:create",
    ("reader", "multilingual"): "manga_lens.readers.multilingual:create",
    ("reader", "hayai"): "manga_lens.readers.hayai:create",
    ("reader", "ppocr"): "manga_lens.readers.ppocr:create",
    ("translator", "llama-json"): "manga_lens.translators.llama_json:create",
    ("eraser", "lama"): "manga_lens.erasers.lama:create",
    ("typesetter", "classic"): "manga_lens.typesetters.classic:create",
}

_registered: dict[tuple[str, str], Factory] = {}


@dataclass
class BuildContext:
    """Everything an adapter factory receives."""

    stage: str
    options: dict
    model: ModelInfo | None = None
    store: ModelStore = field(default_factory=ModelStore)
    manifest: Manifest = field(default_factory=Manifest)
    language: Language = SPANISH

    def require_model(self) -> ModelInfo:
        if self.model is None:
            raise ConfigError(f"[{self.stage}] needs model = \"...\" (a key of models.toml)")
        return self.model

    def weights(self) -> Callable[[], Path]:
        """The model's weights file as declared by the manifest, found on disk when the returned function is called.

        Resolving late keeps building a pipeline (and `doctor`, `setup`) independent of the files being present.
        """
        model = self.require_model()
        if not model.weights:
            raise ConfigError(f"model {model.key!r} declares no `weights` file in models.toml")
        return lambda: self.store.file(model, model.weights)

    def model_folder(self) -> Callable[[], Path]:
        """Folder holding all files of the model, found when the returned function is called."""
        model = self.require_model()
        return lambda: self.store.require(model)

    def parse_options(self, cls: type):
        """Fill the dataclass ``cls`` from the options; unknown keys are reported (they are usually typos)."""
        return options_into(cls, self.options, f"[{self.stage}]")


def resolve_path(value):
    """Adapters accept a path or a zero-argument callable returning one (see ``BuildContext.weights``)."""
    return value() if callable(value) else value


def register(stage: str, name: str, factory: Factory) -> None:
    _registered[(stage, name)] = factory


def unregister(stage: str, name: str) -> None:
    _registered.pop((stage, name), None)


def _import_target(target: str) -> Factory:
    module_name, _, attr = target.partition(":")
    if not module_name or not attr:
        raise ConfigError(f"adapter {target!r} must look like 'package.module:Factory'")
    try:
        module = importlib.import_module(module_name)
    except ImportError as e:
        raise ConfigError(f"cannot import adapter module {module_name!r}: {e}") from e
    obj: Any = module
    for part in attr.split("."):
        try:
            obj = getattr(obj, part)
        except AttributeError:
            raise ConfigError(f"module {module_name!r} has no {attr!r}") from None
    if not callable(obj):
        raise ConfigError(f"adapter {target!r} is not callable")
    return obj


def resolve(stage: str, name: str) -> Factory:
    if (stage, name) in _registered:
        return _registered[(stage, name)]
    if (stage, name) in BUILTIN:
        return _import_target(BUILTIN[(stage, name)])
    if ":" in name:
        return _import_target(name)
    known = sorted(n for s, n in list(BUILTIN) + list(_registered) if s == stage)
    raise ConfigError(f"unknown {stage} adapter {name!r}; available: {', '.join(known)} "
                      f"(or 'package.module:Factory')")


def build(stage: str, name: str, model_key: str | None, options: dict,
          manifest: Manifest, store: ModelStore, language: Language | None = None):
    """Create the adapter and check that it really implements the stage's protocol."""
    factory = resolve(stage, name)
    model = manifest.model(model_key) if model_key else None
    instance = factory(BuildContext(stage, dict(options), model, store, manifest, language or SPANISH))
    protocol = STAGE_PROTOCOLS[stage]
    if not isinstance(instance, protocol):
        missing = sorted(n for n in _protocol_members(protocol) if not hasattr(instance, n))
        raise ConfigError(f"adapter {name!r} for [{stage}] does not implement {protocol.__name__}: "
                          f"missing {', '.join(missing) or 'members'}")
    return instance


def _protocol_members(protocol: type) -> set[str]:
    return {n for base in protocol.__mro__ if base.__name__ not in ("Protocol", "Generic", "object")
            for n in vars(base) if not n.startswith("_")}


def options_into(cls: type, options: dict, where: str):
    """Build dataclass ``cls`` from ``options``, checking names and basic types."""
    if not is_dataclass(cls):
        raise TypeError("options_into needs a dataclass")
    known = {f.name: f for f in fields(cls)}
    bad = sorted(set(options) - set(known))
    if bad:
        raise ConfigError(f"unknown option(s) in {where}: {', '.join(bad)}; allowed: {', '.join(known)}")
    instance = cls()
    for key, value in options.items():
        current = getattr(instance, key)
        if isinstance(current, bool):
            ok = isinstance(value, bool)
        elif isinstance(current, float):
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
            value = float(value) if ok else value
        elif isinstance(current, int):
            ok = isinstance(value, int) and not isinstance(value, bool)
        elif isinstance(current, str):
            ok = isinstance(value, str)
        elif isinstance(current, dict):
            ok = isinstance(value, dict)
        elif isinstance(current, (list, tuple)):
            ok = isinstance(value, (list, tuple))
            value = type(current)(value) if ok else value
        else:
            ok = True
        if not ok:
            raise ConfigError(f"{where} {key} has the wrong type (got {type(value).__name__})")
        setattr(instance, key, value)
    return instance
