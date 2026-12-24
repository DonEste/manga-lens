# End-to-end tests

Real headless Chrome + the extension + a mock engine + synthetic reader sites. No manga images are stored here:
every page is generated (`png.mjs`). Needs Node ≥ 22.2 and Chrome. No `npm install`.

```
node --test "extension/e2e/**/*.test.mjs"        # whole suite from the repo root (about 3.5 min; the CI command)
node --test --test-name-pattern="^k ·" extension/e2e/e2e.test.mjs   # one case
node extension/e2e/site.mjs --port 8099           # browse the readers by hand: http://reader.localhost:8099/
node extension/e2e/harness.mjs                    # smoke run: open a reader, turn on, check the translation
```

- **Chrome**: `CHROME_PATH`, otherwise auto-detected on Windows / Linux / macOS. `--no-sandbox` is added only when `CI` is set.
- **Engine**: Node mock by default (`mock-engine.mjs`, no Python). `ENGINE=python` runs `python -m manga_lens.cli serve --fake-engine`
  (`ENGINE_PYTHON` = interpreter); cases that need mock-only controls are then skipped. `MM_REAL=1` uses the real engine on 8777
  (token read from `~/.manga-lens/token` inside the process, never printed).
- **Native host**: always simulated (absent, or `launch({ fakeHost })`), so the tests never reach a manga-lens installed on
  the same PC. Only `MM_REAL=1` talks to the real one.
- **Real pages** for manual use: `PAGES_DIR=<folder>` and open `/?f=m`.
- **Extension under test**: `MM_EXT=<folder>` tests another copy of `extension/src` (e.g. a snapshot).
- The harness copies `extension/src` to a temp folder, widens `host_permissions` to the test hosts, writes its own `local.json`
  and loads it with CDP `Extensions.loadUnpacked`. The permission case uses a copy that is not widened.
- "Translated" = red frame (the mock/fake engine draws one) in the pixels of a screenshot; geometry = `getBoundingClientRect` before/after.
- Hosts: `reader|frame|other|hostile.localhost`, CDNs `img|ck.cdn-test.localhost`, and `*.example` (mapped to 127.0.0.1) as "public" names.
- Temp profile and folders are removed even on failure; only the processes the harness started are killed.
