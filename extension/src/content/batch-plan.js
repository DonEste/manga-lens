// "Translate everything": the pure decisions (which mode, did the page change, which way is forward). batch.js runs them.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  // Japanese readers turn to the next page with the left arrow; batch.js switches if the page number goes down.
  const KEYS = Object.freeze({
    left: Object.freeze({ key: 'ArrowLeft', code: 'ArrowLeft', keyCode: 37 }),
    right: Object.freeze({ key: 'ArrowRight', code: 'ArrowRight', keyCode: 39 }),
  });
  const opposite = (dir) => (dir === 'left' ? 'right' : 'left');

  /** The page number a reader keeps in its URL (last number of the fragment, else of the path and query), or null. */
  function pageNumber(url) {
    let u;
    try { u = new URL(url); } catch { return null; }
    const last = (s) => { const m = s.match(/\d+(?!.*\d)/); return m ? Number(m[0]) : null; };
    return last(decodeURIComponent(u.hash)) ?? last(decodeURIComponent(u.pathname + u.search));
  }

  /** True when the URL says the reader went back a page (both URLs have a page number and it went down). */
  function wentBack(beforeUrl, afterUrl) {
    const a = pageNumber(beforeUrl), b = pageNumber(afterUrl);
    return a !== null && b !== null && b < a;
  }

  /**
   * 'scroll' when the pages are one under another (at least two more below the screen): every one is translated in
   * order without moving. 'paged' otherwise: translate what is shown, press the arrow key, repeat.
   * @param {{below:number}} facts  pages below the bottom of the screen, big enough to be pages
   */
  const chooseMode = ({ below }) => (below >= 2 ? 'scroll' : 'paged');

  /** Did the reader show something else? (another URL, or other pictures on screen) */
  function pageChanged(before, after) {
    if (after.keys.length === 0) return false;
    if (before.url !== after.url) return true;
    if (before.keys.length !== after.keys.length) return true;
    const old = new Set(before.keys);
    return after.keys.some((k) => !old.has(k));
  }

  /** Every picture on screen was translated already: the reader went back or round to the start. */
  const nothingNew = (keys, seen) => keys.length > 0 && keys.every((k) => seen.has(k));

  provide('batch-plan.js', { KEYS, opposite, pageNumber, wentBack, chooseMode, pageChanged, nothingNew });
})(globalThis);
