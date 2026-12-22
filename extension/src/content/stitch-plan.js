// Pages that the reader cuts into horizontal strips (each strip a separate <img>, stacked with no gap). Deciding whether
// a set of images is such a page is pure, so it is unit-tested; kinds/tiled.js does the DOM work.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  const MIN_TILES = 2;
  const MAX_TILES = 8;
  const MAX_ASPECT = 2.4;      // height / width of the whole page: taller is a long strip, handled elsewhere
  const SLACK_PX = 3;          // layout rounding between strips

  /**
   * Layout only (works before the images load): order of the boxes from top to bottom if they are stacked like the strips
   * of one page (same column, touching, together no taller than a page), else null.
   * @param {{left:number, top:number, width:number, height:number}[]} rects
   * @returns {number[]|null}
   */
  function layoutOrder(rects) {
    if (!Array.isArray(rects) || rects.length < MIN_TILES || rects.length > MAX_TILES) return null;
    if (rects.some((r) => !(r.width > 0 && r.height > 0))) return null;
    const order = rects.map((_, i) => i).sort((a, b) => rects[a].top - rects[b].top);
    const first = rects[order[0]];
    let bottom = first.top;
    for (const i of order) {
      const r = rects[i];
      if (Math.abs(r.left - first.left) > SLACK_PX || Math.abs(r.width - first.width) > SLACK_PX) return null;
      if (Math.abs(r.top - bottom) > SLACK_PX) return null;            // no gap, no overlap
      bottom = r.top + r.height;
    }
    return (bottom - first.top) / first.width <= MAX_ASPECT ? order : null;
  }

  /**
   * Order of the strips from top to bottom, or null if they are not one page cut into strips (layout and natural sizes).
   * @param {{left:number, top:number, width:number, height:number, nw:number, nh:number}[]} items
   *   layout rectangle (CSS px) and natural size of each image, in any order
   * @returns {number[]|null}
   */
  function stackOrder(items) {
    const order = layoutOrder(items);
    if (!order || items.some((it) => !(it.nw > 0 && it.nh > 0))) return null;
    const nw = items[order[0]].nw;
    if (items.some((it) => Math.abs(it.nw - nw) > 1)) return null;     // strips of one page share its width
    const naturalHeight = items.reduce((h, it) => h + it.nh, 0);
    return naturalHeight / nw <= MAX_ASPECT ? order : null;
  }

  /** Bounding rectangle of several DOMRect-like rectangles. */
  function unionRect(rects) {
    const left = Math.min(...rects.map((r) => r.left)), top = Math.min(...rects.map((r) => r.top));
    const right = Math.max(...rects.map((r) => r.left + r.width)), bottom = Math.max(...rects.map((r) => r.top + r.height));
    return { left, top, right, bottom, width: right - left, height: bottom - top, x: left, y: top };
  }

  provide('stitch-plan.js', { layoutOrder, stackOrder, unionRect, MAX_TILES });
})(globalThis);
