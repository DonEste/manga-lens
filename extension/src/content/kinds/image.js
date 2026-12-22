// Kind: <img> (including <picture>, srcset and lazy-loaded images). The translation is a sibling host next to the image.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { use } = ML;
  const { kinds, NOT_READY, SiblingView, painters, canvasToBlob, LIMITS, isTall, TALL_RATIO } =
    use('kinds/image.js', 'kinds', 'NOT_READY', 'SiblingView', 'painters', 'canvasToBlob', 'LIMITS', 'isTall', 'TALL_RATIO');

  const urlOf = (img) => img.currentSrc || img.src;

  kinds.register({
    name: 'image',
    selector: 'img',
    matches: (el) => el.localName === 'img',
    sourceAttributes: ['src', 'srcset', 'sizes'],
    watchStyle: true,
    tallStrips: true,
    ordered: true,

    identify(el) {
      const url = urlOf(el);
      if (!url) return null;
      return el.complete && el.naturalWidth ? { key: url } : NOT_READY;
    },

    read: (el, id) => ({ url: id.key, width: el.naturalWidth, height: el.naturalHeight }),

    present: (target, env) => new SiblingView({ target, painter: painters.content, batch: env.stage.batch, anchor: (el) => (el.parentElement?.localName === 'picture' ? el.parentElement : el) }),

    // <source> inside <picture>: its attributes decide which file the <img> loads
    relatedElement: (el) => (el.localName === 'source' && el.parentElement?.localName === 'picture' ? el.parentElement.querySelector('img') : null),

    /** The page shows it, so the page may draw it into a canvas (fails for cross-origin images without CORS). */
    async pageBytes(el) {
      try {
        if (!(el.complete && el.naturalWidth)) return null;
        const c = document.createElement('canvas');
        c.width = el.naturalWidth; c.height = el.naturalHeight;
        c.getContext('2d').drawImage(el, 0, 0);
        return await canvasToBlob(c);
      } catch { return null; }
    },

    prefetchCandidate(el, env) {
      const url = env.tweaks.lazyUrl(el);
      if (!url) return null;
      if (el.complete && el.naturalWidth) return Math.max(el.naturalWidth, el.naturalHeight) >= LIMITS.MIN_NATURAL && !isTall(el.naturalWidth, el.naturalHeight) ? url : null;
      // Not loaded yet: only its box is known. A box much taller than wide may be a webtoon strip, which is cut into
      // tiles when shown (a different page key): translating it whole ahead would be wasted, so leave it for then.
      const r = el.getBoundingClientRect();
      return r.width >= env.settings.minSize && r.height >= env.settings.minSize && r.height <= TALL_RATIO * r.width ? url : null;
    },
  });
})(globalThis);
