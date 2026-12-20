// Everything that is specific to how websites build their pages, in one place: which attributes hold the real URL
// of a lazy-loaded image, which URLs are only placeholders, and per-host overrides.
//
// To support a site that does something unusual, add an entry to HOST_TWEAKS (keys are host names; a key also
// applies to its sub-domains). Entries only ADD to the defaults:
//   'reader.example': { lazyAttributes: ['data-page-src'], placeholderPatterns: [/^\/static\/loading\//] }
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use } = ML;
  const { isHttpUrl } = use('site-tweaks.js', 'isHttpUrl');

  // Short, explicit lists: never guess more.
  const DEFAULT_TWEAKS = Object.freeze({
    lazyAttributes: ['data-src', 'data-original', 'data-lazy-src', 'data-url'],
    placeholderPatterns: [/^(data:|about:)/i, /blank\.(gif|png)/i, /placeholder/i, /spacer\.gif/i, /1x1/i],
  });

  const HOST_TWEAKS = Object.freeze({});

  const appliesTo = (key, hostname) => hostname === key || hostname.endsWith(`.${key}`);

  /**
   * The tweaks in force on a host: defaults plus every matching entry of `table`.
   * @returns {{lazyAttributes:string[], isPlaceholder:(url:string)=>boolean, lazyUrl:(img:Element, base?:string)=>string|null}}
   */
  function tweaksFor(hostname, table = HOST_TWEAKS) {
    const lazyAttributes = [...DEFAULT_TWEAKS.lazyAttributes];
    const patterns = [...DEFAULT_TWEAKS.placeholderPatterns];
    for (const [key, extra] of Object.entries(table)) {
      if (!appliesTo(key, hostname)) continue;
      lazyAttributes.push(...(extra.lazyAttributes ?? []));
      patterns.push(...(extra.placeholderPatterns ?? []));
    }
    const isPlaceholder = (url) => patterns.some((re) => re.test(url));

    /** Best real URL of an <img> that may not have loaded yet: currentSrc, src, or one of the lazy attributes. */
    function lazyUrl(img, base = document.baseURI) {
      if (img.currentSrc) return img.currentSrc;
      for (const name of ['src', ...lazyAttributes]) {
        const value = img.getAttribute(name);
        if (!value || isPlaceholder(value)) continue;
        try { const u = new URL(value, base).href; if (isHttpUrl(u)) return u; } catch { /* not a URL */ }
      }
      return null;
    }

    return { lazyAttributes, isPlaceholder, lazyUrl };
  }

  provide('site-tweaks.js', { tweaksFor, HOST_TWEAKS, DEFAULT_TWEAKS });
})(globalThis);
