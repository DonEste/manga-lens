# manga-lens extension

Chrome MV3 extension (plain JavaScript, no build step, no dependencies). It replaces the manga images of a page with
translations made by the local engine (`../engine`, HTTP API in `../docs/ARCHITECTURE.md`, which also shows who calls whom
from the click on *Turn translation on* to the image on the page). Load `src/` with *chrome://extensions → Load unpacked*.

## Setup
`src/local.json` (`{"port", "token"}`) is written by the engine's start script and is never committed. Only the service worker reads it.

## Structure (`src/`)
- `sw.js` – service worker: message routing, tab/permission events. State lives in `storage.session` (the worker is ephemeral).
- `background/` – `engine.js` (HTTP client), `job.js` (one Port per image: download, translate, chunked reply),
  `activation.js` (inject/stop, badge), `content-files.js` (**the** list of content scripts), `dnr.js` (Referer + private-address rules), `state.js`.
- `shared/` – ES modules used by the worker and the pages: URL rules, patterns, settings, glossary, referer gate, i18n.
- `popup.*`, `options.*`, `ui.css`, `_locales/{en,es}`.
- `content/` – classic scripts injected into the page, in the order of `background/content-files.js`. They share
  `globalThis.__mangaLens` in the isolated world; `wiring.js` (first) gives each file `use(...)` to declare what it needs, so a
  wrong order or a missing file stops with an error that names the file. One responsibility per file:

| Area | Files |
|---|---|
| Wiring | `wiring.js` (`provide` / `use` / `requireDeps`), `main.js` (the composition root: creates every object, passes each what it needs, runs the lifecycle and the health polling) |
| Kinds of page elements | `kinds/registry.js` (the interface and the registry), `kinds/tiled.js` (a page cut into stacked strips, checked before `image`) + `stitch-plan.js` (pure geometry), `kinds/image.js`, `kinds/canvas.js`, `kinds/background.js`, `kinds/env.js` (what a kind may use) |
| Observing the page | `sources.js` (IntersectionObserver / MutationObserver / shadow roots), `idle-queue.js`, `site-tweaks.js` |
| Deciding | `translator.js` (per element: identify → read → job → show), `targets.js` (the elements being translated), `prefetcher.js` + `prefetch-plan.js` (pure planner), `batch.js` + `batch-plan.js` ("Translate everything": scrolling or page by page, pure decisions apart), `reading-order.js`, `page-settings.js`, `status.js` (what the popup is told) |
| Jobs | `jobs.js` (one job per page, results to the waiting targets), `scheduler.js` (priorities, pre-emption), `page-runner.js` (worker round trip, retry, fallback, cache), `tall-strip.js` + `tall-plan.js` + `tiles.js` (tall strips: cut, translate, stitch), `bus.js` (messages and Ports to the worker), `lru-cache.js` |
| Presentation | `present/sibling-view.js` + `present/painters.js` (next to an `<img>` or a background), `present/overlay-view.js` + `present/layer.js` (fixed layer: canvas, tall strips in progress, badges), `present/tall-progress.js`, `present/frame-batch.js` (one read/write pass per frame), `present/layout-watch.js` (layout shifts), `snapshot.js` (screenshot) |
| Small helpers | `urls.js`, `viewport.js`, `image-io.js` |

## Adding a kind of page element
A *kind* is an adapter for one sort of element that can hold a page image (`<img>`, a CSS background, `<canvas>` today; `<video poster>`
or SVG `<image>` tomorrow). Everything the extension knows about a kind lives in its file; no other file looks at the element type.

1. Create `src/content/kinds/<name>.js` that calls `kinds.register({...})`. The interface is documented at the top of
   `content/kinds/registry.js`; the required parts are:
   - `matches(el)`: is this element one of yours? (cheap, structural)
   - `identify(el, env)`: `{key}` while it shows a picture (the key changes when the picture does), `null` when it shows
     nothing translatable, `NOT_READY` to be asked again later (still loading, not eligible, blank…)
   - `read(el, id, env)`: `{url, width, height}` of the source (or `{blob, width, height}` when only the page can read the bytes), or `null`
   - `present(target, env)`: returns a presentation over the element. Reuse `SiblingView` with a painter (a host next to the
     element: right for anything whose picture is inside it) or `OverlayView` (a rectangle in the fixed layer).
   - optional: `selector` (to find the elements quickly), `discover` (for kinds without a selector), `sourceAttributes` /
     `contentAttributes` / `watchStyle` / `repaints` (when to look again), `tallStrips`, `ordered` (takes part in page numbering and
     prefetch), `pageBytes`, `prefetchCandidate`, `relatedElement`, `styleHint`, and `eligible(el, env)` when "near and big enough"
     must be measured on something other than the element itself (`tiled` measures the whole stack of strips).
