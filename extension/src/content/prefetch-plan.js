// Which pages to translate ahead of the reader (pure: every fact about the page is passed in, nothing is read from it).
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  /**
   * @param {object} p
   * @param {number} p.count                          how many pages to prefetch
   * @param {{el:Element, key:string}} p.current      the translated page the reader is looking at
   * @param {Element[]} p.elements                    page elements in document order
   * @param {(el:Element)=>boolean} p.hasTarget       already translated / being translated
   * @param {(el:Element)=>boolean} p.isNear          close to the viewport (the visible path handles those)
   * @param {(el:Element)=>string|null} p.candidate   URL worth prefetching for an element, or null
   * @param {string[]} p.preloaded                    URLs the page preloaded by itself (single-image readers)
   * @param {{after:Function}} p.order                ReadingOrder
   * @param {(a:string,b:string)=>boolean} p.sameSite
   * @returns {{url:string, el:Element|null}[]} in the order they should run
   */
  function planPrefetch({ count, current, elements, hasTarget, isNear, candidate, preloaded, order, sameSite }) {
    const wanted = [];
    const at = elements.indexOf(current.el);
    let slots = count, following = 0;
    for (let j = at + 1; at >= 0 && j < elements.length && slots > 0; j++) {
      following++;
      slots--;
      const el = elements[j];
      if (hasTarget(el) || isNear(el)) continue;
      const url = candidate(el);
      if (url) wanted.push({ url, el });
    }
    if (following === 0) {                                  // single-image reader: what the page preloaded
      const pool = preloaded.filter((u) => sameSite(u, current.key));
      for (const url of order.after(current.key, count, pool)) wanted.push({ url, el: null });
    }
    return wanted;
  }

  provide('prefetch-plan.js', { planPrefetch });
})(globalThis);
