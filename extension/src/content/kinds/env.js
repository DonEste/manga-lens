// What a kind of page element may use (the `env` argument of its adapter functions, see kinds/registry.js): the user's
// settings, the site tweaks, an image size probe, the stage for presentations, and a few questions about the page.
// Built once by the entry point; frozen.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use, requireDeps } = ML;
  const { isVisible } = use('kinds/env.js', 'isVisible');

  /**
   * @param {object} o
   * @param {PageSettings} o.settings
   * @param {object} o.tweaks            from site-tweaks.js
   * @param {ImageProbe} o.probe
   * @param {Stage} o.stage
   * @param {(el:Element)=>boolean} o.isNear   close to the viewport (from the element observer)
   * @param {() => void} o.onTainted     a canvas could not be read
   * @param {(el:Element)=>void} [o.recheck]  look at an element again soon (a kind whose picture depends on others)
   */
  function createKindEnv(o) {
    requireDeps('the kind environment', o, ['settings', 'tweaks', 'probe', 'stage', 'isNear', 'onTainted']);
    const { settings, isNear } = o;
    return Object.freeze({
      settings,
      tweaks: o.tweaks,
      probe: o.probe,
      stage: o.stage,
      isNear,
      /** Worth looking at now: near the viewport, visible and at least `minSize` px in both directions. */
      eligible(el) {
        if (!isNear(el) || !isVisible(el)) return false;
        const r = el.getBoundingClientRect();
        return r.width >= settings.minSize && r.height >= settings.minSize;
      },
      markTainted: o.onTainted,
      recheck: o.recheck ?? (() => {}),
    });
  }

  provide('kinds/env.js', { createKindEnv });
})(globalThis);