2. Add the file to `src/background/content-files.js`, after the kinds that should win ties and before `content/sources.js`. The first
   kind whose `matches()` is true owns the element, so register specific kinds before general ones (`background` matches almost everything).
   A kind that refines another one can say so: `kinds.register(def, { before: 'image' })` puts it ahead of `image` in the lookup.
3. Add a unit test next to the ones in `tests/unit/content-modules.test.mjs` (the helper `loadContent()` runs the scripts in node
   with fake globals) and, if it needs real layout, a case in `e2e/`.

A minimal `<video poster>` kind is therefore: `selector: 'video[poster]'`, `matches` on the tag, `identify` from `el.poster`, `read` via
`env.probe.size(el.poster)`, `present` with `new SiblingView({ target, painter: painters.content, batch: env.stage.batch })` and
`sourceAttributes: ['poster']`.

## Site tweaks
`src/content/site-tweaks.js` is the only place with knowledge about how websites build their pages: the attributes that hold the real
URL of a lazy-loaded image (`data-src`, `data-original`, …), the patterns that mark a URL as a placeholder (`blank.gif`, `1x1`, …),
and `HOST_TWEAKS`, per-host additions (keys are host names and also apply to their sub-domains):

```js
const HOST_TWEAKS = { 'reader.example': { lazyAttributes: ['data-page'], placeholderPatterns: [/\/loading\//] } };
```
Entries only add to the defaults. The lists are short and explicit on purpose: nothing is guessed from other attributes.

## Permissions
- `activeTab` + `scripting`: inject into the page the user turned on; capture the visible tab on request.
- `storage`: session state (worker restarts), settings and per-site list (`storage.local`).
- `declarativeNetRequestWithHostAccess`: Referer for downloads of hotlink-protected images; block private addresses.
- `nativeMessaging`: start, stop and restart the engine through the host that `scripts/install.ps1` registers
  (`com.manga_lens.engine`, see docs/ARCHITECTURE.md). Chrome shows it as "communicate with cooperating native applications".
