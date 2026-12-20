// Planning for very tall strips (pure, no DOM): what to analyse, in which order to translate the tiles, and where each
// translated tile lands in the stitched image. The pixel work lives in tall-strip.js.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use } = ML;
  const { planTiles, tileOrder } = use('tall-plan.js', 'planTiles', 'tileOrder');

  const PROBE_MAX_WIDTH = 256;       // blank rows are found on a narrow, possibly squeezed copy of the strip
  const PROBE_MAX_HEIGHT = 60000;

  /** Size of the copy on which blank rows are measured. */
  const probeSize = (width, height) => ({ width: Math.min(width, PROBE_MAX_WIDTH), height: Math.min(height, PROBE_MAX_HEIGHT) });

  /** One blank-row value per row of the full image, from the values measured on the (shorter) probe. */
  function stretchRanges(ranges, probeHeight, height) {
    if (probeHeight === height) return ranges;
    return Uint8Array.from({ length: height }, (_, y) => ranges[Math.floor(y * probeHeight / height)]);
  }

  /** Tiles of a strip from the row ranges measured on its probe. */
  function planStrip(width, height, probeRanges, probeHeight) {
    return planTiles(width, height, stretchRanges(probeRanges, probeHeight, height));
  }

  /** Index of the tile to translate next: of those still `remaining`, the one nearest to `focusY`. */
  const nextTile = (tiles, remaining, focusY) => tileOrder(tiles.filter((t) => remaining.has(t.index)), focusY)[0];

  /**
   * drawImage() arguments that copy the shown part of a translated tile (which may be scaled and has overlap rows on
   * both sides) into the stitched image: {sy, sw, sh, dy, dw, dh}; the source and destination x are 0.
   */
  function stitchPlacement(tile, width, outWidth, outHeight) {
    const sy = outHeight / (tile.bottom - tile.top), sx = outWidth / width;
    const shown = tile.cutBottom - tile.cutTop;
    return { sy: (tile.cutTop - tile.top) * sy, sw: width * sx, sh: shown * sy, dy: tile.cutTop, dw: width, dh: shown };
  }

  provide('tall-plan.js', { probeSize, stretchRanges, planStrip, nextTile, stitchPlacement });
})(globalThis);
