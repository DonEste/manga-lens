// Stable reading order of pages. The engine uses the page number of the session to pick the previous pages as
// context, so a page must keep its number across reloads of the same strip and across single-image readers
// (which swap the src of ONE <img>).
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  /** Last integer of the file name ("/img/012.jpg" -> 12), or null. */
  function pageHint(url) {
    let path;
    try { path = new URL(url).pathname; } catch { return null; }
    const name = decodeURIComponent(path.split('/').pop() || '').replace(/\.[a-z0-9]{2,5}$/i, '');
    const m = /(\d{1,5})(?!.*\d)/.exec(name);
    return m ? Number(m[1]) : null;
  }

  /** The URL without its volatile parts (query, hash), to recognise the same page. */
  function pageIdentity(url) {
    try { const u = new URL(url); return u.origin + u.pathname; } catch { return String(url); }
  }

  class ReadingOrder {
    constructor() {
      this.numbers = new Map();   // identity -> page number (sticky)
      this.urls = [];             // identities in first-seen order
      this.hints = new Map();
    }

    /**
     * Page number for a URL. Strips pass `domIndex` (position in the document); single-image readers get the
     * number found in the file name, or else the order in which URLs were first seen.
     */
    assign(url, domIndex) {
      const id = pageIdentity(url);
      if (this.numbers.has(id)) return this.numbers.get(id);
      this.urls.push(id);
      const hint = pageHint(url);
      if (hint != null) this.hints.set(id, hint);
      const n = Number.isInteger(domIndex) && domIndex >= 0 ? domIndex : hint != null ? hint : this.urls.length - 1;
      this.numbers.set(id, Math.min(n, 9999));
      return this.numbers.get(id);
    }

    /** Like assign(), using the position of `el` among `elements` (document order) when there are at least two. */
    assignInDocument(url, el, elements) {
      const i = el ? elements.indexOf(el) : -1;
      return this.assign(url, elements.length >= 2 && i >= 0 ? i : undefined);
    }

    /** Registers a URL seen but not displayed (e.g. preloaded by the page) without assigning DOM position. */
    note(url) { this.assign(url); }

    /** The `n` known URLs that come after `url`, nearest first (by file-name number, else first-seen order). */
    after(url, n, candidates) {
      const cur = pageIdentity(url);
      const byId = new Map();
      for (const c of candidates) { const id = pageIdentity(c); if (id !== cur && !byId.has(id)) byId.set(id, c); }
      const pool = [...byId.keys()];
      const curHint = this.hints.get(cur) ?? pageHint(url);
      const useHints = curHint != null && pool.every((id) => (this.hints.get(id) ?? pageHint(id)) != null);
      const hint = (id) => this.hints.get(id) ?? pageHint(id);
      let next;
      if (useHints) next = pool.filter((id) => hint(id) > curHint).sort((a, b) => hint(a) - hint(b));
      else {
        const pos = this.urls.indexOf(cur);
        const at = (id) => this.urls.indexOf(id);
        next = pool.filter((id) => at(id) > pos).sort((a, b) => at(a) - at(b));
      }
      return next.slice(0, n).map((id) => byId.get(id));
    }
  }

  provide('reading-order.js', { ReadingOrder, pageHint, pageIdentity });
})(globalThis);
