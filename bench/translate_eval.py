"""Measures a translation model on the benchmark's gold Japanese, so reading errors do not affect the score.

    python bench/translate_eval.py --gguf PATH.gguf --name e4b [--prompt base|natural|manga|FILE.txt]
                                   [--context-pages 2] [--gpu-layers 99] [--extra-arg -ot --extra-arg token_embd=CPU]

Uses the engine's own translator (one schema-constrained JSON request per page) and scores every bubble with chrF
against ``references/es.json``. chrF is a coarse signal: always read the worst lines too.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from common import chrf, load_reference, load_spanish_references, results_dir
from manga_lens.languages import get, prompt_notes
from manga_lens.runtime.llama_server import (
    HttpLlamaClient,
    LlamaServer,
    find_llama_server,
)
from manga_lens.translators.llama_json import LlamaJsonTranslator
from manga_lens.translators.prompts import PromptVariant, instruction_for
from manga_lens.types import Context


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gguf", help="model file; or --url for a running OpenAI-compatible server")
    ap.add_argument("--url", default="")
    ap.add_argument("--name", required=True)
    ap.add_argument("--prompt", default="base")
    ap.add_argument("--context-pages", type=int, default=0)
    ap.add_argument("--gpu-layers", type=int, default=99)
    ap.add_argument("--ctx", type=int, default=6144)
    ap.add_argument("--extra-arg", action="append", default=[], help="passed to llama-server; repeat for each")
    a = ap.parse_args()
    if not a.gguf and not a.url:
        ap.error("give --gguf or --url")

    spanish = get("es")
    if a.prompt.endswith(".txt"):
        instruction = Path(a.prompt).read_text(encoding="utf-8")
    else:
        instruction = instruction_for(a.prompt, spanish.name, prompt_notes(spanish))
    if a.url:
        server, owns = HttpLlamaClient(a.url, "x"), False
    else:
        server = LlamaServer(a.gguf, find_llama_server(""), a.ctx, a.gpu_layers, "auto", 300.0,
                             args_extra=a.extra_arg)
        owns = True
        server.start()
    try:
        tr = LlamaJsonTranslator(server, PromptVariant(a.prompt, instruction, 0.0, a.context_pages), a.ctx, 300.0,
                                 page_timeout=600.0)
        results, times, history = {}, [], []
        for p in load_reference():
            texts = [b["ja"] for b in p["blocks"]]
            t0 = time.perf_counter()
            out = tr.translate(texts, Context(pages=list(history)))
            times.append(time.perf_counter() - t0)
            history.append(list(zip(texts, out)))
            results.update({f"{p['id']}#{i}": t for i, t in enumerate(out)})
            print(p["id"], f"{times[-1]:.1f}s", flush=True)
    finally:
        if owns:
            server.close()
    refs = load_spanish_references()
    scores = {k: chrf(results.get(k, ""), v) for k, v in refs.items()}
    summary = {"name": a.name, "chrf": round(sum(scores.values()) / len(scores), 1),
               "empty": sum(1 for k in refs if not results.get(k)),
               "s_per_page": round(sum(times) / len(times), 2), "args": vars(a)}
    worst = sorted(scores, key=scores.get)[:25]
    out = results_dir() / f"translate_{a.name}.json"
    out.write_text(json.dumps({"summary": summary, "worst": {k: [results.get(k, ""), refs[k]] for k in worst},
                               "translations": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
