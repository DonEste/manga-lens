# Quality benchmark

Scripts that measure reading, translation and the whole pipeline on 20 pages of the
[OpenMantra dataset](https://github.com/mantra-inc/open-mantra-dataset) (5 books, 197 text blocks). They produced
the numbers in [docs/research/MODEL_COMPARISON.md](../docs/research/MODEL_COMPARISON.md).

Run them with the engine's virtual environment (`engine/.venv`), from the repository root:

```powershell
engine\.venv\Scripts\python.exe bench\fetch_pages.py                       # once: pages and annotation, ~3.5 MB
engine\.venv\Scripts\python.exe bench\ocr_eval.py --name current           # detection recall and reading CER
engine\.venv\Scripts\python.exe bench\translate_eval.py --gguf MODEL.gguf --name mymodel --prompt manga
engine\.venv\Scripts\python.exe bench\ocr_languages_eval.py --name current  # reading in six languages
engine\.venv\Scripts\python.exe bench\translate_languages_eval.py --gguf MODEL.gguf --name mymodel --prompt manga
engine\.venv\Scripts\python.exe bench\pipeline_eval.py --name default      # seconds per page, peak VRAM, images
engine\.venv\Scripts\python.exe bench\font_sheet.py fonts.png "Bahnschrift=C:/Windows/Fonts/bahnschrift.ttf"
```

Results go to `bench/data/results/` (not committed). Set `MANGA_LENS_BENCH_DATA` to keep the data elsewhere.

| File | Measures |
|---|---|
| `ocr_eval.py` | Detection recall (IoU ≥ 0.3 with the gold box) and character error rate of the reader |
| `translate_eval.py` | chrF of a translation model on the gold Japanese, against `references/es.json` |
| `ocr_languages_eval.py` | Character error rate on comic lines lettered in English, Spanish, Portuguese, German, French and Italian |
| `translate_languages_eval.py` | chrF between those six languages (30 pairs), Japanese to English and English to Spanish |
| `pipeline_eval.py` | The full pipeline: time per page, peak video memory, translated pages |
| `font_sheet.py` | The same lines lettered with several fonts |
| `test_common.py` | Unit tests of the metrics (`python -m unittest discover -s bench`) |

chrF compares characters, so it only roughly tracks meaning. Use it to rank models, then read the worst lines
(listed in each result file) before deciding.

The Spanish references in `references/` are an adaptation of OpenMantra and are licensed CC BY-NC 4.0, not
Apache-2.0: see [references/LICENSE.md](references/LICENSE.md).
