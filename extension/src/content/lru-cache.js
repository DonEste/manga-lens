// In-memory cache of translated pages, bounded by entry count AND bytes. Blob URLs are revoked on eviction,
// but only once nobody holds the entry. Whoever displays or is about to display an entry holds it (retain/release);
// put(..., {retain:true}) returns it already held, so that it cannot be evicted before its owner gets it.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  class PageCache {
    /** @param {{maxEntries:number, maxBytes:number}} limits  @param {(entry:object)=>void} dispose */
    constructor(limits, dispose) {
      this.maxEntries = limits.maxEntries;
      this.maxBytes = limits.maxBytes;
      this.dispose = dispose;
      this.map = new Map();   // insertion order = least recently used first
      this.bytes = 0;
    }

    get size() { return this.map.size; }

    get(key) {
      const e = this.map.get(key);
      if (e) { this.map.delete(key); this.map.set(key, e); }
      return e;
    }

    has(key) { return this.map.has(key); }

    /** Stores `data` ({url, bytes, width, height…}) under `key` and returns the entry (held once if `retain`). */
    put(key, data, { retain = false } = {}) {
      const old = this.map.get(key);
      if (old) this.#evict(key, old);
      const e = { key, uses: retain ? 1 : 0, evicted: false, bytes: 0, ...data };
      this.map.set(key, e);
      this.bytes += e.bytes;
      while (this.map.size > 1 && (this.map.size > this.maxEntries || this.bytes > this.maxBytes)) {
        const [k, v] = this.map.entries().next().value;
        this.#evict(k, v);
      }
      return e;
    }

    retain(e) { e.uses++; return e; }

    release(e) {
      e.uses = Math.max(0, e.uses - 1);
      if (e.evicted && e.uses === 0) this.dispose(e);
    }

    /** Drops one entry (its blob is revoked once nobody displays it). */
    delete(key) {
      const e = this.map.get(key);
      if (e) this.#evict(key, e);
    }

    clear() {
      for (const [k, v] of [...this.map]) this.#evict(k, v);
    }

    #evict(key, e) {
      this.map.delete(key);
      this.bytes -= e.bytes;
      e.evicted = true;
      if (e.uses === 0) this.dispose(e);
    }
  }

  provide('lru-cache.js', { PageCache });
})(globalThis);
