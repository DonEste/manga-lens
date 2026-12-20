# Contributing

1. Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The pipeline and server know only the stage interfaces; keep model
   details inside adapters.
2. Add a test for every behaviour you change. Unit tests must run without a GPU, models or network.
3. Never commit manga pages, model weights, tokens or `extension/src/local.json`. Tests use generated images.
4. Run the checks listed under *Development* in the [README](README.md), and `ruff check .` in `engine/`.
5. For a model change, include before and after results from `engine/tools/evaluate.py`.

Code, comments and documentation are in English. The extension's interface text lives in `extension/src/_locales`; add
every new key to all languages.
