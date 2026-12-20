// Translating a very tall strip (webtoon): the image is cut at blank rows into overlapping tiles, each tile is sent as a
// separate page (nearest to the reader's screen first), finished tiles are reported so they can be shown at once, and
// the translated tiles are stitched back into one image. The planning is pure (tall-plan.js); this file does the pixels.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use } = ML;
  const { rowRanges, probeSize, planStrip, nextTile, stitchPlacement, abortError } =
    use('tall-strip.js', 'rowRanges', 'probeSize', 'planStrip', 'nextTile', 'stitchPlacement', 'abortError');

  /** Measures the blank rows on a small copy of the strip and returns the tiles. */
  function planFromBitmap(bmp) {
    const { width, height } = bmp;
    const size = probeSize(width, height);
    const probe = new OffscreenCanvas(size.width, size.height);
    const g = probe.getContext('2d', { willReadFrequently: true });
    g.drawImage(bmp, 0, 0, size.width, size.height);
    const ranges = rowRanges(g.getImageData(0, 0, size.width, size.height).data, size.width, size.height);
    return planStrip(width, height, ranges, size.height);
  }

  async function cutTile(bmp, tile) {
    const c = new OffscreenCanvas(bmp.width, tile.bottom - tile.top);
    c.getContext('2d').drawImage(bmp, 0, tile.top, bmp.width, c.height, 0, 0, bmp.width, c.height);
    return c.convertToBlob({ type: 'image/png' });
  }

  async function stitch(tiles, outs, width, height) {
    const whole = new OffscreenCanvas(width, height);
    const g = whole.getContext('2d');
    for (const tile of tiles) {
      const bmp = await createImageBitmap(outs.get(tile.index));
      const p = stitchPlacement(tile, width, bmp.width, bmp.height);
      g.drawImage(bmp, 0, p.sy, p.sw, p.sh, 0, p.dy, p.dw, p.dh);
      bmp.close();
    }
    return whole.convertToBlob(height > 16000 ? { type: 'image/png' } : { type: 'image/webp', quality: 0.92 });
  }

  /**
   * @param {{signal:AbortSignal}} job
   * @param {{pageKey:string, progress:{plan:Function, tile:Function, focusY:Function}}} spec
   * @param {{ask:Function, store:Function, fetchSource:Function, discard:Function}} io  see PageRunner
   * @returns {Promise<object>} the cache entry of the whole translated strip
   */
  async function runTallStrip(job, spec, io) {
    const bmp = await createImageBitmap(await io.fetchSource(job, spec));
    const stored = [];                                       // tile entries to drop when done or if anything fails
    try {
      const { width, height } = bmp;
      const tiles = planFromBitmap(bmp);
      spec.progress.plan({ tiles, width, height });
      const outs = new Map();
      const remaining = new Set(tiles.map((t) => t.index));
      while (remaining.size) {
        if (job.signal.aborted) throw abortError();
        const index = nextTile(tiles, remaining, spec.progress.focusY());
        const out = await io.ask(job, spec, 'bytes', { blob: await cutTile(bmp, tiles[index]), tile: index });
        outs.set(index, out);
        remaining.delete(index);
        stored.push(await io.store(`${spec.pageKey}#${index}`, out));
        spec.progress.tile(index, stored.at(-1));
      }
      const blob = await stitch(tiles, outs, width, height);
      io.discard(stored.splice(0));
      return await io.store(spec.pageKey, blob);
    } catch (e) {
      io.discard(stored);
      throw e;
    } finally {
      bmp.close();
    }
  }

  provide('tall-strip.js', { runTallStrip });
})(globalThis);
