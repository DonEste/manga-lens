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
| `docs/` | Architecture, adding a model, [model comparison](research/MODEL_COMPARISON.md) |
| `bench/` | Quality benchmark (reading, translation, speed) used to choose the models |
| `scripts/` | `start.ps1`: starts the server for the unpacked extension |
| `.github/workflows/` | CI and release packaging |

## Diagrams

### The programs and how they talk

```mermaid
flowchart LR
  subgraph CHROME["Chrome (extension/src)"]
    POP["popup.js / options.js"]
    SW["Service worker: sw.js + background/*"]
    CS["Content scripts: content/*"]
    PAGE["Web page (images)"]
    POP -->|"messages"| SW
    SW -->|"executeScript + commands"| CS
    CS <-->|"watches and replaces"| PAGE
    CS <-->|"job Port (base64 chunks)"| SW
  end

  subgraph ENGINE["Python engine (engine/src/manga_lens): manga-lens serve"]
    H["server/handler.py: HTTP on 127.0.0.1:8777"]
    CA["server/cache.py: disk cache"]
    GL["server/glossary.py"]
    SE["server/sessions.py: earlier pages"]
    Q["server/queue.py: priority queue, one worker"]
    P["pipeline.py: Pipeline.process"]
    H --> CA
    H --> GL
    H --> Q
    Q --> P
    Q --> SE
  end

  subgraph MODELS["Models"]
    TORCH["PyTorch on the GPU (CUDA): detector, reader, eraser"]
    LLS["llama-server (separate process, Vulkan): translator"]
  end

  SW <-->|"HTTP + bearer token"| H
  P --> TORCH
  P -->|"HTTP on 127.0.0.1, random port, own API key"| LLS
```

Only the service worker talks to the engine, and the token never leaves it. The engine has one worker because there
is one GPU. llama-server is a child process supervised by `runtime/llama_server.py` and restarted if it dies.

### One page from start to finish

```mermaid
sequenceDiagram
  autonumber
  actor U as User
  participant CS as Content script
  participant SW as Service worker
  participant H as HTTP handler
  participant CA as Cache
  participant Q as Queue
  participant P as Pipeline
  participant OV as Overlay

  U->>CS: opens the page and turns translation on
  CS->>CS: sources.js finds images near the viewport
  CS->>SW: job Port (priority 0 = visible)
  SW->>SW: checks origin, permissions and non-private address
  SW->>SW: downloads the image (declarativeNetRequest Referer rule)
  SW->>H: POST /v1/translate?session&page&priority&id&target
  H->>H: checks Host, Origin and token
  H->>CA: looks up sha256(version, glossary, target, bytes)
  alt cache hit
    CA-->>H: WebP and texts
    H-->>SW: 200 WebP, X-Cache: hit
  else cache miss
    H->>Q: submit(id, key, priority, data)
    Note over Q: priority 0 (visible) runs before 1 (prefetch)
    Q->>P: process(image, context, cancelled)
    P-->>Q: image and blocks
    Q->>CA: stores WebP and texts
    H-->>SW: 200 WebP, X-Cache: miss, X-Timings
  end
  SW-->>CS: base64 chunks over the Port
  CS->>OV: translated image in a closed shadow root
  OV-->>U: sees the translated page
  loop next pages (priority 1)
    CS->>SW: job Port (priority 1)
  end
  opt the user moves on or turns translation off
    CS->>SW: closes the Port
    SW->>H: POST /v1/cancel?id=ID
  end
```

### The pipeline, stage by stage

```mermaid
flowchart TD
  IN["RGB image"] --> D["1. detect: RF-DETR (PyTorch, fp16)"]
  D -->|"no blocks: image unchanged"| OUT
  D --> R["2. read: Hayai OCR (PyTorch, fp16)"]
  R -->|"mostly Latin alphabet"| R2["read those blocks again: PP-OCRv6"]
  R --> L["detect the language of the page (no model)"]
  R2 --> L
  L -->|"nothing readable, or already in the target language: image unchanged"| OUT
  L --> M["text mask of the blocks to translate"]
  M --> T["3a. translate: llama-server (main thread)"]
  M --> E["3b. erase: LaMa Manga (eraser thread, bf16)"]
  T --> J["wait for both"]
  E --> J
  J --> RS["4. restore: untranslated blocks get their original pixels back"]
  RS --> TS["5. typeset: Pillow letters the translation (no AI)"]
  TS --> OUT["translated image and blocks"]
```

### How configuration becomes a pipeline

