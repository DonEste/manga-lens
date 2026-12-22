// Pure image geometry: cutting very tall strips into overlapping tiles at blank rows, laying the translated
// tiles back without seams, and cheap pixel fingerprints. No DOM access, so it is unit-tested in node.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  const TALL_RATIO = 2.5;
  const TALL_MIN_HEIGHT = 4000;
  const BLANK_MAX = 6;   // max (brightest - darkest) of a row to call it blank

  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

  /** Webtoon-style strip that should be cut: taller than 2.5x its width and than 4000 px. */
  function isTall(width, height) {
    return height > TALL_RATIO * width && height > TALL_MIN_HEIGHT;
  }

  /** Per-row (max - min) luminance of RGBA pixels. Rows with a small value are blank. */
  function rowRanges(rgba, width, height) {
    const out = new Uint8Array(height);
    for (let y = 0; y < height; y++) {
      let lo = 255, hi = 0;
      for (let x = 0, i = y * width * 4; x < width; x++, i += 4) {
        const l = (rgba[i] * 77 + rgba[i + 1] * 150 + rgba[i + 2] * 29) >> 8;
        if (l < lo) lo = l;
        if (l > hi) hi = l;
      }
      out[y] = hi - lo;
    }
    return out;
  }

  /** Blank row nearest to `target` within +-`window`; `target` itself when there is none. */
  function snapCut(target, window, ranges) {
    if (!ranges) return target;
    let best = -1, bestDist = Infinity;
    const lo = Math.max(1, target - window), hi = Math.min(ranges.length - 1, target + window);
    for (let y = lo; y <= hi; y++) {
      if (ranges[y] <= BLANK_MAX && Math.abs(y - target) < bestDist) { best = y; bestDist = Math.abs(y - target); }
    }
    return best < 0 ? target : best;
  }

  /**
   * Tiles for a tall image. Tile k shows the region [cutTop, cutBottom] and is translated with `overlap` extra rows
   * on each side, so text near a cut that is not on a blank row still has its context.
   * @param {Uint8Array} [ranges] output of rowRanges for the whole image (optional)
   * @returns {{index:number, top:number, bottom:number, cutTop:number, cutBottom:number}[]}
   */
  function planTiles(width, height, ranges) {
    const tileHeight = clamp(Math.round(width * 1.6), 1000, 3000);
    const overlap = clamp(Math.round(width * 0.15), 80, 400);
    const window = Math.round(tileHeight * 0.25);
    const cuts = [0];
    while (height - cuts[cuts.length - 1] > tileHeight * 1.4) {
      const target = cuts[cuts.length - 1] + tileHeight;
      cuts.push(Math.max(cuts[cuts.length - 1] + 1, snapCut(target, window, ranges)));
    }
    cuts.push(height);
    return cuts.slice(0, -1).map((cutTop, index) => ({
      index,
      top: Math.max(0, cutTop - overlap),
      bottom: Math.min(height, cuts[index + 1] + overlap),
      cutTop,
      cutBottom: cuts[index + 1],
    }));
  }

  /** Tile indexes in the order they should be translated: nearest to `focusY` (natural px) first. */
  function tileOrder(tiles, focusY) {
    const dist = (t) => (focusY < t.cutTop ? t.cutTop - focusY : focusY > t.cutBottom ? focusY - t.cutBottom : 0);
    const byIndex = new Map(tiles.map((t) => [t.index, t]));
    return [...byIndex.keys()].sort((a, b) => dist(byIndex.get(a)) - dist(byIndex.get(b)) || a - b);
  }

  /**
   * Where each translated tile goes on screen. Boundaries are rounded once and shared by neighbours, so slices
   * touch exactly (no seam, no overlap). Offsets are relative to the slice box.
   * @returns {{index:number, boxTop:number, boxHeight:number, imgTop:number, imgHeight:number}[]}
   */
  function layoutSlices(tiles, naturalHeight, shownHeight) {
    const s = shownHeight / naturalHeight;
    const px = (y) => Math.round(y * s);
    return tiles.map((t) => {
      const boxTop = px(t.cutTop);
      return {
        index: t.index,
        boxTop,
        boxHeight: px(t.cutBottom) - boxTop,
        imgTop: px(t.top) - boxTop,
        imgHeight: px(t.bottom) - px(t.top),
      };
    });
  }

  /** FNV-1a 32-bit over bytes; used for canvas fingerprints and cache keys. */
  function fnv1a(bytes) {
    let h = 0x811c9dc5;
    for (let i = 0; i < bytes.length; i++) {
      h ^= bytes[i];
      h = Math.imul(h, 0x01000193) >>> 0;
    }
    return h.toString(16).padStart(8, '0');
  }

  provide('tiles.js', { isTall, TALL_RATIO, rowRanges, snapCut, planTiles, tileOrder, layoutSlices, fnv1a, BLANK_MAX });
})(globalThis);
