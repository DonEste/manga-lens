# manga-lens engine

The Python package behind manga-lens: an HTTP server on `127.0.0.1` that translates manga pages with local models.
See `../docs/ARCHITECTURE.md` for the design and `../docs/ADDING_A_MODEL.md` to swap a model.

## Install

Python 3.11 or newer, an NVIDIA GPU with about 5 GB free for the default models.

```powershell
cd engine
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[models,dev]"   # the [models] extra installs torch, transformers and rfdetr
.venv\Scripts\manga-lens setup      # asks before downloading ~2.2 GB of models and the llama.cpp runtime
.venv\Scripts\manga-lens doctor     # checks the GPU, models, llama-server and fonts
```

Install PyTorch with the CUDA build that matches your driver if pip picks a CPU build
(see <https://pytorch.org/get-started/locally/>). Without the `[models]` extra the engine still runs its tests and
`--fake-engine`.

## Run

```powershell
..\scripts\start.ps1                              # from the repository root: serve for the unpacked extension
.venv\Scripts\manga-lens serve --extension-dir ..\extension\src
.venv\Scripts\manga-lens serve --fake-engine --delay 0.4   # no models: draws a frame (for extension work)
```

`serve` writes `local.json` (port and token) into `--extension-dir` and never prints the token. Stop with Ctrl+C: this
also stops llama-server. Options: `--port`, `--token-file`, `--cache-dir`, `--config`.

`config.toml` can name adapters as `package.module:Factory`; that code runs with your privileges, so treat the file as
trusted. The token file is protected by the ACL of your user profile on Windows and `0600` elsewhere.

Data lives in `~/.manga-lens/` (override with `MANGA_LENS_HOME`): token, cache, glossary, config, models, logs.
Other environment variables: `MANGA_LENS_MODELS` (model folder, searched first), `MANGA_LENS_LLAMA_SERVER` (path to
`llama-server`), `MANGA_LENS_MANIFEST` (alternative `models.toml`).

## Configuration

`~/.manga-lens/config.toml` overlays `src/manga_lens/default_config.toml`: pick an adapter and model per stage, and set
device and precision. Unknown keys and wrong types are rejected with a message naming the key.

## Tests

```powershell
.venv\Scripts\python -m pytest              # unit tests: no GPU, weights or network needed
.venv\Scripts\python -m pytest --gpu        # also the tests that use the real models (tests/gpu)
ruff check .
```

`python -m unittest discover -s tests -t .` works too. Tests use synthetic pages only.

## Evaluating a model

`tools/evaluate.py` scores a configuration on your own pages and compares two runs; see `../docs/ADDING_A_MODEL.md`.

## Third-party code and models

`src/manga_lens/vendor/hayai/` is upstream code kept unmodified (`vendor/VENDORED.md` lists source, revision and
hashes; `tests/test_cli_misc.py` verifies them). Downloaded models keep their own licences, listed in `models.toml`.
