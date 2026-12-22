# Model comparison and the decisions behind manga-lens

This page records how the models were chosen, with the measurements and sample pages. Everything was measured on
one laptop: Windows 11, NVIDIA RTX 3060 Laptop GPU (6 GB), 24 GB of RAM. The scripts are in [`bench/`](../../bench)
and can be re-run.

## Test material

20 pages from the [OpenMantra dataset](https://github.com/mantra-inc/open-mantra-dataset) (CC BY-NC 4.0): five
Japanese manga of different genres, 197 text blocks, each with its box, the exact Japanese text and a professional
English translation. Spanish references were written for all 197 blocks from the Japanese and the English
([`bench/references/es.json`](../../bench/references/es.json)).

Measures:

- **Detection recall**: share of gold blocks overlapped by a detected block (IoU ≥ 0.3).
- **CER**: character error rate of the reader on found blocks.
- **chrF**: character n-gram F-score (0–100) of a translation against the Spanish reference. It only roughly tracks
  meaning, so every candidate's worst lines were also read by hand.
- **Seconds per page** and **peak video memory** for the whole pipeline, with all models loaded at once.

## Round 1: the existing tool (Koharu) and three translators

The project started by running [Koharu](https://github.com/mayocream/koharu), an existing desktop manga translator,
on the 20 pages with three translation models. Pages were then scored blind (model names hidden behind letters) for
comprehension, naturalness and look, from 1 to 5.

| Translator | s/page | Comprehension | Pages with comprehension ≥ 4 | Naturalness | Look |
|---|---|---|---|---|---|
| HY-MT3 1.8B | 2.4 | 4.00 | 67 % | 4.11 | 4.11 |
| Index-Translate 2B | 2.2 | 4.44 | 89 % | 4.44 | 4.78 |
| HY-MT3 7B | 33.1 | 4.67 | 100 % | 4.22 | 4.75 |

Detection (99.5 %) and reading (CER 2.1 %) were the same for all three. **Decision:** build our own engine around
Koharu's vision models (detector, reader, eraser) with Index-Translate 2B, the only translator that was both fast and
understandable. The 7B model was better but took more than 30 s per page on a 6 GB GPU.

## Round 2: reading

With manga-lens' own pipeline (RF-DETR detector and Hayai OCR v2.7 on the GPU):

| Measure | Result |
|---|---|
| Blocks found | 183 of 197 with the strict box rule; 195 of 197 counting the 12 whose text was found in a tighter box |
| Really missed | 2: the title and author name on a cover page |
| CER | 1.3 %, and most remaining "errors" are mistakes in the reference annotation |
| Time | 1.2 s per page |

Lowering the detector thresholds added 55 false boxes and recovered nothing useful. **Decision:** reading is not
the bottleneck; keep the reader and the default thresholds, and spend the effort on translation.

## Round 3: translation

Every model translated the gold Japanese (so reading errors do not count) with the engine's own JSON translator.
Seconds per page are for translation alone with the GPU free.

| Model | Size (Q4) | chrF | s/page | Notes |
|---|---|---|---|---|
| Index-Translate 2B, "base" prompt | 1.2 GB | 45.5 | 1.2 | The previous default |
| Index-Translate 2B, "natural" prompt | 1.2 GB | 45.3 | 1.2 | |
| Index-Translate 2B, with 2 earlier pages as context | 1.2 GB | 44.0 | 1.4 | Context did not help |
| Index-Translate 2B, numbered plain lines instead of JSON | 1.2 GB | 28.3 | 1.1 | 55 bubbles lost |
| HY-MT 1.5 1.8B | 1.1 GB | 40.5 | 1.4 | |
| Qwen3 4B Instruct 2507 | 2.4 GB | 39.7 | 2.2 | |
| TranslateGemma 4B | 2.4 GB | — | — | Needs its own prompt format; produced no usable JSON |
| Gemma 4 E2B | 2.7 GB | 48.9 | 1.5 | |
| **Gemma 4 E4B** | 4.4 GB | **53.5** | 2.2 | |
| Gemma 4 12B (QAT) | 6.7 GB | 54.5 | 27.3 | Does not fit in 6 GB; runs partly on the CPU |

What the numbers mean in practice, from reading the outputs:

| Japanese | Index-Translate 2B | Gemma 4 E4B | Meaning |
|---|---|---|---|
| いたっ (a cry of pain) | ¡Ahí está! ("there it is") | ¡Ay! | Ouch! |
| 店長! (to the shop manager) | ¡Director! | ¡Jefe! | Boss! |
| 店長甘いの好きでしょ? | Director, ¿te gusta cuando eres dulce? | ¿A usted le gustan los dulces, jefe? | You like sweets, right, boss? |
| 食あたりか... | ¿Será una reacción alérgica a la comida? | ¿Intoxicación alimentaria? | Food poisoning? |
| 相川さん (a name) | Agaawa | Aikawa | Aikawa |
| 目元 (her eyes) | Rostro ("face") | Tus ojos... | Your eyes |

Gemma 4 E4B still gets about one bubble in eight wrong on these pages (short lines that need the picture, split
sentences, slang), for example ...こりてねーな ("he never learns") became "...No ha llegado" ("he has not arrived").
The 12B model fixes some of those but is twelve times slower here.

Two prompt changes helped the general models: a "manga" prompt that asks for the meaning in context and natural
spoken lines, and language-specific notes (Spanish punctuation, common cries, forms of address). Both are now in the
engine (`prompt = "manga"`, `Language.prompt_notes`).

## Round 4: fitting the better model on a 6 GB GPU

The vision models take about 2.4 GB of video memory and the desktop another 1–1.7 GB, which leaves little room for
the translator. When a model does not fit, the NVIDIA driver on Windows moves part of it to system RAM **without an
error**, and generation drops from about 60 to 12 tokens per second.

Whole pipeline, 20 pages, everything loaded at once:

| Translator and settings | s/page, mean (max) | Peak video memory |
|---|---|---|
| Index-Translate 2B | 2.5 (4.3) | 5.1 GB |
| Gemma 4 E2B, 24 layers on the GPU | 4.9 (14.4) | 4.5 GB |
| Gemma 4 E4B, 20 layers on the GPU | 18.0 (34.0) | 4.4 GB |
| Gemma 4 E4B, 30 layers on the GPU | 11.8 (21.1) | 4.9 GB |
| **Gemma 4 E4B, all layers on the GPU, word table in RAM** | **6.5 (11.3)** | 5.7 GB |

The last row keeps only the token embedding table (`token_embd`, used once per token) in system RAM
(`extra_args = ["-ot", "token_embd=CPU"]`) and everything else on the GPU.

**Decision:** keep Index-Translate 2B as the default because it is fast and safe on any 6 GB GPU, and offer Gemma 4
E4B as the quality choice, with the settings above. Gemma 4 E2B is the middle option for GPUs with less free memory.

## Sample pages

Left to right: the original, Index-Translate 2B, Gemma 4 E4B (default font).

![tencho_isoro page 12](samples/tencho_isoro_12.jpg)

- [tojime_no_siora, page 8](samples/tojime_no_siora_08.jpg)
- [balloon_dream, page 10](samples/balloon_dream_10.jpg)

The pages come from OpenMantra and are shared under CC BY-NC 4.0: see [samples/LICENSE.md](samples/LICENSE.md).

## Fonts

![Font comparison](samples/fonts.jpg)

The default is Bahnschrift, which ships with Windows. Among free fonts (SIL Open Font License), Comic Neue Bold looks
the most like comic lettering. The font used in Koharu's own examples, CC Wild Words, looks better still, but it is a
commercial font and cannot be distributed with manga-lens; users who own it can set it with
`[typesetter] fonts = ["path/to/font.otf"]`. Tomson Talks was rejected because it has no accented letters or ñ.

## Not pursued

- **Other readers** (manga-ocr CPT-flex, nar-small, Hayai v2.5): reading is already at 1.3 % CER; two of them are
  for non-commercial use only.
- **Showing the page image to the translator**: Gemma 4 can read images, but this needs several times more memory
  and time than a 6 GB GPU allows.
- **More context**: giving earlier pages did not change the score with any model.