```mermaid
flowchart TD
  CLI["cli.py: serve"] --> LC["config.load_config(): default_config.toml + the user's config.toml"]
  LC --> BP["factory.build_pipeline(config)"]
  MAN["models.toml (load_manifest)"] --> BP
  BP -->|"for each stage"| REG["registry.build(stage, adapter, model, options)"]
  REG --> RES["resolve(): built-in name or 'package.module:Factory'"]
  RES --> CRE["adapter.create(BuildContext)"]
  CRE --> CHK["protocol check (isinstance)"]
  CHK --> PIPE["Pipeline(detector, reader, translator, eraser, typesetter)"]
  PIPE -->|"loader thread"| LOAD["Pipeline.load(): VRAM cap, load each stage, version hash, warm-up"]
```

## Engine

| Module | Responsibility |
|---|---|
| `types.py` | Data classes (`Block`, `Detection`, `Context`, `TypesetResult`) and the `Detector`, `Reader`, `Translator`, `Eraser`, `Typesetter` and `Engine` protocols |
| `registry.py` | Maps `(stage, name)` to a factory. Adapters are imported lazily, only when selected; `"package.module:Factory"` selects a third-party adapter |
| `config.py` + `default_config.toml` | Typed settings from `config.toml` with defaults (including `target_language`, for requests that name none); validation with clear errors |
| `languages/` | Target languages: prompt name, output typography, hyphenation, casing, required glyphs (`es.py`, `western.py`); `detect.py` recognises the language of a page |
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
   `sha256(version, glossary digest, target language, image bytes)`: the glossary snapshot is taken when the request arrives and
   travels with the job, so a page is never cached under a glossary it was not translated with.
