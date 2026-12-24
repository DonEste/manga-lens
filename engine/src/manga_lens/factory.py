"""Builds a pipeline from a configuration; the only place that knows how stages are wired."""
from __future__ import annotations

from . import languages, registry
from .config import Config
from .models import Manifest, ModelStore, load_manifest
from .pipeline import Pipeline


def build_pipeline(config: Config, manifest: Manifest | None = None, store: ModelStore | None = None) -> Pipeline:
    """Instantiate every configured stage (nothing is loaded yet; call ``Pipeline.load``).

    Configuration mistakes (unknown adapter, wrong option, a stage that breaks its protocol) fail here, before any
    model is loaded, so ``serve`` can refuse to start with a clear message.
    """
    manifest = manifest or load_manifest()
    store = store or ModelStore()
    language = languages.get(config.target_language)
    stages = {name: registry.build(name, cfg.adapter, cfg.model, cfg.options, manifest, store, language)
              for name, cfg in config.stages().items()}
    return Pipeline(stages["detector"], stages["reader"], stages["translator"], stages["eraser"],
                    stages["typesetter"], config.pipeline, language)
