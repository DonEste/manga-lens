// Viewport geometry shared by the decision code (what is visible, what is nearest to the centre).
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  function isVisible(el) {
    try { return el.checkVisibility ? el.checkVisibility({ visibilityProperty: true, checkVisibilityCSS: true }) : true; } catch { return true; }
  }

  const centerDistance = (r) => Math.hypot((r.left + r.right) / 2 - innerWidth / 2, (r.top + r.bottom) / 2 - innerHeight / 2);

  const inViewport = (r) => r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth;

  provide('viewport.js', { isVisible, centerDistance, inViewport });
})(globalThis);
