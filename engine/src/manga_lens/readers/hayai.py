"""Hayai OCR adapter: crops every block, reads the crops in batches and stores the text in ``block.source``."""
from __future__ import annotations

import importlib
import json
import sys
import time
import types
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .. import fingerprint as _fp
from .. import paths
from ..registry import BuildContext, resolve_path
from ..types import Block

_HAYAI_DIR = Path(__file__).resolve().parent.parent / "vendor" / "hayai"


def _import_hayai():
    """Load the vendored model code as a synthetic package, so nothing is fetched or trusted from the network."""
    paths.force_offline()
    name = "hayai_ext"
    if name not in sys.modules:
        pkg = types.ModuleType(name)
        pkg.__path__ = [str(_HAYAI_DIR)]
        sys.modules[name] = pkg
    mod = importlib.import_module(f"{name}.modeling_hayai")
    proc = importlib.import_module(f"{name}.processing_hayai")
    cfgm = importlib.import_module(f"{name}.configuration_hayai")
    return mod, proc, cfgm


def crop_blocks(image: np.ndarray, blocks: list[Block], margin: float = 0.06, minimum: int = 3) -> list[np.ndarray]:
    H, W = image.shape[:2]
    out = []
    for b in blocks:
        c = b.box
        m = max(int(round(margin * min(c.width, c.height))), minimum)
        x1, y1 = max(c.x - m, 0), max(c.y - m, 0)
        x2, y2 = min(c.x + c.width + m, W), min(c.y + c.height + m, H)
        out.append(image[y1:y2, x1:x2])
    return out


def _has_ink(r: np.ndarray, min_contrast: int = 40) -> bool:
    g = r[..., :3].mean(axis=2)
    return float(np.percentile(g, 99) - np.percentile(g, 1)) >= min_contrast


@dataclass
class ReaderOptions:
    device: str = "cuda"
    precision: str = "fp16"
    batch: int = 16
    max_tokens: int = 128
    rescale: bool = False          # re-read crops the model flags as too small at higher resolution
    margin: float = 0.06           # crop margin around each block, fraction of its short side


class HayaiReader:
    def __init__(self, model_dir, options: ReaderOptions | None = None, model_id: str = ""):
        self.options = options or ReaderOptions()
        self.model_dir = model_dir
        self.model_id = model_id
        self.device = self.options.device
        self.half_precision = self.options.precision == "fp16"
        self.batch = self.options.batch
        self.max_tokens = self.options.max_tokens
        self.rescale = self.options.rescale
        self._model = None
        self.timings: dict[str, float] = {}

    @property
    def fingerprint(self) -> str:
        return _fp.fingerprint((self.model_id, self.options), sys.modules[__name__])

    def load(self) -> None:
        if self._model is not None:
            return
        import torch
        from safetensors.torch import load_file
        from transformers import PreTrainedTokenizerFast, Siglip2VisionConfig

        mod, proc, cfgm = _import_hayai()
        folder = Path(resolve_path(self.model_dir))
        raw = json.loads((folder / "config.json").read_text(encoding="utf-8"))
        keys = ("vocab_size", "d_model", "d_vision", "d_ffn", "n_layers", "n_vision_layers",
                "downscale_factor", "num_ids_classes")
        cfg = cfgm.HayaiConfig(**{k: v for k, v in raw.items() if k in keys})
        cfg.vision_config = Siglip2VisionConfig()      # built locally: the default would try the network
        model = mod.HayaiModel(cfg)
        sd = load_file(str(folder / "model.safetensors"))
        r = model.load_state_dict(sd, strict=False)
        bad = [k for k in list(r.missing_keys) + list(r.unexpected_keys) if "num_batches" not in k]
        if bad:
            raise RuntimeError(f"Hayai weights do not match the architecture: {bad[:6]}")
        del sd
        model.drop_ids_head()
        model.eval()
        gpu = self.device.startswith("cuda")
        self._dtype = torch.float16 if (self.half_precision and gpu) else torch.float32
        self._model = model.to(self._dtype).to(self.device)
        self._tok = PreTrainedTokenizerFast(tokenizer_file=str(folder / "tokenizer.json"),
                                            bos_token="<bos>", eos_token="<eos>", pad_token="<pad>", unk_token="<unk>")
        self._ip = proc.HayaiImageProcessor(max_patches="auto")

    def close(self) -> None:
        self._model = None
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass

    def read_crops(self, crops: list[np.ndarray]) -> list[str]:
        import torch
        self.load()
        t0 = time.perf_counter()
        res = [""] * len(crops)
        valid_idx = [i for i, r in enumerate(crops) if r is not None and r.ndim == 3 and r.shape[0] > 1 and r.shape[1] > 1
                   and _has_ink(r)]
        if not valid_idx:
            return res
        imgs = [np.ascontiguousarray(crops[i][..., :3]) for i in valid_idx]
        with torch.inference_mode():
            for mp, idxs, b_imgs in self._ip.plan_batches(imgs, batch_size=self.batch):
                batch = self._ip.preprocess(b_imgs, max_patches=mp, device=self.device, dtype=self._dtype)
                preds = self._model.generate(batch["pixel_values"], batch["pixel_attention_mask"], batch["spatial_shapes"],
                                              tokenizer=self._tok, max_new_tokens=self.max_tokens,
                                              dtype=self._dtype, use_cuda_graph=False)
                for j, v in enumerate(batch["valid_indices"]):
                    text = preds[j]
                    if self.rescale:
                        esc = self._ip.check_escalation(b_imgs[v], text, mp, max_new_tokens=self.max_tokens)
                        if esc is not None:
                            b2 = self._ip.preprocess([b_imgs[v]], max_patches=esc[0], device=self.device, dtype=self._dtype)
                            text = self._model.generate(b2["pixel_values"], b2["pixel_attention_mask"], b2["spatial_shapes"],
                                                          tokenizer=self._tok, max_new_tokens=self.max_tokens,
                                                          dtype=self._dtype, use_cuda_graph=False)[0]
                    res[valid_idx[idxs[v]]] = text.strip()
        self.timings = {"ocr_ms": (time.perf_counter() - t0) * 1e3, "crops": len(valid_idx)}
        return res


    def read(self, image: np.ndarray, blocks: list[Block]) -> list[str]:
        texts = self.read_crops(crop_blocks(image, blocks, self.options.margin))
        for b, t in zip(blocks, texts):
            b.source = t
        return texts


def create(ctx: BuildContext) -> HayaiReader:
    options = ctx.parse_options(ReaderOptions)
    return HayaiReader(ctx.model_folder(), options, ctx.require_model().key)
