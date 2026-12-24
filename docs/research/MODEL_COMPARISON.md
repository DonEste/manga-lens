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

## Round 5: more languages

Version 1.0 assumed Japanese pages and Spanish output. Pages in English or Portuguese came out poor, so this round asked
which part was to blame. Test material: 12 comic lines in English, Spanish, Portuguese, German, French and Italian
([`latin_lines.json`](../../bench/references/latin_lines.json)), plus the OpenMantra English for Japanese → English and
English → Spanish.

**The translation models were never the limit.** Index-Translate 2B and Gemma 4 are multilingual. The parts made for
Japanese and Spanish were the reader, the instructions given to the translator, and the typography of the result.

### Reading

Character error rate (%, lower is better) on lines lettered with four fonts, slightly rotated:

| Reader | en | es | pt | de | fr | it | ms per bubble |
|---|---|---|---|---|---|---|---|
| Hayai OCR v2.7 (the only reader in 1.0) | 0.0 | 6.0 | 3.1 | 1.9 | 3.7 | 2.1 | 70 |
| **PP-OCRv6 medium** + small line detector | 0.0 | 1.3 | 0.2 | 0.4 | 0.7 | 0.5 | 40 |
| PP-OCRv6 small + small line detector | – | 1.3 | 0.5 | 0.5 | 0.9 | 0.6 | – |

Hayai loses accents, ñ, ç and opening marks. PP-OCRv6 reads one line at a time, horizontally, so it cannot replace
Hayai for vertical Japanese. **Decision:** read everything with Hayai and read a page again with PP-OCRv6 medium when
its text is mostly in the Latin alphabet. It is loaded the first time such a page appears.

These bubbles are synthetic. As a second check, 10 OpenMantra pages were lettered with the reference translations and read
back by the whole detector and reader chain:

| Reader | English page | Spanish page |
|---|---|---|
| Hayai OCR v2.7 | 1.3 | 8.3 |
| PP-OCRv6 medium | 1.1 | **1.5** |

Its most frequent mistake there is a narrow comic "U" read as "LI" ("LIN POCO" for "UN POCO"), which the translators
understood in the pages we read.

### Translating

chrF for the average of the 30 language pairs, and for the OpenMantra pages. "Before" is what 1.0 would have done with a
perfect reader.

| Model and prompt | 30 pairs, before | 30 pairs, now | ja → en | en → es | s/page |
|---|---|---|---|---|---|
| **Index-Translate 2B, "base"** (fast) | 69.7 | 78.5 | 39.0 | 39.7 | 1.2 |
| Index-Translate 2B, "manga" | – | 78.8 | 38.7 | 39.4 | 1.3 |
| Hy-MT3 1.8B, "base" | 61.2 | 76.7 | 36.4 | 36.7 | 1.2 |
| Hy-MT3 1.8B, "manga" | – | 76.3 | 36.8 | 37.4 | 1.3 |
| Gemma 4 E2B, "manga" | – | 80.5 | 40.5 | 40.8 | 1.7 |
| **Gemma 4 E4B, "manga"** (quality) | 75.4 | 79.4 | 43.8 | 39.7 | 9.1 |

The time of Gemma 4 E4B was taken while other tests used the computer. In the whole pipeline it takes 5.9 s per page
on five Japanese pages, the same as version 1.0 (6.0 s), and up to 16 s on pages with 17 bubbles.

Japanese → Spanish did not get worse: 46.0 with Index-Translate 2B (45.5 in round 3); Hy-MT3 1.8B scored 44.5.

**Capitals were the main problem.** Comics are lettered in capitals, and the small models treated "ESTAVA CHOVENDO" as
if it were not ordinary text: they left whole words in Portuguese. Turning capitals into sentence case before translating
fixed most of it. The lettering turns the result into capitals again, so nothing is lost on the page.

**Decision:** keep the two profiles. Gemma 4 E4B is the best from Japanese. Between European languages the three models
are close, so the fast profile is a good choice there: similar quality in a fraction of the time. Gemma 4 E2B is slightly
ahead of the fast profile, but it is twice the size; it can be set in `config.toml`.

### Models considered and not used

- **Hy-MT3 1.8B** (November 2026, 102 languages): measured above; behind Index-Translate 2B at the same speed.
- **Hy-MT3 7B and Index-Translate 9B**: too large for 6 GB next to the vision models.
- **PaddleOCR-VL 1.6**: one reader for every script, but it needs more video memory than is left.
- **Baberu OCR**: Japanese, Chinese and English only.
- **Tiny Aya**: licence for non-commercial use only. **TranslateGemma 4B**: gave no usable JSON in round 3.

Sources: [Index-Translate](https://arxiv.org/abs/2609.40181), [PP-OCRv6](https://arxiv.org/abs/2606.13108),
[Hy-MT3](https://arxiv.org/abs/2611.27673).

### Limits

- Chinese and Korean pages are read by Hayai and translated, but have not been measured. Cyrillic is not supported.
- Bubbles are sent to the translator in Japanese order (right to left). In Western comics this only affects the context.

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

- **Other Japanese readers** (manga-ocr CPT-flex, nar-small, Hayai v2.5): reading is already at 1.3 % CER; two of them are
  for non-commercial use only.
- **Showing the page image to the translator**: Gemma 4 can read images, but this needs several times more memory
  and time than a 6 GB GPU allows.
- **More context**: giving earlier pages did not change the score with any model.
