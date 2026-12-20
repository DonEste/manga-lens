// The elements being translated: one record per element ("target": {el, kind, key, pageKey, phase, entry, view,
// progress, message}). phase: 'working' | 'waiting' (for the engine) | 'ready' | 'error'. Shared, read-mostly: the
// translator changes it, the prefetcher and the status reporter read it.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  class TargetBook {
    #map = new Map();

    get(el) { return this.#map.get(el); }

    has(el) { return this.#map.has(el); }

    set(el, target) { this.#map.set(el, target); return target; }

    delete(el) { return this.#map.delete(el); }

    clear() { this.#map.clear(); }

    values() { return this.#map.values(); }

    keys() { return this.#map.keys(); }

    entries() { return this.#map.entries(); }

    isCurrent(target) { return this.#map.get(target.el) === target; }

    hasWaiting() { return [...this.#map.values()].some((tg) => tg.phase === 'waiting'); }

    counts() {
      let translated = 0, working = 0, errors = 0, waiting = 0;
      for (const tg of this.#map.values()) {
        if (tg.phase === 'ready') translated++;
        else if (tg.phase === 'error') errors++;
        else { working++; if (tg.phase === 'waiting') waiting++; }
      }
      return { translated, working, errors, waiting };
    }
  }

  provide('targets.js', { TargetBook });
})(globalThis);
