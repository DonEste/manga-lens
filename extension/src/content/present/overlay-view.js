// Presentation in the fixed layer: slices of translated images placed exactly over an element's rectangle. Used for
// canvases, for tall strips while their tiles arrive, and for the screenshot. Implements the Presentation interface.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use } = ML;
  const { LayoutWatch } = use('present/overlay-view.js', 'LayoutWatch');

  class OverlayView {
    /** @param {Layer} layer @param {{el:Element}} target (the element only needs getBoundingClientRect) */
    constructor(layer, target) {
      this.layer = layer;
      this.target = target;
      this.node = document.createElement('div');
      this.node.className = 'ov';
      layer.root.append(this.node);
      this.slices = new Map();     // key -> {wrap, img}
      this.layout = null;          // function(rect) -> [{key, boxTop, boxHeight, imgTop, imgHeight}] (null: one whole slice)
      this.hidden = false;
      this.watch = target.el.nodeType === 1 ? new LayoutWatch(() => this.refreshSoon()) : null;
      this.watch?.observe(target.el);
      layer.add(this);
    }

    /** Shows one whole translated image. */
    setImage(entry) {
      this.layout = null;
      this.setSlice('whole', entry.url);
    }

    /** Adds or replaces a slice (tall strips show tiles as they arrive). */
    setSlice(key, url) {
      let s = this.slices.get(key);
      if (!s) {
        const wrap = document.createElement('div');
        wrap.className = 'sl';
        const img = document.createElement('img');
        img.alt = '';
        img.decoding = 'async';
        wrap.append(img);
        this.node.append(wrap);
        s = { wrap, img };
        this.slices.set(key, s);
      }
      s.img.src = url;
      this.refresh();
    }

    setLayout(layout) { this.layout = layout; this.refresh(); }

    setHidden(hidden) { this.hidden = hidden; this.refresh(); }

    measure() { return this.target.el.getBoundingClientRect(); }

    commit(r) {
      const off = this.hidden || r.width === 0 || r.bottom < -50 || r.top > innerHeight + 50;
      this.node.style.display = off ? 'none' : '';
      if (off) return;
      Object.assign(this.node.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px` });
      const parts = this.layout ? this.layout(r) : [{ key: 'whole', boxTop: 0, boxHeight: r.height, imgTop: 0, imgHeight: r.height }];
      for (const p of parts) {
        const s = this.slices.get(p.key);
        if (!s) continue;
        Object.assign(s.wrap.style, { top: `${p.boxTop}px`, height: `${p.boxHeight}px` });
        Object.assign(s.img.style, { top: `${p.imgTop}px`, height: `${p.imgHeight}px` });
      }
    }

    verify() { if (!this.hidden) this.watch?.rearm(); }

    refresh() { this.commit(this.measure()); this.verify(); }

    refreshSoon() { this.layer.batch.request(this); }

    remove() {
      this.watch?.disconnect();
      this.layer.batch.forget(this);
      this.layer.items.delete(this);
      this.node.remove();
      this.slices.clear();
    }
  }

  provide('present/overlay-view.js', { OverlayView });
})(globalThis);
