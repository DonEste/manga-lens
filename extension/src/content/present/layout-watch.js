// Notices when an element moves or changes size without the page scrolling or resizing: images loading above it, fonts,
// accordions, a framework re-rendering. No polling. Two cheap browser mechanisms are combined:
//  - ResizeObserver on the element, its parent and its offset parent (anything that changes their size);
//  - an IntersectionObserver whose root is shrunk to the element's own box ("move observer"): it fires as soon as the
//    element is no longer exactly inside it, i.e. when it has moved by a pixel. It is re-armed after every layout.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  class LayoutWatch {
    #el = null;
    #onShift;
    #resize = null;
    #move = null;
    #armedAt = '';

    /** @param {() => void} onShift called when the element probably moved or was resized */
    constructor(onShift) {
      this.#onShift = onShift;
    }

    observe(el) {
      this.disconnect();
      this.#el = el;
      this.#resize = new ResizeObserver(() => this.#onShift());
      for (const node of new Set([el, el.parentElement, el.offsetParent])) if (node) this.#resize.observe(node);
      this.rearm();
    }

    /** Call after the element was laid out again: the move observer must watch its new position. */
    rearm(threshold = 1) {
      const el = this.#el;
      if (!el) return;
      const r = el.getBoundingClientRect();
      const at = `${r.left},${r.top},${r.width},${r.height},${threshold}`;
      if (this.#move && at === this.#armedAt) return;
      this.#move?.disconnect();
      this.#move = null;
      this.#armedAt = at;
      // Out of the viewport or empty: nothing to watch. The page-level observers re-check it when it comes near.
      if (!r.width || !r.height || r.bottom <= 0 || r.top >= innerHeight || r.right <= 0 || r.left >= innerWidth) return;
      const html = document.documentElement;
      const margin = [r.top, html.clientWidth - r.right, html.clientHeight - r.bottom, r.left].map((v) => `${-Math.floor(v)}px`).join(' ');
      let first = true;
      this.#move = new IntersectionObserver((entries) => {
        const ratio = entries[0].intersectionRatio;
        if (ratio === threshold) { first = false; return; }
        if (!first) { this.#onShift(); return; }
        first = false;
        if (ratio > 0) this.rearm(ratio);                        // rounding left it not exactly 1: use this as the reference
      }, { root: document, rootMargin: margin, threshold });
      this.#move.observe(el);
    }

    disconnect() {
      this.#resize?.disconnect();
      this.#move?.disconnect();
      this.#resize = this.#move = this.#el = null;
      this.#armedAt = '';
    }
  }

  provide('present/layout-watch.js', { LayoutWatch });
})(globalThis);
