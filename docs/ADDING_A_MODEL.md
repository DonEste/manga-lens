# Adding or swapping a model

Every stage (detector, reader, translator, eraser, typesetter) is chosen in `config.toml`:

```toml
[translator]
adapter = "llama-json"          # which code runs the model
model   = "index-translate-2b"  # which entry of models.toml (weights, pinned revision, checksums)
context_pages = 0               # every other key is an option of that adapter
```

Put your file at `~/.manga-lens/config.toml` or pass `--config PATH` to `manga-lens serve`. Keys you do not set keep
their defaults (`engine/src/manga_lens/default_config.toml`). Unknown keys and wrong types are reported at start-up.

## Case 1: a different GGUF translation model (no code)

The `llama-json` adapter works with any instruction-tuned GGUF that follows JSON instructions. Example with a
hypothetical `acme/Translate-3B-GGUF`:

1. Add an entry to `engine/src/manga_lens/models.toml` (or to a copy; see "Using a private manifest" below):

   ```toml
   [models.acme-translate-3b]
   role = "translator"
   description = "Acme Translate 3B, Q4_K_M"
   weights = "Translate-3B.Q4_K_M.gguf"      # the file adapters load; optional when the model has a single file
   repo = "acme/Translate-3B-GGUF"
   revision = "<full 40-character commit hash>"
   license = "Apache-2.0"
   files = [
     { name = "Translate-3B.Q4_K_M.gguf", size = 1234567890, sha256 = "<sha256>" },
   ]
   ```

   Get size and sha256 from the file's page on the Hub ("Copy SHA256"), or compute them with `sha256sum`.
   **Pin the commit, not `main`**: the manifest is what makes installs reproducible.

2. Point the config at it:

   ```toml
   [translator]
   adapter = "llama-json"
   model = "acme-translate-3b"
   prompt = "natural"             # or instruction = "..." to write your own
   ```

3. `manga-lens setup` downloads it, `manga-lens doctor` checks it.
4. Compare it with the current model (below). The cache key includes the pipeline version, which includes the
   translator's fingerprint (model id and prompt settings), so old pages are not served for the new model.

If the model needs another prompt format or runtime, write an adapter (case 2).

## Case 2: a new adapter

An adapter is a factory plus a class that satisfies the stage protocol in `engine/src/manga_lens/types.py`:

```python
# my_pkg/translator.py
from dataclasses import dataclass
from manga_lens.registry import BuildContext
from manga_lens.types import Context

@dataclass
class Options:
    temperature: float = 0.0          # defaults double as documentation; types are checked

class MyTranslator:
    def __init__(self, weights, options: Options, model_id: str):
        self.weights, self.options, self.model_id = weights, options, model_id

    @property
    def fingerprint(self) -> str:      # must change whenever the output could change
        from manga_lens.fingerprint import fingerprint
        return fingerprint((self.model_id, self.options))

    def load(self) -> None: ...        # load weights (called once, may be slow)
    def close(self) -> None: ...       # free GPU memory, stop processes (called once, always)

    def translate(self, texts: list[str], context: Context) -> list[str]:
        # Same length and order as `texts` (a different length is an error); "" means "leave the original text".
        # `context.glossary` maps source terms to the required rendering; `context.pages` is earlier pages.
        # `context.cancelled()` turns True when the page is no longer wanted (the user scrolled away, or a visible
        # page is waiting for the GPU): poll it in long loops and raise `manga_lens.types.Cancelled`.
        # Raise `manga_lens.errors.TranslatorUnavailable` when the backend cannot answer: the page is then reported
        # as an error and is NOT cached. Return "" only for a text the model could not translate.
        ...

def create(ctx: BuildContext) -> MyTranslator:
    options = ctx.parse_options(Options)               # validates the keys of [translator]
    return MyTranslator(ctx.weights(), options, ctx.require_model().key)   # ctx.language: the target language
```

Select it without registering anything:

```toml
[translator]
adapter = "my_pkg.translator:create"
model = "my-model"          # optional; omit if the adapter needs no manifest entry
temperature = 0.2
```

Rules for adapters:

- Import heavy libraries (torch, transformers…) inside `load()`, not at module level, so the engine and its tests
  start without them.
- Take weights from the manifest (`ctx.weights()` for the declared weights file, `ctx.model_folder()` for the whole
  folder). Both are resolved late, so building a pipeline (config check, `doctor`, `setup`) never needs the files, and
  a missing `model = "..."` is reported by name.
