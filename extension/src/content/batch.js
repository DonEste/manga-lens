// "Translate everything" (popup button). Two ways, chosen from the page (batch-plan.js):
//   scroll: every page of the document is queued in reading order, behind what is on screen; nothing moves.
//   paged:  what the reader shows is translated as usual; when it is ready the arrow key turns the page; repeat until
//           the reader shows nothing new. Translations stay in the engine's cache, so reading again is instant.
// At the end the service worker plays a short sound.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use, requireDeps } = ML;
  const { KEYS, opposite, wentBack, chooseMode, pageChanged, nothingNew, inViewport, NOT_READY } =
    use('batch.js', 'KEYS', 'opposite', 'wentBack', 'chooseMode', 'pageChanged', 'nothingNew', 'inViewport', 'NOT_READY');

  const MAX_PAGES = 400;
  const TURN_WAIT_MS = 6000;        // a reader that has not changed by then is at its last page
  const SETTLE_MS = 700;            // after a change: let the reader finish swapping pictures
  const LOADING_GRACE_MS = 4000;    // a picture still loading after this is not waited for
  const PAGE_TIMEOUT_MS = 180_000;  // one page (the engine may also be loading its models: see WAITING_TIMEOUT_MS)
  const WAITING_TIMEOUT_MS = 300_000;
  const POLL_MS = 250;

  class BatchRunner {
    /**
     * @param {object} o
     * @param {Sources} o.sources
     * @param {KindRegistry} o.kinds
     * @param {object} o.env
     * @param {TargetBook} o.targets
     * @param {PageJobs} o.jobs
     * @param {ReadingOrder} o.order
     * @param {() => boolean} o.isActive
     * @param {(progress:object) => void} o.onProgress
     * @param {(summary:object) => void} o.onDone
     * @param {object} [o.page]   {url(), keyTarget(), sleep(ms), now()}: the browser by default (tests replace it)
     */
    constructor(o) {
      requireDeps('BatchRunner', o, ['sources', 'kinds', 'env', 'targets', 'jobs', 'order', 'isActive', 'onProgress', 'onDone']);
      Object.assign(this, o);
      this.page = o.page ?? {
        url: () => location.href,
        keyTarget: () => document.activeElement && document.activeElement !== document.documentElement ? document.activeElement : document.body,
        sleep: (ms) => new Promise((ok) => setTimeout(ok, ms)),
        now: () => Date.now(),
      };
      this.running = false;
      this.stopping = false;
      this.state = null;
    }

    /** Starts unless running. Resolves with the summary when finished or stopped. */
    async start() {
      if (this.running) return null;
      this.running = true;
      this.stopping = false;
      this.state = { mode: chooseMode({ below: this.#pagesBelow().length }), pages: 0, total: 0, errors: 0 };
      this.#report();
      let summary;
      try {
        if (this.state.mode === 'scroll') await this.#scroll(); else await this.#paged();
      } finally {
        this.running = false;
        summary = { ...this.state, stopped: this.stopping || !this.isActive() };
        this.jobs.cancelBatch();
        this.#report();
      }
      if (!summary.stopped) this.onDone(summary);
      return summary;
    }

    stop() { this.stopping = true; this.jobs.cancelBatch(); }

    progress() { return this.state && { running: this.running, ...this.state }; }

    #alive() { return this.running && !this.stopping && this.isActive(); }

    #report() { this.onProgress(this.progress()); }

    // ---------------------------------------------------------------- scroll
    #pagesBelow() {
      return this.sources.orderedElements().filter((el) => {
        const r = el.getBoundingClientRect();
        return r.top >= innerHeight && r.width >= this.env.settings.minSize && r.height >= this.env.settings.minSize;
      });
    }

    async #scroll() {
      const elements = this.sources.orderedElements();
      const specs = [];
      for (const el of elements) {
        const url = this.kinds.of(el)?.prefetchCandidate?.(el, this.env);
        if (!url) continue;
        specs.push({ pageKey: `u:${url}`, tall: false, url, el, mode: 'url', progress: null, page: this.order.assignInDocument(url, el, elements) });
      }
      this.state.total = specs.length;
      this.#report();
      const waits = this.jobs.batch(specs);
      for (const w of waits) {
        if (!this.#alive()) return;
        const ok = await w;
        if (!this.#alive()) return;
        if (ok) this.state.pages++; else this.state.errors++;
        this.#report();
      }
    }

    // ---------------------------------------------------------------- paged
    /** What is on screen: the identity of each page picture, and whether some are still loading. */
    #onScreen() {
      const shown = [];
      let loading = 0;
      for (const el of this.sources.orderedElements()) {
        const kind = this.kinds.of(el);
        if (!kind || !(kind.eligible ? kind.eligible(el, this.env) : this.env.eligible(el))) continue;
        if (!inViewport(el.getBoundingClientRect())) continue;
        const id = kind.identify(el, this.env);
        if (id === NOT_READY) loading++;
        else if (id) shown.push({ el, key: id.key });
      }
      return { url: this.page.url(), keys: shown.map((s) => s.key), shown, loading };
    }

    /** Waits until every page picture on screen is translated (or failed). Returns the screen, or null if stopped. */
    async #settle() {
      const start = this.page.now();
      for (;;) {
        if (!this.#alive()) return null;
        const screen = this.#onScreen();
        const elapsed = this.page.now() - start;
        const states = screen.shown.map(({ el, key }) => { const tg = this.targets.get(el); return tg && tg.key === key ? tg.phase : 'new'; });
        const waiting = states.includes('waiting');
        const done = screen.shown.length > 0 && states.every((p) => p === 'ready' || p === 'error') && (screen.loading === 0 || elapsed > LOADING_GRACE_MS);
        if (done) {
          this.state.errors += states.filter((p) => p === 'error').length;
          return screen;
        }
        if (elapsed > (waiting ? WAITING_TIMEOUT_MS : PAGE_TIMEOUT_MS)) return screen;      // give up on this page, keep going
        if (screen.shown.length === 0 && screen.loading === 0 && elapsed > LOADING_GRACE_MS) return screen;
        await this.page.sleep(POLL_MS);
      }
    }

    #press(dir) {
      const k = KEYS[dir];
      const target = this.page.keyTarget();
      for (const type of ['keydown', 'keyup']) {
        target.dispatchEvent(new KeyboardEvent(type, { key: k.key, code: k.code, keyCode: k.keyCode, which: k.keyCode, bubbles: true, cancelable: true, composed: true }));
      }
    }

    /** Presses the arrow and waits for the reader to show something else: the new screen, or null if nothing changed. */
    async #turn(dir, before) {
      this.#press(dir);
      const start = this.page.now();
      while (this.page.now() - start < TURN_WAIT_MS) {
        await this.page.sleep(POLL_MS);
        if (!this.#alive()) return null;
        const now = this.#onScreen();
        if (pageChanged(before, now) || before.url !== now.url) {
          await this.page.sleep(SETTLE_MS);
          return this.#onScreen();
        }
      }
      return null;
    }

    async #paged() {
      const seen = new Set();
      let dir = 'left';
      for (let i = 0; i < MAX_PAGES; i++) {
        const screen = await this.#settle();
        if (!screen) return;
        for (const k of screen.keys) seen.add(k);
        this.state.pages = seen.size;
        this.#report();
        let next = await this.#turn(dir, screen);
        if (i === 0 && next && wentBack(screen.url, next.url)) {
          // This reader goes forward with the other arrow: back to where we started, then one page forward.
          dir = opposite(dir);
          next = await this.#turn(dir, next);
          next = next && await this.#turn(dir, next);
        }
        if (!next || nothingNew(next.keys, seen)) return;
      }
    }
  }

  provide('batch.js', { BatchRunner, MAX_PAGES });
})(globalThis);
