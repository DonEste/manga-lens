// Kind: a large CSS background image on any element (many readers paint pages as backgrounds of a <div>).
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { use } = ML;
  const { kinds, SiblingView, painters, isHttpUrl } = use('kinds/background.js', 'kinds', 'SiblingView', 'painters', 'isHttpUrl');

  // Elements that are never a background candidate (img and canvas have their own kinds).
  const SKIP = new Set(['script', 'style', 'link', 'meta', 'head', 'title', 'img', 'canvas', 'svg', 'path', 'br', 'hr', 'noscript', 'source', 'video', 'audio']);
  const MENTIONS_BACKGROUND = /background/i;

  /** URL of the first url() layer of the background-image, or null. */
  function backgroundUrl(el) {
    let v;
    try { v = getComputedStyle(el).backgroundImage; } catch { return null; }
    if (!v || v === 'none') return null;
    const m = /url\((["']?)(.*?)\1\)/.exec(v);
    if (!m) return null;
    try { const u = new URL(m[2], document.baseURI).href; return isHttpUrl(u) || /^(blob|data):/i.test(u) ? u : null; } catch { return null; }
  }

  kinds.register({
    name: 'background',
    matches: (el) => !SKIP.has(el.localName),
    watchStyle: true,

    discover: (el, settings) => el.offsetWidth >= settings.minSize && el.offsetHeight >= settings.minSize && !!backgroundUrl(el),

    styleHint: (el) => MENTIONS_BACKGROUND.test(el.getAttribute('style') || ''),

    identify(el) {
      const url = backgroundUrl(el);
      return url && isHttpUrl(url) ? { key: url } : null;
    },

    // The size is not known until the image is loaded: measure it once, outside the page.
    async read(el, id, env) {
      const size = await env.probe.size(id.key);
      return size && { url: id.key, width: size.w, height: size.h };
    },

    present: (target, env) => new SiblingView({ target, painter: painters.background, batch: env.stage.batch }),
  });
})(globalThis);
