"""Compare pipeline configurations on a folder of pages with a reference file.

Use it to decide whether a new model beats the current one: run it once per config, then compare the reports.

    python tools/evaluate.py --pages PAGES_DIR --reference reference.json --config config.toml --out report.json
    python tools/evaluate.py --compare current.json candidate.json

Reference format (UTF-8 JSON)::

    {"pages": [{"id": "page_01", "file": "page_01.jpg",
                "blocks": [{"box": [x, y, width, height], "source": "日本語", "target": "optional reference translation"}]}]}

Metrics per run: detection recall and precision (IoU >= 0.3 against the reference boxes), reading error rate
(character error rate of the recognised source text on matched boxes), time per page, and the share of blocks that
received a translation. Translation quality needs a human or an LLM judge, so the report keeps every
source/target pair for side-by-side reading (see docs/ADDING_A_MODEL.md).

The pages are only read. Output images are written only with --images DIR.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

IOU_MATCH = 0.3


def iou(a, b) -> float:
    ax1, ay1, ax2, ay2 = a[0], a[1], a[0] + a[2], a[1] + a[3]
    bx1, by1, bx2, by2 = b[0], b[1], b[0] + b[2], b[1] + b[3]
    w, h = min(ax2, bx2) - max(ax1, bx1), min(ay2, by2) - max(ay1, by1)
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / (a[2] * a[3] + b[2] * b[3] - inter)


def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def match_blocks(reference: list[dict], found: list[dict]) -> list[tuple[int, int]]:
    """Greedy one-to-one matching by descending IoU."""
    pairs = sorted(((iou(r["box"], f["box"]), i, j) for i, r in enumerate(reference) for j, f in enumerate(found)),
                   reverse=True)
    used_r, used_f, out = set(), set(), []
    for score, i, j in pairs:
        if score < IOU_MATCH:
            break
        if i not in used_r and j not in used_f:
            used_r.add(i)
            used_f.add(j)
            out.append((i, j))
    return out


def score_page(reference: list[dict], found: list[dict]) -> dict:
    pairs = match_blocks(reference, found)
    errors = chars = 0
    for i, j in pairs:
        ref_text = reference[i].get("source", "")
        if ref_text:
            errors += edit_distance(ref_text, found[j]["source"])
            chars += len(ref_text)
    return {"reference": len(reference), "found": len(found), "matched": len(pairs),
            "char_errors": errors, "chars": chars,
            "translated": sum(1 for f in found if f["target"])}


def summarise(pages: dict[str, dict]) -> dict:
    tot = lambda k: sum(p[k] for p in pages.values())  # noqa: E731
    times = [p["seconds"] for p in pages.values()]
    return {
        "pages": len(pages),
        "recall": tot("matched") / max(1, tot("reference")),
        "precision": tot("matched") / max(1, tot("found")),
        "cer": tot("char_errors") / max(1, tot("chars")),
        "translated_share": tot("translated") / max(1, tot("found")),
        "seconds_mean": statistics.fmean(times) if times else 0.0,
        "seconds_max": max(times, default=0.0),
    }


def run(args: argparse.Namespace) -> int:
    from manga_lens.config import load_config
    from manga_lens.factory import build_pipeline
    from manga_lens.paths import force_offline
    from manga_lens.types import Context

    ref = json.loads(Path(args.reference).read_text(encoding="utf-8"))
    config = load_config(args.config)
    force_offline()
    pipeline = build_pipeline(config).load()
    pages_dir = Path(args.pages)
    results: dict[str, dict] = {}
    try:
        for entry in ref["pages"]:
            if args.only and entry["id"] not in args.only:
                continue
            image = np.array(Image.open(pages_dir / entry["file"]).convert("RGB"))
            t0 = time.perf_counter()
            out, blocks = pipeline.process(image, Context(), lambda: False)
            seconds = time.perf_counter() - t0
            found = [{"box": [b.box.x, b.box.y, b.box.width, b.box.height], "source": b.source, "target": b.target}
                     for b in blocks]
            results[entry["id"]] = {"seconds": seconds, "blocks": found, **score_page(entry["blocks"], found)}
            if args.images:
                Path(args.images).mkdir(parents=True, exist_ok=True)
                Image.fromarray(out).save(Path(args.images) / f"{entry['id']}.png")
            print(f"{entry['id']}: {seconds:.2f}s, {len(found)} blocks", flush=True)
    finally:
        pipeline.close()
    report = {"config": {k: {"adapter": v.adapter, "model": v.model, **v.options} for k, v in config.stages().items()},
              "version": pipeline.version, "summary": summarise(results), "pages": results}
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report["summary"], indent=1))
    return 0


def compare(a_path: str, b_path: str) -> int:
    a, b = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (a_path, b_path))
    print(f"{'metric':<18}{'A':>12}{'B':>12}")
    for key in a["summary"]:
        print(f"{key:<18}{a['summary'][key]:>12.4g}{b['summary'][key]:>12.4g}")
    print("\nPages whose translations differ:")
    for pid in sorted(set(a["pages"]) & set(b["pages"])):
        ta = [x["target"] for x in a["pages"][pid]["blocks"]]
        tb = [x["target"] for x in b["pages"][pid]["blocks"]]
        if ta != tb:
            print(f"  {pid}: {sum(x != y for x, y in zip(ta, tb)) + abs(len(ta) - len(tb))} block(s) differ")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pages", help="folder with the page images")
    ap.add_argument("--reference", help="reference JSON")
    ap.add_argument("--config", default=None, help="config.toml to evaluate (default: built-in defaults)")
    ap.add_argument("--out", default="report.json")
    ap.add_argument("--images", default=None, help="also save the translated pages here")
    ap.add_argument("--only", nargs="*", help="page ids to run")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"), help="compare two reports instead of running")
    a = ap.parse_args(argv)
    if a.compare:
        return compare(*a.compare)
    if not (a.pages and a.reference):
        ap.error("--pages and --reference are required")
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
