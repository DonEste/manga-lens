// Browser image plumbing: canvas to Blob, decoding a width, and measuring images that are not in the page.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  function canvasToBlob(canvas, type = 'image/png', quality) {
    return new Promise((resolve, reject) => {
      try { canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('empty'))), type, quality); } catch (e) { reject(e); }
    });
  }

  async function bitmapWidth(blob) {
    try { const b = await createImageBitmap(blob); const w = b.width; b.close(); return w; } catch { return 0; }
  }

  /** Natural size of an image by URL (loaded once, remembered). Resolves to {w, h} or null. */
  class ImageProbe {
    #sizes = new Map();

    size(url) {
      if (!this.#sizes.has(url)) {
        this.#sizes.set(url, new Promise((resolve) => {
          const im = new Image();
          im.decoding = 'async';
          im.onload = () => resolve({ w: im.naturalWidth, h: im.naturalHeight });
          im.onerror = () => resolve(null);
          im.src = url;
        }));
      }
      return this.#sizes.get(url);
    }

    clear() { this.#sizes.clear(); }
  }

  provide('image-io.js', { canvasToBlob, bitmapWidth, ImageProbe });
})(globalThis);
