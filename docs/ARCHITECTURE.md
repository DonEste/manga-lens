# Architecture

manga-lens has two programs that talk over HTTP on your own machine:

```
web page ── content script ── service worker ──HTTP 127.0.0.1──▶ engine (Python) ──▶ llama-server
            (finds/replaces     (permissions,                      detect → read → translate ┐
             images)             bytes, queue)                                     erase ────┴▶ typeset
```

## Repository layout

| Path | Contents |
|---|---|
| `engine/` | Python package `manga_lens` (HTTP server and translation pipeline) |
| `extension/` | Chrome extension (Manifest V3, plain JavaScript, no build step); see [Extension](#extension-extensionsrc) and `extension/README.md` |
| `docs/` | Architecture, adding a model |
| `scripts/` | `start.ps1`: starts the server for the unpacked extension |
| `.github/workflows/` | CI and release packaging |

## Engine

| Module | Responsibility |
|---|---|
| `types.py` | Data classes (`Block`, `Detection`, `Context`, `TypesetResult`) and the `Detector`, `Reader`, `Translator`, `Eraser`, `Typesetter` and `Engine` protocols |
| `registry.py` | Maps `(stage, name)` to a factory. Adapters are imported lazily, only when selected; `"package.module:Factory"` selects a third-party adapter |
| `config.py` + `default_config.toml` | Typed settings from `config.toml` with defaults (including `target_language`); validation with clear errors |
| `languages/` | One module per target language: prompt name, output typography, hyphenation, casing, required glyphs |
| `models.py` + `models.toml` | Model manifest (repository, pinned revision, files, `weights`, size, sha256, licence) and lookup on disk |
| `installer.py` | `manga-lens setup`: verified HTTPS downloads, atomic install, safe zip extraction |
| `factory.py` | Builds a `Pipeline` from a `Config` (the only place that wires stages) |
| `pipeline.py` | Orchestrates the stages. Knows only the protocols: it never imports an adapter |
| `detectors/`, `readers/`, `translators/`, `erasers/`, `typesetters/` | One adapter per package: its factory is `create(ctx)` |
| `runtime/` | llama-server supervisor, Windows job object, GPU memory cap |
| `server/` | `app.py` (engine, queue, caches), `handler.py` (HTTP), `limits.py` (connection and memory caps), `images.py`, `sessions.py`, `queue.py`, `cache.py`, `glossary.py`, `auth.py`, `fake.py` |
| `cli.py`, `doctor.py` | `manga-lens serve`, `setup`, `doctor` |
| `vendor/hayai/` | Unmodified third-party model code (see `vendor/VENDORED.md`) |

### Who calls whom

```
cli serve ─▶ server.app.Server ─▶ server.queue.JobQueue ─▶ Server._process ─▶ Pipeline.process
                │  (HTTP: handler)       (priorities,           (decode, glossary snapshot,      │
                │  cache / sessions /     dedup, cancel)         session context, encode, cache)  │
                └─ glossary store                                                                 ▼
   Detector.detect ─▶ Reader.read ─▶ ┬─ Translator.translate(texts, Context)   ─┬▶ restore untranslated ─▶ Typesetter.compose
                                     └─ Eraser.erase(image, Detector.text_mask) ┘   (translate and erase run concurrently)
```

`factory.build_pipeline()` creates the stages from the configuration (no weights needed), validating that each one
implements its protocol, so `serve` refuses a bad configuration before it listens. `Pipeline.load()` loads the stages (translator first, since its server takes longest) and computes `version`.
`Pipeline.process(image, context, cancelled)` polls `cancelled()` between stages.

Rules:

1. To add or swap a model: one adapter (or only a manifest entry, when the new model runs on an existing adapter)
   plus a few lines in `config.toml`. Nothing else changes.
2. Every adapter exposes `load()`, `close()` and `fingerprint` (a string that changes whenever its output could
   change). The pipeline version is derived from the fingerprints and the pipeline settings. The cache key is
   `sha256(version, glossary digest, image bytes)`: the glossary snapshot is taken when the request arrives and
   travels with the job, so a page is never cached under a glossary it was not translated with.
3. Prompts and model-specific parameters belong to the adapter options, never to the pipeline. The pipeline always
   passes `Context(pages, glossary)`; an adapter decides what to use (the llama-json translator keeps `context_pages = 0`
   by default, but always applies the glossary).
4. A translator never reports success for a page it could not translate: backend outages raise
   `TranslatorUnavailable` (HTTP 500 `engine_error`, nothing cached). Only a text the model answered badly stays
   untranslated. A page has a deadline (25 s by default; the browser extension gives up at 30 s) and polls
   `Context.cancelled` so that a cancelled prefetch frees the single worker within about a second.
5. A running prefetch (priority 1) yields to a waiting visible page (priority 0) and is requeued.
6. Unit tests need no GPU, no model weights and no network. Tests that do are under `engine/tests/gpu/`.

## Extension (`extension/src`)

Details, structure and "how to add a kind of page element" are in `extension/README.md`. Three parts: the **popup / options**
(user actions, settings), the **service worker** (permissions, downloads, the only holder of the token) and the **content scripts**
(injected into the page the user turned on: they find the images and show the translations). The page never sees the token, a URL of
a cross-origin image, or the translated pixels (closed shadow roots); private addresses are never requested.

### Who calls whom: click on "Turn translation on" → image shown

```
popup.js  click #toggle
  │  chrome.permissions.request(missing hosts)           (first call of the click: it needs the gesture)
  ▼  sendMessage {activate}
sw.js ─▶ background/activation.activate(tab)
  │       classifyPage · setActivation(storage.session) · syncContentScripts · executeScript(CONTENT_FILES)
  ▼       notify(tab, {action:'activate', settings, original})            CONTENT_FILES = background/content-files.js
content/main.js  (composition root: creates every object once and passes each what it needs)
  │  start(): settings.update · translator.start · sources.start
  ▼
content/sources.js   IntersectionObserver ("near the viewport") · MutationObserver · open shadow roots · kinds registry
  │  events.onCheck(el)                                  an element came near, loaded, or changed
  ▼
content/translator.js  check(el)
  │  kind = kinds.of(el)                                 content/kinds/{image,canvas,background}.js (the only code that knows the element type)
  │  id = kind.identify(el)   same picture as before? keep : drop the old translation
  │  env.eligible(el)         near, visible, big enough
  │  src = kind.read(el, id)  {url | blob, width, height}
  │  cache hit?  ─────────────────────────────────────────────────────────────────────┐
  ▼ no                                                                                   │
content/jobs.js  request(spec, target)  ─▶ scheduler.js (visible before prefetch, ≤ 2 jobs, pre-emption)
  ▼
content/page-runner.js  run(job, spec)        whole page, or tall-strip.js (cut at blank rows, translate tiles, stitch)
  │  bus.job({mode, url|blob}) ── Port 'job' ──▶ background/job.js  handleJob(port)
  │                                                │  validateSender · host permission · private-address check
  │                                                │  download (DNR Referer rule) or take the bytes sent by the page
  │                                                ▼
  │                                           background/engine.js  POST /v1/translate (Bearer token)   ──▶ engine
  │  ◀── chunks (base64) ◀────────────────────────┘
  ▼
cache.put(blob URL)   ─▶ jobs.js tells every target waiting for the page ─▶ translator.pageReady(target, entry)
  │ ◀──────────────────────────────────────────────────────────────────────────────────┘
  ▼
kind.present(target, env)  ─▶ present/sibling-view.js (host next to the <img>/background) or present/overlay-view.js (fixed layer)
  │  translated image inside a CLOSED shadow root · all layout of all views in one read/write pass per frame (frame-batch.js)
  ▼
status.js ─▶ {type:'status'} ─▶ sw.js ─▶ badge and popup counter · prefetcher.js plans the next pages (priority 1)
```

Rules of the content scripts:

1. **One file, one responsibility, explicit wiring.** Constructors receive their collaborators (a missing one throws
   `X is missing Y`); `main.js` is the only place that creates objects. Nobody mutates another object's settings or flags.
2. **One list of scripts**, `background/content-files.js`; each file declares what it needs (`use(...)`), so a wrong order or a
   missing file fails with a message naming the file.
3. **One adapter per kind of page element** (`kinds/`). Elsewhere there is no `if kind === …`; a new kind is one new file plus its
   entry in the list.
4. **Presentations share one interface** (`setImage`, `setHidden`, `refresh`, `refreshSoon`, `remove`), so the translator treats an
   element host, a fixed-layer overlay and a screenshot alike.
5. **Site-specific knowledge** (lazy attributes, placeholders, per-host overrides) lives in `site-tweaks.js` only.

## Trust and limits

- `config.toml` is trusted input: an adapter named as `package.module:Factory` is imported and run with your
  privileges. Only use configuration files you wrote or read. The HTTP API never reads configuration or loads code.
- The access token lives in `~/.manga-lens/token` (and in the extension's `local.json`). On Windows it is protected by
  the ACL the user profile already has (other users cannot read it); the server does not change permissions.
  On POSIX the file is created `0600`.
- The HTTP server is bounded: at most 48 concurrent connections (more get an immediate 503), 32 queued pages, 256 MB of
  queued uploads in memory, 10 s to send the request headers and 120 s for a body. Only callers that sent the token
  have an oversized body drained.
- `GET /v1/health` is public and says only `status` and `version`. Error responses carry fixed messages; details and
  tracebacks go to the console of `manga-lens serve` (never texts or the token).

## HTTP API (127.0.0.1:8777)

Every route except `/v1/health` needs `Authorization: Bearer <token>`. Only `chrome-extension://` origins, or requests
without an `Origin`, are accepted, and `Host` must be `127.0.0.1` or `localhost`. The engine never downloads URLs it is given.

| Route | Purpose |
|---|---|
| `GET /v1/health` | `{"status": "loading" \| "ready" \| "error", "version": …}` (nothing else) |
| `POST /v1/translate?session=S&page=N&priority=P&id=ID` | Body: JPEG, PNG, WebP or AVIF. Returns the translated image. `priority`: 0 visible, 1 prefetch |
| `POST /v1/cancel?id=ID` | Cancels a queued or running job |
| `GET /v1/texts?key=K` | `[{box, source, target}]`; `K` comes from the `X-Cache-Key` response header |
| `GET /v1/glossary`, `PUT /v1/glossary` | `{"terms": {"source": "target"}}`; at most 500 terms, 40-character terms, 60-character renderings. Stored in `~/.manga-lens/glossary.json` |

Errors are JSON `{"error": code, "message": text}`: 400, 401, 403, 404, 409 cancelled, 413, 415, 500, 503 loading or busy.
Response headers: `X-Cache-Key`, `X-Cache: hit|miss`, `X-Timings`.

Error codes: `bad_request`, `unauthorized`, `host_not_allowed`, `origin_not_allowed`, `not_found`, `cancelled` (409),
`body_too_large`/`image_too_large` (413), `unsupported_format`/`corrupt_image` (415), `engine_error`, `internal_error`
(500), `loading`, `engine_failed`, `busy` (503).

## User data (`~/.manga-lens/`, override with `MANGA_LENS_HOME`)

| Path | Contents |
|---|---|
| `token` | Random access token (created on first start, owner-only permissions) |
| `cache/` | Translated pages, keyed as described above, LRU-evicted |
| `glossary.json` | The glossary |
| `config.toml` | Optional configuration; defaults are in `default_config.toml` |
| `models/` | Downloaded models (an existing Koharu store is also searched; `MANGA_LENS_MODELS` takes precedence) |
| `runtime/` | llama.cpp downloaded by `setup` |
| `logs/` | `llama-server.log` |
