// Kind: one page cut into horizontal strips, each strip its own <img> (cmoa.jp's reader, for example). The strips are
// drawn into one image, translated together (so a balloon that crosses a cut is read whole), and the translation is
// shown in the fixed layer over all of them. The first strip stands for the page; the others are left alone.
// Images that only look like strips structurally but are not stacked (two pages side by side) behave like the plain
// image kind, which this kind is tried before.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { use } = ML;
  const { kinds, NOT_READY, OverlayView, canvasToBlob, layoutOrder, stackOrder, unionRect, MAX_TILES, LIMITS, isVisible } =
    use('kinds/tiled.js', 'kinds', 'NOT_READY', 'OverlayView', 'canvasToBlob', 'layoutOrder', 'stackOrder', 'unionRect', 'MAX_TILES', 'LIMITS', 'isVisible');

  const image = () => kinds.get('image');
  const urlOf = (img) => img.currentSrc || img.src;
  const ready = (img) => img.complete && img.naturalWidth > 0;

  /** The element holding the strips: the nearest ancestor (2 levels up at most) whose children each hold one image. */
  function container(el) {
    for (let box = el.parentElement, depth = 0; box && depth < 2; box = box.parentElement, depth++) {
      const n = box.children.length;
      if (n < 2 || n > MAX_TILES) continue;
      const imgs = box.getElementsByTagName('img');
      if (imgs.length !== n) continue;
      if ([...box.children].every((c) => c.localName === 'img' || c.getElementsByTagName('img').length === 1)) return box;
    }
    return null;
  }

  /**
   * The strips of `el`'s page, top to bottom; null if `el` is not a strip. The layout is checked first, so images that are
   * not stacked (a lazy strip with gaps, a two-page spread) never wait for their neighbours; NOT_READY only while a strip of
   * a real stack is still loading.
   */
  function strips(el) {
    const box = container(el);
    if (!box) return null;
    const imgs = [...box.getElementsByTagName('img')];
    const items = imgs.map((img) => {
      const r = img.getBoundingClientRect();
      return { left: r.left, top: r.top, width: r.width, height: r.height, nw: img.naturalWidth, nh: img.naturalHeight };
    });
    if (!layoutOrder(items)) return null;
    if (!imgs.every(ready)) return NOT_READY;
    const order = stackOrder(items);
    return order ? order.map((i) => imgs[i]) : null;
  }

  /** Presentation over the whole page; follows the first strip (they all move together). */
  class StripsOverlay extends OverlayView {
    constructor(layer, target, tiles) {
      super(layer, target);
      this.tiles = tiles;
    }

    measure() { return unionRect(this.tiles.map((t) => t.getBoundingClientRect())); }
  }

  kinds.register({
    ...image(),
    name: 'tiled',
    matches: (el) => el.localName === 'img' && !!container(el),
    tallStrips: false,

    identify(el, env) {
      const s = strips(el);
      if (s === null) return image().identify(el, env);
      if (s === NOT_READY) return NOT_READY;
      if (s[0] !== el) { env.recheck(s[0]); return null; }          // the first strip stands for the page
      return { key: `s:${s.map(urlOf).join('|')}`, tiles: s };     // s: a page in strips (t: is a tall strip's page key)
    },

    eligible(el, env) {
      const s = strips(el);
      if (!Array.isArray(s)) return env.eligible(el);
      if (!env.isNear(el) || !isVisible(el)) return false;
      const r = unionRect(s.map((t) => t.getBoundingClientRect()));
      return r.width >= env.settings.minSize && r.height >= env.settings.minSize;
    },

    async read(el, id, env) {
      if (!id.tiles) return image().read(el, id, env);
      const width = id.tiles[0].naturalWidth;
      const height = id.tiles.reduce((h, t) => h + t.naturalHeight, 0);
      const c = document.createElement('canvas');
      c.width = width;
      c.height = height;
      const g = c.getContext('2d');
      let y = 0;
      for (const t of id.tiles) { g.drawImage(t, 0, y, width, t.naturalHeight); y += t.naturalHeight; }
      let blob;
      try { blob = await canvasToBlob(c); } catch { env.markTainted(); return null; }     // strips from another site without CORS
      return blob.size > LIMITS.MAX_FILE ? null : { blob, width, height };
    },

    present(target, env) {
      const s = target.key.startsWith('s:') ? strips(target.el) : null;
      return Array.isArray(s) ? new StripsOverlay(env.stage.get(), target, s) : image().present(target, env);
    },

    prefetchCandidate(el, env) {
      // A strip of a page in strips (also while its strips load) is translated with the others when shown, never alone.
      return container(el) && strips(el) !== null ? null : image().prefetchCandidate(el, env);
    },
  }, { before: 'image' });
})(globalThis);
