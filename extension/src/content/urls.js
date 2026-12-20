// Small URL rules used by several content scripts.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  const isHttpUrl = (u) => /^https?:/i.test(u);

  /**
   * The page itself can read same-origin and page-made blob:/data: images, so only for those may the content script
   * fetch them itself when the service worker could not. Never for private addresses, never cross-origin.
   * @param {{href:string, origin:string}} here  the page location
   */
  function pageCanRead(url, here = location) {
    try {
      const u = new URL(url, here.href);
      return /^(blob|data):$/.test(u.protocol) || u.origin === here.origin;
    } catch { return false; }
  }

  /** Same site by the last two labels of the host name (good enough to pick preloaded images of the same reader). */
  function sameSite(a, b) {
    try { return new URL(a).hostname.split('.').slice(-2).join('.') === new URL(b).hostname.split('.').slice(-2).join('.'); } catch { return false; }
  }

  provide('urls.js', { isHttpUrl, pageCanRead, sameSite });
})(globalThis);