- Use `ctx.language` for anything that depends on the target language (see "Adding a target language").
- The registry checks that the object you return has every member of the stage's protocol and refuses to start
  otherwise.
- Return the same number of items as you received; report "no translation" as `""`, never raise for one bad text.
- Never put prompts or model-specific constants in the pipeline: they belong in your adapter's options.

The other stages work the same way: a detector returns a `Detection` and builds erase masks (`text_mask`), a reader
fills `block.source`, an eraser returns the page without the original text, a typesetter returns a `TypesetResult`.
The built-in adapters in `detectors/`, `readers/`, `erasers/`, `typesetters/` are complete examples; the unit test
`tests/test_registry_config.py` shows a dummy translator wired in through configuration only.

Optional hooks, looked up with `getattr`, so no stage is required to have them:

- `diagnose(self) -> list[manga_lens.types.Check]`: extra lines for `manga-lens doctor` (for example "weights found",
  "font covers the language").
- `missing_runtime -> str | None`: the key of a `[runtime.*]` entry of `models.toml` that `manga-lens setup` has to
  download for this stage (the llama-json translator uses it for llama.cpp).
- `extra_models -> tuple[str, ...]`: models the stage uses besides the one in its `model` setting, so that `setup`
  downloads them and `doctor` checks them (the multilingual reader uses it for its second reader).

## Adding a target language

English, French, German, Italian, Brazilian Portuguese and Spanish ship. A language is an object that satisfies
`manga_lens.languages.Language`. For one written in the Latin alphabet, `languages/western.py` has the class
`WesternLanguage`: fill in its fields. Otherwise write a module:

```python
# languages/ca.py
class Catalan:
    code = "ca"
    name = "Catalan"                       # English name used in the prompt: "Translate ... into Catalan"
    required_glyphs = "àçèéíïòóúü·"        # `doctor` and the log warn when the font cannot draw them
    short_words = frozenset({"el", "la", "els", "les", "de", "i", "a", "en", "un", "una"})   # never end a line
    prompt_notes = ""                      # optional rules for the "manga" prompt
    japanese_notes = ""                    # optional: how to render Japanese interjections and forms of address

    def postprocess(self, text: str) -> str: ...      # punctuation and typography of the model output
    def upper(self, text: str) -> str: ...            # lettering case
    def syllables(self, word: str) -> list[str]: ...  # hyphenation points; [word] when unsure

LANGUAGE = Catalan()
```

Then:

1. Add `"ca": "manga_lens.languages.ca:LANGUAGE"` to `BUILTIN` in `languages/__init__.py` (or call
   `languages.register(...)` from your own package).
2. Add its name and its frequent words to `languages/detect.py`, so that pages written in it are recognised.
3. Add the code to `TARGETS` in `extension/src/shared/settings.js`; a test checks that both lists are equal.

The language asked for is part of the cache key, so pages in another language are never reused. See
`tests/test_languages.py` (a complete made-up language) and `tests/test_multilingual.py` for the tests a new language
should get: detection, prompt, post-processing examples, syllables. Prompts live in `translators/prompts.py` as
templates with `{source}` and `{language}`; the Spanish output is pinned byte for byte by a test.

## Comparing a candidate with the current model

`engine/tools/evaluate.py` runs a config over a folder of pages and scores it against a reference file
(detection recall/precision, reading error rate, time per page, share of translated blocks). It keeps every
source/target pair so you can read the two translations side by side.

```powershell
cd engine
.venv\Scripts\python tools\evaluate.py --pages C:\pages --reference reference.json --out current.json
.venv\Scripts\python tools\evaluate.py --pages C:\pages --reference reference.json --config candidate.toml --out candidate.json
.venv\Scripts\python tools\evaluate.py --compare current.json candidate.json
```

Reference file (you write it once for your test pages; use pages you have the right to use):

```json
{"pages": [{"id": "p01", "file": "p01.jpg",
            "blocks": [{"box": [x, y, width, height], "source": "日本語"}]}]}
```

Only change a default when the candidate is at least as good on your pages **and** you have read the differences.

## Using a private manifest

`models.toml` ships inside the package. To add models without editing it, copy it, add your entries, and point
`MANGA_LENS_MANIFEST` at the copy. It replaces the built-in manifest entirely, so keep the entries you still use.
