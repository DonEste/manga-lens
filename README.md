# manga-lens

[![CI](https://github.com/DonEste/manga-lens/actions/workflows/ci.yml/badge.svg)](https://github.com/DonEste/manga-lens/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

Read Japanese manga in Spanish, in the page you already have open, using only your own computer.

manga-lens is a Chrome extension plus a local engine. The extension finds the manga pages on a website and sends them to
the engine on your PC. The engine finds the text, reads it, translates it, erases the original and draws the translation
in its place. No page is sent to a cloud service.

> **Status: early version.** It works, but a small local model makes mistakes: in our own test of 61 texts, about one in
> eight was mistranslated. Sound effects, signs and decorative titles are left in Japanese.

## Features

- Replaces the images in place, without breaking the site's reader.
- Translates the next pages in advance, so turning the page does not mean waiting.
- Supports single-page readers, double pages, vertical strips, long webtoons, canvas readers and background images.
- One key to switch between the original and the translation.
- Your own glossary for names and recurring terms.
- Asks for permission only for the sites you turn it on for.
- Every model can be replaced from a configuration file.

## Requirements

- Windows 10 or 11 and Chrome 120 or newer (tested on Windows 11 and Chrome 159)
- An NVIDIA GPU with 6 GB of memory (tested on an RTX 3060 Laptop)
- Python 3.11 or newer
- About 6 GB of disk space: 2.2 GB of models, the rest for PyTorch

On that laptop a page takes 2 to 3 seconds on average. Pages with many bubbles take longer.

## Install

```powershell
git clone https://github.com/DonEste/manga-lens.git
cd manga-lens\engine
python -m venv .venv
.venv\Scripts\python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu130
.venv\Scripts\python -m pip install -e ".[models]"
.venv\Scripts\manga-lens setup     # downloads the models; asks first
.venv\Scripts\manga-lens doctor    # checks that everything is in place
```

Start the engine from the repository folder. The first start takes about 40 seconds:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

Then load the extension, once:

1. Open `chrome://extensions` and turn on **Developer mode**.
2. Choose **Load unpacked** and select the `extension\src` folder.

The start script pairs the extension with the engine, so there is nothing to copy.

## Use

1. Open a manga page and click the manga-lens icon.
2. Choose **Turn translation on**. Chrome asks for permission for that site and its image server.
3. Read. Pages are replaced as they are ready, and the next ones are prepared in advance.

| Shortcut | Action |
|---|---|
| `Alt+T` | Turn translation on or off in this tab |
| `Alt+O` | Switch between the original and the translation |

Glossary, number of pages prepared in advance and per-site settings are in the extension's options page.

### Choosing the translation model

The default is fast. For better translations, put one of these in `~/.manga-lens/config.toml` and run
`manga-lens setup` to download the model. Times are for a whole page on an RTX 3060 Laptop (6 GB), with the
other models running alongside; quality is chrF against human Spanish references on 197 bubbles.

| Model | Quality | Seconds per page | Video memory |
|---|---|---|---|
| Index-Translate 2B (default) | 45.5 | 2.5 | about 4.0 GB in all |
| Gemma 4 E2B | 48.9 | 4.7 | about 4.4 GB in all |
| Gemma 4 E4B | 53.5 | 6.5 | about 5.7 GB in all: close other GPU programs |

```toml
[translator]
model = "gemma-4-e4b"          # or "gemma-4-e2b"
prompt = "manga"               # instructions for general chat models, with Spanish-specific rules
gpu_layers = 99
extra_args = ["-ot", "token_embd=CPU"]   # keeps the large word table in RAM so the rest fits on the GPU
page_timeout = 120.0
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
    D --> R[Read Japanese<br/>Hayai OCR]
    R --> T[Translate<br/>Index-Translate 2B or Gemma 4 on llama.cpp]
    R --> E[Erase text<br/>LaMa]
    T --> Y[Typeset Spanish]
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
- It never downloads addresses it is given: it only receives image bytes from the extension.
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
them on every push, then builds the engine wheel and the extension archive. Pushing a tag such as `v0.1.0` publishes both
as a GitHub release.

See [CONTRIBUTING.md](CONTRIBUTING.md), [engine/README.md](engine/README.md) and
[extension/README.md](extension/README.md).

## Credits

manga-lens is licensed under [Apache-2.0](LICENSE). It builds on these projects, which keep their own licences:

| Component | Used for | Licence |
|---|---|---|
| [Koharu Layout HighRes](https://huggingface.co/mayocream/koharu-layout-highres) | Text and bubble detection | Apache-2.0 |
| [Hayai OCR v2.7](https://huggingface.co/JustANormalTinkerer/hayai-ocr-v2.7-supernova) (model and bundled code) | Reading Japanese | Apache-2.0 |
| [Index-Translate 2B](https://huggingface.co/IndexTeam/Index-Translate-2B-GGUF) | Translation | Apache-2.0 |
| [Gemma 4 E2B / E4B / 12B](https://huggingface.co/ggml-org/gemma-4-e4b-it-GGUF) (optional) | Translation | Apache-2.0 |
| [LaMa Manga](https://huggingface.co/mayocream/lama-manga) | Erasing text | MIT |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | Running the translation model | MIT |

manga-lens includes no manga. Respect the rights of authors and publishers, and the terms of the sites you read.