- `offscreen`: an offscreen document plays the short sound at the end of "Translate everything"; it has no other use.
- The manifest has a fixed `key`, so the extension id (and the native host's `allowed_origins`) does not depend on the
  folder it is loaded from.
- `host_permissions` `http://127.0.0.1/*`: the engine. `optional_host_permissions` `http(s)://*/*`: asked per site / image host
  when the user turns translation on, and removed from the options page.
- No `webNavigation`, no `tabs`, no `<all_urls>`, no content scripts declared in the manifest.

## How pages are shown
- `<img>` and CSS-background elements: a host `<div>` is inserted right after the element (or its `<picture>`) in the same parent,
  `position:absolute; pointer-events:none`, same z-index/transform/opacity/radius/object-fit, sized from the original's layout.
  The translated image sits in a **closed shadow root**: the page sees neither its URL nor its pixels, and the original element is
  never modified (no `src`/`style` rewriting, so nothing to restore). Page menus that paint later stay above it; clicks reach the image.
- Canvas, tall strips while tiles arrive, and screenshots: images in a fixed, closed-shadow-root layer that follows the element.
- Both implement one small interface (`setImage`, `setHidden`, `refresh`, `refreshSoon`, `remove`; see `present/layer.js`).
  All presentations are laid out together once per frame (`FrameBatch`): first every read, then every write, so many images do
  not cause layout thrashing.
- Layout shifts that move an image without scrolling or resizing the page (images loading above it, fonts, accordions) are noticed by
  `present/layout-watch.js`: a ResizeObserver on the element, its parent and its offset parent, plus an IntersectionObserver
  whose root is shrunk to the element's box, which fires when the element moves by a pixel. No polling.
- Blob URLs are only used inside those closed roots; works under strict page CSP because they are created by the isolated world.

## Test hooks and popup ids
`popup.html?tab=<id>` targets a tab other than the active one. Ids: `#toggle`, `#original` (both carry `data-active` = true|false;
their label says what they do, so they are not `aria-pressed` toggle buttons), `#engine-status` (`data-status` = off|loading|ready|error),
`#counter`, `#grant`, `#retry`, `#capture`, `#batch` (Translate everything / Stop) and `#batch-status` (its progress line),
`#engine-profile`, `#engine-start`, `#engine-stop`, `#target` (output language), `#update-box` and `#update` (shown when the files on
disk are newer than the loaded extension). Live regions (`role=status`) are only rewritten when their text changes.

## Output language
The setting `target` (`shared/settings.js`) is global. The service worker adds it to every request, so the page never
handles it; `content/main.js` only notices that it changed, drops every translation on the page and starts again.

## Messages after an update
Chrome keeps the messages it read when it loaded the extension, while the popup already runs the new files. `shared/i18n-dom.js`
therefore reads the locale file of the extension itself for keys Chrome does not know, and the popup offers a reload.

## Tests
- `node --test "tests/unit/*.test.mjs"` – pure logic and the background modules with fakes: scheduler, jobs, prefetch planner, tall-strip
  planning, kinds registry, translator orchestration, page runner fallback rules, wiring errors, site tweaks, tiles, cache, ordering,
  URL/host rules, download timeouts, permission patterns, settings, glossary, referer gate, DNR rules, manifest/locales.
- Browser tests live in `e2e/` (real headless Chrome, mock engine); see its README. `popup.test.mjs` covers the popup with a
  simulated native host, and runs in a Chrome of its own.

## Translate everything
`content/batch.js` runs it; every decision it makes is a pure function in `content/batch-plan.js`.
- **Mode:** two or more pages below the screen mean a scrolling reader; otherwise the reader is taken to show one page (or a spread) at a time.
- **Scrolling:** each page element's source (`prefetchCandidate`) goes to `PageJobs.batch()`, which submits them as priority-1 jobs in
  reading order. Batch jobs are not cancelled by the prefetch planner; `cancelBatch()` ends them.
- **Page by page:** wait until every eligible element on screen is translated (or failed), remember their keys, press the arrow key
  (`keydown`/`keyup` on the focused element, bubbling), and wait up to 6 s for the URL or the on-screen keys to change. The first turn
  checks the page number in the URL: if it went down, the reader is left-to-right and the other arrow is used. It stops when nothing
  changes, when the reader shows a page already seen (it went round), after 400 pages, or when the user stops it.
- **Done:** the content script sends `batchDone`; the worker opens `offscreen.html` (reason `AUDIO_PLAYBACK`), which synthesises the
  thump with Web Audio (`shared/sound.js`) and closes itself.

## Pages cut into strips
Some readers (cmoa.jp) draw each page as several images stacked with no gap. Translated one by one, a speech bubble crossing a cut is
read in halves. `kinds/tiled.js` recognises such a stack (2–8 images of the same natural width, aligned, touching, together no taller
than 2.4× their width; see `stitch-plan.js`), lets the first strip stand for the page, joins the strips on a canvas and shows the
translation over the whole stack in the fixed layer. Strips from another site that the page cannot read fall back to the
"translate what is visible" screenshot, like a tainted canvas.

## Known limits
- A public hostname that resolves to a private IP is not detected (DNS is invisible to extensions). Mitigation: on public pages only
  default ports are used (other ports only on the page's own origin), `http:` images only on `http:` pages, and the final URL after
  redirects is re-checked.
- **Cookies.** Downloads send cookies only to the page's own site (same registrable domain), with redirects refused while they are
  sent; a cookie-gated image server on another domain needs the per-site option "Send my cookies to this site's image servers".
- **Images are re-encoded.** The worker decodes every image with `createImageBitmap` and sends the engine a PNG
  (`background/reencode.js`), so the engine never parses formats chosen by a page. This costs some CPU in the browser.
- **Identifying elements** reads their size and source; on some readers that is enough to trigger their own lazy loading.
- **"Translate everything" runs in the top frame.** A reader inside a frame is translated with "translate what is visible".
- Session rules are global (a service-worker fetch has no tab). While a loopback site is activated only loopback is let through;
  other private ranges stay blocked for every tab.
- **The host element is a sibling of the image.** While an image is translated there is one extra element (`<div data-ml>`, closed
  shadow root) right after it (or after its `<picture>`). Page CSS that depends on sibling position can notice: `:last-child`,
  `:nth-child()`, `:nth-last-child()`, `:only-child` on the image's parent or its siblings, and `img + p` / `img ~ p` combinators
  (the host is between them). Alternatives were weighed and rejected because each loses what the sibling gives: a host appended to
  `<body>` or at the end of the parent no longer paints in the stacking context and z-order of the image (page menus and overlays that
  come later would end up *under* the translation), and one in `<body>` is not clipped or scrolled by a scrolling container the image
  lives in; top-layer/popover elements ignore the page's z-order entirely; the image itself cannot have children. The
  host is `display:none` while the original is shown, but it is still a node. If a site breaks because of this, turn translation off there.
- Canvas / in-progress tile overlays sit above the page and also cover page UI that overlaps the image.
- Engine priority is fixed per request: a prefetch already sent cannot be promoted, only joined or cancelled.
- Capture needs the `activeTab` grant and is allowed only once, within 15 s of the popup button.
- Permission patterns: `*.domain` only for registrable, non-shared domains (list in `shared/patterns.js`), at most 6 per prompt.
