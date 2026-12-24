# Changelog

## 1.1.0

### Languages
- **Choose the output language** in the popup or the options: English, French, German, Italian, Brazilian Portuguese or
  Spanish. Changing it needs no restart.
- **The language of the page is detected**, and text already in the output language is left as it is.
- A second reader (PP-OCRv6, 88 MB) for accented letters: ñ, ç, ã, ü and ¿ are no longer lost. Run
  `scripts\install.ps1` or `manga-lens setup` again to download it; without it the engine keeps working as before.
- Text lettered in capitals is translated in sentence case. This alone raised the fast translator from 69.7 to 78.5 chrF
  between the six languages: it no longer leaves words untranslated.
- The instructions for the translator name the page's language instead of assuming Japanese.

### Fixed
- After updating the extension's files, the popup could show a raw message key such as "btnEngineRestart". It now reads
  the text from the new files and offers to reload the extension.
- The browser tests no longer reach the engine of a manga-lens installed on the same PC.

### For adapter authors
- `Typesetter.compose` receives the target language as a third argument, and `Context` has `target` and `source`.
- `POST /v1/translate` accepts `target`; the cache key includes it, so pages cached by 1.0.0 are translated again.

## 1.0.0

First stable release.

### Translation
- Two translators to choose from in the popup: **fast** (Index-Translate 2B, about 2.5 s per page) and **quality**
  (Gemma 4 E4B, about 6.5 s per page on a 6 GB GPU, clearly better Spanish). See [the model comparison](docs/research/MODEL_COMPARISON.md).
- Manga-specific instructions for the translator and Spanish punctuation fixes (¡¿…?!).

### Extension
- **Start, stop and restart the engine from the popup**, through a native messaging host. No terminal needed.
- **Translate everything:** translates every page of a chapter, in scrolling readers and in readers that turn pages
  with the arrow keys, then plays a sound. Reading back is instant from the cache.
- **Pages cut into strips** (as on some readers) are joined, translated once and shown over all the strips.

### Installation
- `scripts/install.ps1` sets up Python, PyTorch, the engine and the models, and registers the native host.

### Security
- Two adversarial reviews; every finding is listed with its status in the [review report](docs/reviews/1.0.0.md).
- Chrome decodes every image and the engine reads PNG only; the engine proves it knows the token before anything is
  sent to it; cookies go only to the page's own site unless allowed; the installer makes its folders private.

### Development
- Unit tests for the engine, the extension and the installer, end-to-end tests in Chrome, coverage in CI, and a
  release workflow that checks the tag against the versions in the code.