3. Prompts and model-specific parameters belong to the adapter options, never to the pipeline. The pipeline always
   passes `Context(pages, glossary, target, source)`; an adapter decides what to use (the llama-json translator keeps `context_pages = 0`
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

### "Translate everything"

```mermaid
sequenceDiagram
    participant U as Popup
    participant W as Service worker
    participant B as content/batch.js
    participant R as Reader page
    participant J as content/jobs.js
    U->>W: batchStart
    W->>B: action batch (top frame)
    alt pages below the screen (scrolling reader)
        B->>J: batch(every page, in reading order)
        J-->>B: each page done or failed
    else one page at a time
        loop until nothing changes or a page repeats
            B->>B: wait until the page on screen is translated
            B->>R: keydown ← (→ if the page number went down)
            R-->>B: URL or image changed
        end
    end
    B->>W: batchDone
    W->>W: offscreen.html plays the thump
    B-->>U: progress via status (pages, errors)
```

Pages that a reader cuts into stacked strips are one page for the engine: `kinds/tiled.js` joins them on a canvas before
translating and shows the result over the whole stack (see `extension/README.md`).

## Trust and limits

- `config.toml` is trusted input: an adapter named as `package.module:Factory` is imported and run with your
  privileges. Only use configuration files you wrote or read. The HTTP API never reads configuration or loads code.
- The access token lives in `~/.manga-lens/token` (and in the extension's `local.json`). On Windows it is protected by
  the ACL the user profile already has (other users cannot read it); the server does not change permissions.
  On POSIX the data folder is made `0700` and the token and `local.json` are created `0600`.
- Folders outside the user profile (a clone on `D:\`, a models folder elsewhere) inherit rights that let every local
  account change files on most Windows drives. `scripts/install.ps1` makes the clone, the data folder and the models
  folder private to the current user, SYSTEM and Administrators (`-KeepPermissions` skips it). An installation made
  before 1.0.0 keeps its permissions; on a shared PC, run the installer again or restrict them by hand.
- **Images.** The service worker decodes every page image with Chrome's own decoder (`createImageBitmap`, which runs
  in Chrome's sandbox) and re-encodes it as PNG (`background/reencode.js`). The engine accepts PNG only: it checks the
  signature before parsing and tells Pillow to try no other decoder. Bytes chosen by a website never reach the JPEG,
  WebP or AVIF decoders of the engine.
- **Cookies.** The extension downloads an image with the user's cookies only when the image is on the same site
  (registrable domain) as the page, and never follows a redirect while sending them (it retries without cookies). A
  per-site option in the popup allows cookies to that site's image servers on other domains. Without this rule a
  page could make the extension send logged-in requests to any site it has permission for.
- **Engine identity.** Before it sends the token or an image, the service worker asks `GET /v1/health?nonce=N` and
  checks the HMAC-SHA256 the engine answers (`manga-lens-proof:N:port`, keyed with the token). A program that took
  port 8777 while manga-lens was closed gets neither the token nor any page. The check runs once per engine and again
  after the engine was unreachable.
- **Closed layers.** Translations are drawn inside closed shadow roots that page scripts cannot open. They carry no CSS
  animations or transitions, because `document.getAnimations()` would hand the page an element inside the root.
- **Image addresses.** On a public page the extension downloads only from ports 80 and 443, except from the page's own
  origin. A public name can still resolve to a private address (DNS rebinding); Chrome's own Private Network Access
  checks do not apply to extension requests, so this residual risk is accepted, and the loopback engine port is
  always refused.
- The HTTP server is bounded: at most 48 concurrent connections (more get an immediate 503), 32 queued pages, 256 MB of
  queued uploads in memory, 10 s to send the request headers and 120 s for a body. Only callers that sent the token
  have an oversized body drained.
- `GET /v1/health` is public and says only `status`, `version` and `profile`. Error responses carry fixed messages; details and
  tracebacks go to the console of `manga-lens serve` (never texts or the token).

- The native messaging host (below) can only be started by the extension whose id is in its manifest; Chrome checks
  that. It hands the extension the token, starts `manga-lens serve` with a fixed command line, and stops only the
  process recorded in `engine.json`, and only if that process id still belongs to a Python program and was started by
  the host (`owner: "host"`); an engine started from a terminal is left alone.

See also the [1.0.0 review report](reviews/1.0.0.md) for the findings behind these rules.

## Native messaging host (starting the engine from the extension)

`manga-lens install-host` (run by `scripts/install.ps1`) writes a launcher and a host manifest into
`~/.manga-lens/native/` and registers them for Chrome and Edge under `HKCU\Software\…\NativeMessagingHosts`
(on Linux and macOS, a JSON file in the browser's profile). The extension id is fixed by the `key` in
`extension/src/manifest.json`, so it does not depend on the folder the extension is loaded from.

```mermaid
sequenceDiagram
    participant P as Popup
    participant W as Service worker
    participant H as Host (manga_lens.host)
    participant E as manga-lens serve
    P->>W: engineStart {profile}
    W->>H: sendNativeMessage {cmd: start, profile}
    H->>E: spawn, detached: serve --profile quality
    E-->>H: engine.json {pid, port, profile}, /v1/health
    H-->>W: {running, status, port, profile, token, profiles}
    W->>E: /v1/health until ready, then /v1/translate with the token
    P->>W: engineStop
    W->>H: {cmd: stop}
    H->>E: POST /v1/shutdown (token), kill the process tree if it does not stop
```

Chrome runs the host for each message; it imports neither torch nor the pipeline, so it answers in a fraction of a
second. Two popups or a popup and the service worker may send commands at once, so `start` and `stop` run under a
lock file (`host.lock`, treated as stale after 150 s). `start` records `{pid, port, profile, owner, starting}` in
`engine.json` straight away, so `status` reports `starting` for up to 120 s instead of "stopped" while the models
load. When loading fails, `manga-lens serve` writes `engine-error.json` with a short message; `status` reports it until
the next start, and the popup shows it. On exit the engine removes the `local.json` it wrote, so a later engine is not
shadowed by a stale token. When the engine cannot be reached, the service worker asks the host for the current token
and port once before giving up. Commands: `status`, `start`, `stop`, `restart`. Profiles (`profiles.py`) replace the `[translator]` table of
the configuration: `fast` is Index-Translate 2B, `quality` is Gemma 4 E4B with its word table kept in RAM.

## HTTP API (127.0.0.1:8777)

Every route except `/v1/health` needs `Authorization: Bearer <token>`. Only `chrome-extension://` origins, or requests
without an `Origin`, are accepted, and `Host` must be `127.0.0.1` or `localhost`. The engine never downloads URLs it is given.

| Route | Purpose |
|---|---|
| `GET /v1/health` | `{"status": "loading" \| "ready" \| "error", "version": …, "profile": …}` (nothing else). With `?nonce=` (32–128 hex digits) also `proof`: HMAC-SHA256 of `manga-lens-proof:<nonce>:<port>` keyed with the token |
| `POST /v1/shutdown` | Asks `manga-lens serve` to stop (202); used by the native host |
| `POST /v1/translate?session=S&page=N&priority=P&id=ID&target=LANG` | Body: PNG only (the extension re-encodes every image in Chrome). Returns the translated image. `target`: `de`, `en`, `es`, `fr`, `it` or `pt` (400 `bad_language` otherwise); without it, `target_language` of the configuration. `priority`: 0 visible, 1 prefetch |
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
| `logs/` | `llama-server.log`, and `engine.log` and `host.log` when the extension starts the engine |
| `engine.json`, `engine-error.json`, `host.lock` | The engine the host started, its last load error, and the host's lock |
| `engine.json` | `{pid, port, profile}` of the running engine; removed when it stops |
| `native/` | Native messaging launcher and host manifest |
