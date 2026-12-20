// What the content script needs to know about the user's settings (prefetch, minimum size), plus the fixed limits of
// the page pipeline. Settings are read-only for everyone except the entry point, which calls update().
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  const LIMITS = Object.freeze({
    MIN_NATURAL: 400,                 // an image smaller than this (px, longest side) is not a manga page
    MAX_FILE: 30 * 1024 * 1024,       // largest image the content script reads itself
  });

  class PageSettings {
    #values;
    #listeners = [];

    constructor(initial = { prefetch: 2, minSize: 300 }) {
      this.#values = Object.freeze({ prefetch: initial.prefetch, minSize: initial.minSize });
    }

    get prefetch() { return this.#values.prefetch; }

    get minSize() { return this.#values.minSize; }

    /** Applies the numeric fields of `patch` and tells the listeners (even if nothing changed: they are cheap). */
    update(patch) {
      if (!patch) return;
      const pick = (key) => (Number.isFinite(patch[key]) ? patch[key] : this.#values[key]);
      this.#values = Object.freeze({ prefetch: pick('prefetch'), minSize: pick('minSize') });
      for (const fn of this.#listeners) fn(this);
    }

    onChange(fn) { this.#listeners.push(fn); }
  }

  provide('page-settings.js', { PageSettings, LIMITS });
})(globalThis);
