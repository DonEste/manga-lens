"""Measures detection and reading against the benchmark's gold Japanese.

    python bench/ocr_eval.py --name current [--device cuda|cpu] [--reader-opt margin=0.1] [--detector-opt k=v]

A gold block counts as found when a detected block overlaps it with IoU >= 0.3. The character error rate (CER) is
computed on found blocks after ``normalize_ja``. Missed blocks are listed with their closest detection, because a
detected box can be tighter than the gold bubble box while the text is still read correctly.
"""
from __future__ import annotations

import argparse
import json
import time

import numpy as np
from common import (
    data_dir,
    edit_distance,
    iou,
    load_reference,
    normalize_ja,
    parse_options,
    results_dir,
)
from manga_lens.config import load_config
from manga_lens.factory import build_pipeline
from PIL import Image


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--device", default="cuda", choices=("cuda", "cpu"))
    ap.add_argument("--reader-opt", nargs="*")
    ap.add_argument("--detector-opt", nargs="*")
    a = ap.parse_args()

    cfg = load_config(None)
    for stage in (cfg.detector, cfg.reader):
        stage.options["device"] = a.device
        if a.device == "cpu":
            stage.options["precision"] = "fp32"
    cfg.detector.options.update(parse_options(a.detector_opt))
    cfg.reader.options.update(parse_options(a.reader_opt))
    cfg.pipeline.vram_limit_mib = 0
    pipe = build_pipeline(cfg)
    pipe.detector.load()
    pipe.reader.load()

    pages, errors, chars, found, gold, times = [], 0, 0, 0, 0, []
    for p in load_reference():
        img = np.asarray(Image.open(data_dir() / p["image"]).convert("RGB"))
        t0 = time.perf_counter()
        blocks = pipe.detector.detect(img).blocks
        texts = pipe.reader.read(img, blocks)
        times.append(time.perf_counter() - t0)
        dets = [{"box": [b.box.x, b.box.y, b.box.width, b.box.height], "text": t} for b, t in zip(blocks, texts)]
        pairs, used = [], set()
        for gi, g in enumerate(p["blocks"]):
            gold += 1
            best, bi = 0.0, None
            for di, d in enumerate(dets):
                v = iou(g["box"], d["box"])
                if v > best:
                    best, bi = v, di
            if bi is not None and best >= 0.3:
                found += 1
                used.add(bi)
                gt = normalize_ja(g["ja"])
                e = edit_distance(gt, normalize_ja(dets[bi]["text"]))
                errors += e
                chars += max(len(gt), 1)
                pairs.append({"gold": gi, "ja": g["ja"], "read": dets[bi]["text"], "errors": e, "iou": round(best, 2)})
            else:
                pairs.append({"gold": gi, "ja": g["ja"], "read": None, "best_iou": round(best, 2),
                              "closest": dets[bi]["text"] if bi is not None else ""})
        pages.append({"id": p["id"], "pairs": pairs, "extra": [d for i, d in enumerate(dets) if i not in used]})
        print(p["id"], f"{times[-1]:.1f}s", len(dets), "blocks", flush=True)
    summary = {"name": a.name, "recall": round(found / gold, 4), "cer": round(errors / max(chars, 1), 4),
               "gold": gold, "found": found, "extra": sum(len(p["extra"]) for p in pages),
               "s_per_page": round(sum(times) / len(times), 2),
               "reader_options": cfg.reader.options, "detector_options": cfg.detector.options}
    out = results_dir() / f"ocr_{a.name}.json"
    out.write_text(json.dumps({"summary": summary, "pages": pages}, ensure_ascii=False, indent=1, default=str),
                   encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
