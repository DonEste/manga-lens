"""Runs the whole pipeline on the benchmark pages: time per page, peak video memory and the translated images.

    python bench/pipeline_eval.py --name e4b [--config my.toml]

Without --config the engine's own configuration (``~/.manga-lens/config.toml`` when present) is NOT used, only the
built-in defaults, so runs are comparable. Peak memory is sampled with ``nvidia-smi`` and includes other programs.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import threading
import time

import numpy as np
from PIL import Image

from common import data_dir, load_reference, results_dir

from manga_lens.config import load_config
from manga_lens.factory import build_pipeline
from manga_lens.types import Context


def vram_mib() -> tuple[int, int]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return 0, 0
    out = subprocess.run([exe, "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, check=False).stdout.split(",")
    return (int(out[0]), int(out[1])) if len(out) == 2 else (0, 0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--config", default=None)
    ap.add_argument("--context-pages", type=int, default=3)
    a = ap.parse_args()

    peak, stop = [0], threading.Event()

    def sample():
        while not stop.is_set():
            peak[0] = max(peak[0], vram_mib()[0])
            time.sleep(0.3)

    base = vram_mib()
    threading.Thread(target=sample, daemon=True).start()
    pipe = build_pipeline(load_config(a.config))
    t0 = time.perf_counter()
    pipe.load()
    load_s = time.perf_counter() - t0
    out_dir = results_dir() / f"pages_{a.name}"
    out_dir.mkdir(parents=True, exist_ok=True)
    times, texts, history = [], {}, []
    try:
        for p in load_reference():
            img = np.asarray(Image.open(data_dir() / p["image"]).convert("RGB"))
            t1 = time.perf_counter()
            out, blocks = pipe.process(img, Context(pages=list(history)), lambda: False)
            times.append(time.perf_counter() - t1)
            history = (history + [[(b.source, b.target) for b in blocks if b.target]])[-a.context_pages:]
            Image.fromarray(out).save(out_dir / f"{p['id']}.png")
            texts[p["id"]] = [{"ja": b.source, "es": b.target} for b in blocks]
            print(p["id"], f"{times[-1]:.2f}s", flush=True)
    finally:
        stop.set()
        pipe.close()
    summary = {"name": a.name, "load_s": round(load_s, 1), "s_mean": round(sum(times) / len(times), 2),
               "s_max": round(max(times), 2), "vram_before_mib": base[0], "vram_peak_mib": peak[0],
               "vram_total_mib": base[1]}
    (out_dir / "summary.json").write_text(json.dumps({"summary": summary, "texts": texts}, ensure_ascii=False,
                                                     indent=1), encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
