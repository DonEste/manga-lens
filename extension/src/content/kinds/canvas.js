// Kind: <canvas> (readers that paint pages themselves). The page is drawn into the extension's own Blob, translated, and
// shown in the fixed layer over the canvas. A canvas tainted by cross-origin pixels cannot be read: the user can then
// translate a screenshot of what is visible instead (snapshot.js).
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { use } = ML;
  const { kinds, NOT_READY, OverlayView, canvasToBlob, fnv1a, LIMITS } = use('kinds/canvas.js', 'kinds', 'NOT_READY', 'OverlayView', 'canvasToBlob', 'fnv1a', 'LIMITS');

  /** Cheap fingerprint of what the canvas shows (32x32 thumbnail); throws SecurityError when the canvas is tainted. */
  function fingerprint(el) {
    const c = document.createElement('canvas');
    c.width = c.height = 32;
    const g = c.getContext('2d', { willReadFrequently: true });
    g.drawImage(el, 0, 0, 32, 32);
    const px = g.getImageData(0, 0, 32, 32).data;
    let lo = 255, hi = 0;
    for (let i = 0; i < px.length; i += 4) { const l = (px[i] + px[i + 1] + px[i + 2]) / 3; if (l < lo) lo = l; if (l > hi) hi = l; }
    return { hash: `${fnv1a(px)}:${el.width}x${el.height}`, blank: hi - lo < 12 };
  }

  kinds.register({
    name: 'canvas',
    selector: 'canvas',
    matches: (el) => el.localName === 'canvas',
    contentAttributes: ['width', 'height'],
    repaints: true,

    identify(el, env) {
      if (!env.eligible(el) || !el.width || !el.height || Math.max(el.width, el.height) < LIMITS.MIN_NATURAL) return NOT_READY;
      let fp;
      try { fp = fingerprint(el); } catch { env.markTainted(); return NOT_READY; }
      return fp.blank ? NOT_READY : { key: `c:${fp.hash}` };
    },

    async read(el, id, env) {
      let blob;
      try { blob = await canvasToBlob(el); } catch { env.markTainted(); return null; }
      return blob.size > LIMITS.MAX_FILE ? null : { blob, width: el.width, height: el.height };
    },

    present: (target, env) => new OverlayView(env.stage.get(), target),
  });
})(globalThis);
