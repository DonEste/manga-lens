# manga-lens

[![CI](https://github.com/DonEste/manga-lens/actions/workflows/ci.yml/badge.svg)](https://github.com/DonEste/manga-lens/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

Read manga and comics in your language, in the page you already have open, using only your own computer.

manga-lens is a Chrome extension plus a local engine. The extension finds the manga pages on a website and sends them to
the engine on your PC. The engine finds the text, reads it, translates it, erases the original and draws the translation
in its place. No page is sent to a cloud service.

> **Status: early version.** It works, but a small local model makes mistakes: in our own test of 61 texts, about one in
> eight was mistranslated. Sound effects, signs and decorative titles are left as they are.

## Features

- Translates into English, French, German, Italian, Brazilian Portuguese or Spanish. The language of the page (those six,
  Japanese, Chinese or Korean) is detected.
- Replaces the images in place, without breaking the site's reader.
- Translates the next pages in advance, so turning the page does not mean waiting.
- Supports single-page readers, double pages, vertical strips, long webtoons, canvas readers, background images and pages
  that the reader cuts into horizontal strips.
- **Translate everything:** one button translates the whole chapter while you wait, then plays a short sound. In a
  scrolling reader it queues every image; in a page-by-page reader it turns the pages with the arrow keys.
- One key to switch between the original and the translation.
- Your own glossary for names and recurring terms.
- Asks for permission only for the sites you turn it on for.
- Every model can be replaced from a configuration file.

## Requirements

- Windows 10 or 11 and Chrome 120 or newer (tested on Windows 11 and Chrome 159)
- An NVIDIA GPU with 6 GB of memory (tested on an RTX 3060 Laptop)
- Python 3.11 or newer
- About 6 GB of disk space: 2.3 GB of models, the rest for PyTorch

On that laptop a page takes 2 to 3 seconds on average. Pages with many bubbles take longer.

## Install

You need Windows, an NVIDIA GPU with 6 GB or more, Chrome or Edge, Git, and Python 3.11 or newer
(or [uv](https://docs.astral.sh/uv/)). Then:

```powershell
git clone https://github.com/DonEste/manga-lens.git
cd manga-lens
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

The installer asks where to keep the models and which translators to download (fast, quality or both), shows
what it will download and asks before doing it. It creates the Python environment, downloads the models
(verified with SHA-256) and registers the small bridge that lets the extension start the engine. It needs no
administrator rights and can be run again to repair or update. For an unattended install:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -ModelsDir D:\models -Translators both -Yes
```

Then load the extension, once:

1. Open `chrome://extensions` and turn on **Developer mode**.
2. Choose **Load unpacked** and select the `extension\src` folder.

<details>
<summary>Manual installation, or starting the engine from a terminal</summary>

```powershell
cd manga-lens\engine
python -m venv .venv
.venv\Scripts\python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu130
.venv\Scripts\python -m pip install -e ".[models]"
.venv\Scripts\manga-lens setup --profile fast --profile quality   # downloads the models; asks first
.venv\Scripts\manga-lens install-host --manifest ..\extension\src\manifest.json
.venv\Scripts\manga-lens doctor                                    # checks that everything is in place
```

Without the bridge, start the engine from the repository folder and keep the window open
(`-Translator quality` for the better translator):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

</details>

## Use

1. Open a manga page and click the manga-lens icon. If the engine is off, choose the translator and press
   **Start engine**; the first start takes about 40 seconds.
2. Choose the language to **translate into**. It is Spanish until you change it.
3. Choose **Turn translation on**. Chrome asks for permission for that site and its image server.
4. Read. Pages are replaced as they are ready, and the next ones are prepared in advance.

| Shortcut | Action |
|---|---|
| `Alt+T` | Turn translation on or off in this tab |
| `Alt+O` | Switch between the original and the translation |

Glossary, number of pages prepared in advance and per-site settings are in the extension's options page.

### Languages

The output language is in the popup and in the options page. Changing it translates the open pages again; no restart is
needed, and pages already translated into each language stay in the cache.

- The language of the page is recognised from its text. Text that is already in the output language is left alone.
- The Japanese, Chinese and Korean reader comes with the basic installation, and so does the reader for accented
  letters. If you installed version 1.0, run `scripts\install.ps1` again to download the second one (88 MB).
- Quality has been measured for Japanese to Spanish and English, and between the six output languages
  ([results](docs/research/MODEL_COMPARISON.md#round-5-more-languages)). Chinese and Korean pages are read and
  translated, but have not been measured.
- Translating **into** Japanese, Chinese or Korean is not supported: the lettering only writes horizontal Latin text.
- For pages in European languages, the **Fast** translator is nearly as good as **Quality** and much quicker. From
  Japanese, **Quality** is clearly better.
- Glossary terms are shared by all output languages.

### Translating a whole chapter first

Some readers show one page at a time, so each page would otherwise mean a wait of a few seconds. Press
**Translate everything** in the popup instead:

- **Scrolling readers** (all pages under each other): every image is queued in reading order. Nothing scrolls.
- **Page-by-page readers**: manga-lens waits until the page on screen is translated, presses the arrow key that turns the
  page, checks that the page really changed (the address or the image), and repeats. It tries `←` first, as Japanese
  readers do, and switches to `→` if the page number went down. Keep the tab in front while it runs.
- When the last page is done you hear a short "thump". Go back to the first page: every page now comes from the cache.
- Press the button again (**Stop**) to end it early. Pages already translated stay in the cache.

### Choosing the translation model

The extension's popup offers two translators; changing it restarts the engine. Times are for a whole page on an
RTX 3060 Laptop (6 GB), with the other models running alongside; quality is chrF against human Spanish
references on 197 bubbles ([how they were chosen](docs/research/MODEL_COMPARISON.md)).

| Translator | Model | Quality | Seconds per page | Video memory |
|---|---|---|---|---|
| Fast | Index-Translate 2B | 45.5 | 2.5 | about 4.0 GB in all |
| Quality | Gemma 4 E4B | 53.5 | 6.5 | about 5.7 GB in all: close other GPU programs |

The profiles are defined in `engine/src/manga_lens/profiles.py`. From a terminal, `manga-lens serve --profile
quality` does the same. Without a profile the engine uses the `[translator]` table of `~/.manga-lens/config.toml`,
for example Gemma 4 E2B (48.9, 4.7 s per page):

```toml
[translator]
adapter = "llama-json"
model = "gemma-4-e2b"
prompt = "manga"               # instructions for general chat models, with rules for each language
gpu_layers = 99
```

If the GPU runs out of memory, Windows moves part of the model to system RAM without an error and pages take
several times longer. Use the default model, or Gemma 4 E2B, if that happens.

To use another font, set `fonts = ["C:/path/to/font.otf"]` under `[typesetter]`.

## How it works

```mermaid
flowchart LR
  subgraph Chrome
    P[Web page] --> C[Content scripts<br/>find and replace images]
    C <--> W[Service worker<br/>permissions, downloads, queue]
  end
  subgraph Engine["Local engine (127.0.0.1)"]
    S[HTTP server<br/>queue, cache, glossary] --> D[Detect text and bubbles<br/>RF-DETR]
    D --> R[Read text and detect its language<br/>Hayai OCR, PP-OCRv6]
    R --> T[Translate<br/>Index-Translate 2B or Gemma 4 on llama.cpp]
    R --> E[Erase text<br/>LaMa]
    T --> Y[Letter the translation]
    E --> Y
  end
  W <--> S
```

Each stage is an independent adapter behind a small interface, chosen in `config.toml`. To try another translation
model, add it to the model manifest and change one line. See [docs/ADDING_A_MODEL.md](docs/ADDING_A_MODEL.md).

The full design, the HTTP API and the order in which components call each other are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Why these models were chosen, with measurements and sample pages, is in
[docs/research/MODEL_COMPARISON.md](docs/research/MODEL_COMPARISON.md); the scripts behind it are in
[bench/](bench/README.md).

## Privacy and security

- The engine listens only on `127.0.0.1` and needs a random token. Websites cannot call it.
- It never downloads addresses it is given: it only receives images from the extension, re-encoded as PNG by Chrome.
- The extension checks that the program on the engine's port knows the token before it sends anything to it.
- Your cookies go only to image servers of the page's own site, unless you allow another domain for that site.
- The installer makes its folders private to your account when they are outside your user profile.
- Version 1.0.0 was checked by two adversarial reviews; see the [review report](docs/reviews/1.0.0.md).
- Translated pages are cached on your disk in `~/.manga-lens/cache`. Delete that folder to clear them.
- To report a security problem, see [SECURITY.md](SECURITY.md).

## Development

```powershell
cd engine
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
cd ..
node --test "extension/tests/**/*.test.mjs"
node --test "extension/e2e/**/*.test.mjs"
```

The tests need no GPU, models or network. The last command drives a real Chrome with a temporary profile. CI runs all of
them on every push, then builds the engine wheel and the extension archive. Pushing a tag such as `v1.0.0` publishes both
as a GitHub release.

See [CONTRIBUTING.md](CONTRIBUTING.md), [engine/README.md](engine/README.md) and
[extension/README.md](extension/README.md).

## Credits

manga-lens is licensed under [Apache-2.0](LICENSE). It builds on these projects, which keep their own licences:

| Component | Used for | Licence |
|---|---|---|
| [Koharu Layout HighRes](https://huggingface.co/mayocream/koharu-layout-highres) | Text and bubble detection | Apache-2.0 |
| [Hayai OCR v2.7](https://huggingface.co/JustANormalTinkerer/hayai-ocr-v2.7-supernova) (model and bundled code) | Reading Japanese, Chinese, Korean and English | Apache-2.0 |
| [PP-OCRv6](https://huggingface.co/PaddlePaddle/PP-OCRv6_medium_rec_safetensors) (medium recogniser, small line detector) | Reading languages with accented letters | Apache-2.0 |
| [Index-Translate 2B](https://huggingface.co/IndexTeam/Index-Translate-2B-GGUF) | Translation | Apache-2.0 |
| [Gemma 4 E2B / E4B / 12B](https://huggingface.co/ggml-org/gemma-4-e4b-it-GGUF) (optional) | Translation | Apache-2.0 |
| [LaMa Manga](https://huggingface.co/mayocream/lama-manga) | Erasing text | MIT |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | Running the translation model | MIT |

manga-lens includes no manga. Respect the rights of authors and publishers, and the terms of the sites you read.
