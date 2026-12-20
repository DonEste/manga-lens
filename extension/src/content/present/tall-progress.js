// Progressive display of a tall strip: while its tiles are translated one by one, the finished ones are shown as slices
// over the original, until the stitched image replaces them. Plugged into the strip pipeline (tall-strip.js) through
// the `progress` object of the job spec: {focusY(), plan(plan), tile(index, entry)}.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use, requireDeps } = ML;
  const { OverlayView, layoutSlices } = use('present/tall-progress.js', 'OverlayView', 'layoutSlices');

  class TallProgress {
    /**
     * @param {object} o
     * @param {{el:Element, progress:object|null}} o.target  the progress overlay is stored in `target.progress`
     * @param {Stage} o.stage
     * @param {number} o.naturalHeight                       height of the strip in image pixels
     * @param {() => boolean} o.isCurrent                    the target is still the one shown for its element
     * @param {() => boolean} o.isHidden                     the original is being shown
     */
    constructor(o) {
      requireDeps('TallProgress', o, ['target', 'stage', 'naturalHeight', 'isCurrent', 'isHidden']);
      this.o = o;
    }

    /** Image row (in image pixels) at the centre of the screen: the tile there is translated first. */
    focusY() {
      const { target, naturalHeight } = this.o;
      const r = target.el.getBoundingClientRect();
      if (!r.height) return 0;
      const y = (innerHeight / 2 - r.top) / r.height * naturalHeight;
      return Math.min(naturalHeight, Math.max(0, y));
    }

    plan(plan) {
      const { target, stage, isCurrent, isHidden } = this.o;
      if (!isCurrent()) return;
      const view = (target.progress ??= new OverlayView(stage.get(), target));
      view.setLayout((rect) => layoutSlices(plan.tiles, plan.height, rect.height).map((s) => ({ ...s, key: `t${s.index}` })));
      view.setHidden(isHidden());
    }

    tile(index, entry) {
      if (!this.o.isCurrent()) return;
      this.o.target.progress?.setSlice(`t${index}`, entry.url);
    }
  }

  provide('present/tall-progress.js', { TallProgress });
})(globalThis);
