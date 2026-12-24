"""Measures a translation model between languages: every pair of the six parallel sets, and whole manga pages.

    python bench/translate_languages_eval.py --gguf PATH.gguf --name e4b --prompt manga [--extra-arg ...]

- pairs: the parallel lines of ``references/latin_lines.json`` as one page, in capitals as comics are lettered.
- pages: the 20 OpenMantra pages, Japanese to English (against the dataset's English) and English to Spanish
  (against ``references/es.json``).

Scores are chrF, a coarse signal: read the translations it writes to ``results/`` too.
"""
from __future__ import annotations

import argparse
import json
import time

from common import (
    REFERENCES,
    chrf,
    load_reference,
    load_spanish_references,
    results_dir,
)
from manga_lens.runtime.llama_server import LlamaServer, find_llama_server
from manga_lens.translators.llama_json import LlamaJsonTranslator
from manga_lens.translators.prompts import PromptVariant
from manga_lens.types import Context


def mean(values) -> float:
    values = list(values)
    return round(sum(values) / max(len(values), 1), 1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--prompt", default="base")
    ap.add_argument("--extra-arg", action="append", default=[], help="passed to llama-server; repeat for each")
    ap.add_argument("--only", choices=("pairs", "pages"), help="run one half")
    a = ap.parse_args()

    lines = json.loads((REFERENCES / "latin_lines.json").read_text(encoding="utf-8"))
    languages = [k for k in lines if not k.startswith("_")]
    server = LlamaServer(a.gguf, find_llama_server(""), 6144, 99, "auto", 300.0, args_extra=a.extra_arg)
    server.start()
    tr = LlamaJsonTranslator(server, PromptVariant(a.prompt), 6144, 300.0, page_timeout=300.0)
    pairs, texts, seconds, pages = {}, {}, [], {}

    def translate(page: list[str], source: str, target: str) -> list[str]:
        t0 = time.perf_counter()
        out = tr.translate(page, Context(source=source, target=target))
        seconds.append(time.perf_counter() - t0)
        return out

    try:
        translate(["OK, let's go"], "en", "es")
        seconds.clear()
        if a.only != "pages":
            for s in languages:
                for t in languages:
                    if s != t:
                        out = translate([x.upper() for x in lines[s]], s, t)
                        pairs[f"{s}-{t}"] = mean(chrf(o, r) for o, r in zip(out, lines[t]))
                        texts[f"{s}-{t}"] = out
        if a.only != "pairs":
            spanish = load_spanish_references()
            scores: dict[str, list[float]] = {"ja-en": [], "en-es": []}
            for p in load_reference():
                english = [b["en"] for b in p["blocks"]]
                out = translate([b["ja"] for b in p["blocks"]], "ja", "en")
                scores["ja-en"] += [chrf(o, r) for o, r in zip(out, english)]
                texts[f"ja-en {p['id']}"] = [list(x) for x in zip(out, english)]
                out = translate([x.upper() for x in english], "en", "es")
                refs = [spanish.get(f"{p['id']}#{i}") for i in range(len(english))]
                scores["en-es"] += [chrf(o, r) for o, r in zip(out, refs) if r]
                texts[f"en-es {p['id']}"] = [list(x) for x in zip(english, out, refs)]
            pages = {k: mean(v) for k, v in scores.items()}
    finally:
        server.close()
    summary = {"name": a.name, "prompt": a.prompt, "pairs": mean(pairs.values()) if pairs else None,
               "into": {t: mean(v for k, v in pairs.items() if k.endswith(f"-{t}")) for t in languages} if pairs else {},
               "pages": pages, "s_per_page": round(sum(seconds) / len(seconds), 2), "stats": tr.stats}
    (results_dir() / f"languages_{a.name}_{a.prompt}.json").write_text(
        json.dumps({"summary": summary, "pairs": pairs, "texts": texts}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
