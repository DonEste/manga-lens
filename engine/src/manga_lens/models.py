"""Model manifest (``models.toml``) and the on-disk lookup of model files."""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import paths
from .errors import ConfigError, ModelNotFoundError

MANIFEST_PATH = Path(__file__).with_name("models.toml")


@dataclass(frozen=True)
class ModelFile:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class ModelInfo:
    key: str
    role: str
    repo: str
    revision: str
    license: str
    description: str
    files: tuple[ModelFile, ...]
    weights: str = ""                 # the file adapters load as "the weights"; defaults to the only file

    @property
    def folder_name(self) -> str:
        return self.repo.replace("/", "--")

    def url(self, file: ModelFile) -> str:
        return f"https://huggingface.co/{self.repo}/resolve/{self.revision}/{file.name}"

    def file(self, name: str) -> ModelFile:
        for f in self.files:
            if f.name == name:
                return f
        raise KeyError(f"model {self.key!r} has no file {name!r}")


@dataclass(frozen=True)
class RuntimeInfo:
    key: str
    description: str
    version: str
    url: str
    size: int
    sha256: str
    executable: str
    license: str
    platform: str = ""                # sys.platform this build is for; empty = any


@dataclass
class Manifest:
    models: dict[str, ModelInfo] = field(default_factory=dict)
    runtimes: dict[str, RuntimeInfo] = field(default_factory=dict)

    def model(self, key: str) -> ModelInfo:
        try:
            return self.models[key]
        except KeyError:
            known = ", ".join(sorted(self.models)) or "none"
            raise ConfigError(f"unknown model {key!r}; models in the manifest: {known}") from None


def load_manifest(path: Path | None = None) -> Manifest:
    env = os.environ.get("MANGA_LENS_MANIFEST")
    data = tomllib.loads((path or (Path(env) if env else MANIFEST_PATH)).read_text(encoding="utf-8"))
    manifest = Manifest()
    for key, m in data.get("models", {}).items():
        files = tuple(ModelFile(f["name"], int(f["size"]), str(f["sha256"]).lower()) for f in m["files"])
        weights = m.get("weights", files[0].name if len(files) == 1 else "")
        if weights and weights not in {f.name for f in files}:
            raise ConfigError(f"model {key!r}: weights = {weights!r} is not one of its files")
        manifest.models[key] = ModelInfo(key, m.get("role", ""), m["repo"], m["revision"], m.get("license", ""),
                                         m.get("description", ""), files, weights)
    for key, r in data.get("runtime", {}).items():
        manifest.runtimes[key] = RuntimeInfo(key, r.get("description", ""), r["version"], r["url"], int(r["size"]),
                                             str(r.get("sha256", "")).lower(), r["executable"], r.get("license", ""),
                                             r.get("platform", ""))
    return manifest


def koharu_store() -> Path | None:
    """Koharu's model store, if present: sharing it avoids downloading the same weights twice."""
    base = os.environ.get("LOCALAPPDATA")
    if sys.platform != "win32" or not base:
        return None
    return Path(base) / "Koharu" / "store" / "huggingface" / "models"


def default_roots() -> list[Path]:
    """Lookup order: MANGA_LENS_MODELS, ~/.manga-lens/models, an existing Koharu store."""
    roots: list[Path] = []
    env = os.environ.get("MANGA_LENS_MODELS")
    if env:
        roots.append(Path(env))
    roots.append(paths.data_dir() / "models")
    koharu = koharu_store()
    if koharu is not None:
        roots.append(koharu)
    return roots


class ModelStore:
    """Finds model files under several roots laid out like the Hugging Face cache."""

    def __init__(self, roots: list[Path] | None = None) -> None:
        self.roots = list(roots) if roots is not None else default_roots()

    @property
    def download_root(self) -> Path:
        """Where ``setup`` writes: the first root (an explicit MANGA_LENS_MODELS wins over the default)."""
        return self.roots[0] if self.roots else paths.data_dir() / "models"

    @staticmethod
    def snapshot(root: Path, model: ModelInfo) -> Path:
        return root / model.folder_name / "snapshots" / model.revision

    def find(self, model: ModelInfo) -> Path | None:
        """Folder holding every file of ``model`` with the right size, or None."""
        for root in self.roots:
            folder = self.snapshot(root, model)
            if all(_has_file(folder, f) for f in model.files):
                return folder
        return None

    def require(self, model: ModelInfo) -> Path:
        folder = self.find(model)
        if folder is None:
            raise ModelNotFoundError(
                f"model {model.key!r} ({model.repo} @ {model.revision[:8]}) is not on disk; run `manga-lens setup`. "
                f"Searched: {', '.join(str(r) for r in self.roots)}")
        return folder

    def file(self, model: ModelInfo, name: str) -> Path:
        info = model.file(name)
        return self.require(model) / info.name

    def missing(self, model: ModelInfo) -> list[ModelFile]:
        """Files that no single root provides in full (used by setup to decide what to download)."""
        if self.find(model) is not None:
            return []
        return list(model.files)


def _has_file(folder: Path, file: ModelFile) -> bool:
    try:
        path = folder / file.name
        return path.is_file() and path.stat().st_size == file.size
    except OSError:
        return False
