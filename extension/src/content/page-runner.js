// How one page gets translated: ask the service worker (which downloads and talks to the engine), recover when the
// worker went to sleep or could not fetch the image, and keep the result in the page cache. Tall strips are handed to
// tall-strip.js, which uses this class for its requests.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use, requireDeps } = ML;
  const { LIMITS, pageCanRead, canvasToBlob, bitmapWidth, abortError, runTallStrip } =
    use('page-runner.js', 'LIMITS', 'pageCanRead', 'canvasToBlob', 'bitmapWidth', 'abortError', 'runTallStrip');

  // Errors after which the content script may fetch the image itself (only if pageCanRead() allows it).
  const FALLBACK_CODES = new Set(['noPermission', 'download', 'badUrl']);   // badUrl = blob:/data: (the worker cannot fetch those)

  class PageRunner {
    /**
     * @param {object} o
     * @param {object} o.bus                    messaging with the service worker (content/bus.js)
     * @param {PageCache} o.cache
     * @param {KindRegistry} o.kinds
     * @param {() => boolean} o.isActive        false once the page was switched off: nothing may be left behind
     * @param {{href:string, origin:string}} [o.here]
     */
    constructor(o) {
      requireDeps('PageRunner', o, ['bus', 'cache', 'kinds', 'isActive']);
      Object.assign(this, { bus: o.bus, cache: o.cache, kinds: o.kinds, isActive: o.isActive, here: o.here ?? location });
    }

    /** Translates the page of `spec` (see PageJobs). Resolves to a cache entry that the caller holds (cache.release it). */
    run(job, spec) {
      return spec.tall ? runTallStrip(job, spec, this.#tallIo()) : this.#whole(job, spec);
    }

    #tallIo() {
      return {
        ask: (job, spec, mode, extra) => this.ask(job, spec, mode, extra),
        store: (key, blob) => this.store(key, blob),
        fetchSource: (job, spec) => this.#source(job, spec),
        discard: (entries) => { for (const e of entries) { this.cache.delete(e.key); this.cache.release(e); } },
      };
    }

    ask(job, spec, mode, extra = {}) {
      const request = { mode, page: (spec.page ?? 0) * 100 + (extra.tile ?? 0), priority: job.priority, order: job.order, ...extra };
      return this.#retryOnce(() => this.bus.job(request, job.signal));
    }

    /** The service worker may go to sleep in the middle of a job: ask again once. */
    async #retryOnce(fn) {
      try { return await fn(); } catch (e) {
        if (e.code === 'interrupted') return fn();
        throw e;
      }
    }

    /** Keeps the translated image under `key`, held for the caller (put(..., {retain})): it cannot be evicted before then. */
    async store(key, blob) {
      const width = await bitmapWidth(blob);
      if (!this.isActive()) throw abortError();                 // stopped while decoding: nothing may be left behind
      return this.cache.put(key, { url: URL.createObjectURL(blob), bytes: blob.size, width }, { retain: true });
    }

    async #whole(job, spec) {
      let out;
      try {
        out = await this.ask(job, spec, spec.mode, { url: spec.url, blob: spec.blob });
      } catch (err) {
        if (spec.mode !== 'url' || !this.#mayFetchHere(err, spec)) throw err;
        const bytes = await this.#pageBytes(spec);
        if (!bytes) throw err;
        out = await this.ask(job, spec, 'bytes', { blob: bytes });
      }
      return this.store(spec.pageKey, out);
    }

    /** The original of a tall strip: from the service worker, else from the page itself. */
    async #source(job, spec) {
      try { return await this.ask(job, spec, 'source', { url: spec.url }); } catch (err) {
        if (!this.#mayFetchHere(err, spec)) throw err;
        const bytes = await this.#pageBytes(spec);
        if (!bytes) throw err;
        return bytes;
      }
    }

    #mayFetchHere(err, spec) { return FALLBACK_CODES.has(err.code) && pageCanRead(spec.url, this.here); }

    async #pageBytes(spec) {
      try {
        const r = await fetch(spec.url, { credentials: 'include', redirect: 'error' });   // a redirect could lead to a private address
        if (r.ok) { const b = await r.blob(); if (b.size > 0 && b.size <= LIMITS.MAX_FILE) return b; }
      } catch { /* try what the element itself can give */ }
      return (spec.el && (await this.kinds.of(spec.el)?.pageBytes?.(spec.el))) || null;
    }
  }

  provide('page-runner.js', { PageRunner });
})(globalThis);
