// Presentation next to the original element. A host <div> is inserted right after the element (or the node `anchor`
// names, such as its <picture>) in the same parent: absolutely positioned, pointer-events:none, same z-index, so the
// page's own later layers still paint above it and it scrolls with the page. The translated image lives in a CLOSED
// shadow root: the page can neither see its URL nor read its pixels. The original element is never modified.
// How the image is drawn inside is the painter's business (present/painters.js). Implements the Presentation interface.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use } = ML;
  const { LayoutWatch, requireDeps } = use('present/sibling-view.js', 'LayoutWatch', 'requireDeps');

  const COPIED = ['transform', 'transform-origin', 'opacity', 'filter', 'mix-blend-mode', 'border-top-left-radius', 'border-top-right-radius',
    'border-bottom-right-radius', 'border-bottom-left-radius', 'clip-path'];
  const HOST_STYLE = 'all:initial!important;position:absolute!important;pointer-events:none!important;margin:0!important;display:none!important;overflow:hidden!important;contain:paint!important';
  const num = (v) => parseFloat(v) || 0;

  class SiblingView {
    #host = null;
    #inner = null;
    #entry = null;
    #hidden = false;
    #measured = null;
    #watch;

    /**
     * @param {{target:{el:Element}, painter:object, batch:FrameBatch, anchor?:(el:Element)=>Node}} o
     */
    constructor(o) {
      requireDeps('SiblingView', o, ['target', 'painter', 'batch']);
      this.target = o.target;
      this.painter = o.painter;
      this.batch = o.batch;
      this.anchor = o.anchor ?? ((el) => el);
      this.#watch = new LayoutWatch(() => this.refreshSoon());
      this.#watch.observe(o.target.el);
    }

    get el() { return this.target.el; }

    setImage(entry) {
      this.#entry = entry;
      this.#host?.remove();                              // the painter builds the inner element again for the new image
      this.#host = this.#inner = null;
      this.refresh();
    }

    setHidden(hidden) { this.#hidden = hidden; this.refresh(); }

    refresh() {
      this.commit(this.measure());
      this.correct(this.verify());
    }

    /** Coalesced with every other presentation into one read/write pass per frame. */
    refreshSoon() { if (!this.#hidden) this.batch.request(this); }

    // ---- frame protocol: read everything, write everything, check what was drawn, correct
    measure() {
      const el = this.el;
      if (this.#hidden || !this.#entry) return { mode: 'hide' };
      if (!el.isConnected) return { mode: 'gone' };
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || (el.offsetParent === null && cs.position !== 'fixed')) return { mode: 'hide' };
      return {
        mode: 'show',
        rect: el.getBoundingClientRect(),
        plain: cs.transform === 'none',
        left: el.offsetLeft, top: el.offsetTop, w: el.offsetWidth, h: el.offsetHeight,
        zIndex: cs.zIndex, visibility: cs.visibility,
        copied: COPIED.map((p) => [p, cs.getPropertyValue(p)]),
        box: {
          bl: num(cs.borderLeftWidth), br: num(cs.borderRightWidth), bt: num(cs.borderTopWidth), bb: num(cs.borderBottomWidth),
          pl: num(cs.paddingLeft), pr: num(cs.paddingRight), pt: num(cs.paddingTop), pb: num(cs.paddingBottom),
        },
        paint: this.painter.read(cs),
      };
    }

    commit(m) {
      this.#measured = m;
      if (m.mode !== 'show') {
        if (m.mode === 'gone') this.#host?.remove();
        else this.#host?.style.setProperty('display', 'none', 'important');
        return;
      }
      const host = this.#host ?? this.#build();
      const anchor = this.anchor(this.el);
      if (host.previousSibling !== anchor || host.parentNode !== anchor.parentNode) anchor.after(host);
      const hs = host.style;
      hs.setProperty('display', 'block', 'important');
      hs.setProperty('left', `${m.left}px`, 'important');
      hs.setProperty('top', `${m.top}px`, 'important');
      hs.setProperty('width', `${m.w}px`, 'important');
      hs.setProperty('height', `${m.h}px`, 'important');
      hs.setProperty('z-index', m.zIndex, 'important');
      hs.setProperty('visibility', m.visibility, 'important');
      for (const [p, v] of m.copied) hs.setProperty(p, v, 'important');
      this.#paint(m, m.w, m.h);
    }

    /** What the browser really drew (needs the layout of the writes above). Null when there is nothing to compare. */
    verify() {
      this.#watch.rearm();
      const m = this.#measured;
      return m?.mode === 'show' && m.plain && this.#host ? this.#host.getBoundingClientRect() : null;
    }

    /** Exact fit (sub-pixels, CSS zoom): the host must cover the element's rectangle to 0.01 px. */
    correct(hr) {
      if (!hr) return;
      const m = this.#measured, rect = m.rect, hs = this.#host.style;
      let { w, h } = m;
      const off = hr.width > 0 && hr.height > 0 && (Math.abs(hr.width - rect.width) > 0.01 || Math.abs(hr.height - rect.height) > 0.01);
      const kx = w / (hr.width || 1), ky = h / (hr.height || 1);
      if (off) {
        w *= rect.width / hr.width; h *= rect.height / hr.height;
        hs.setProperty('width', `${w}px`, 'important'); hs.setProperty('height', `${h}px`, 'important');
        this.#paint(m, w, h);
      }
      const dx = (rect.left - hr.left) * kx, dy = (rect.top - hr.top) * ky;
      if (Math.abs(dx) > 0.01) hs.setProperty('left', `${m.left + dx}px`, 'important');
      if (Math.abs(dy) > 0.01) hs.setProperty('top', `${m.top + dy}px`, 'important');
    }

    #build() {
      const host = document.createElement('div');
      host.setAttribute('data-ml', '');
      host.setAttribute('style', HOST_STYLE);
      const shadow = host.attachShadow({ mode: 'closed' });
      const style = document.createElement('style');
      style.textContent = ':host{all:initial}.i{position:absolute;display:block;max-width:none;border:0;margin:0;padding:0}';
      this.#inner = this.painter.create(this.#entry);
      this.#inner.className = 'i';
      shadow.append(style, this.#inner);
      return (this.#host = host);
    }

    #paint(m, w, h) {
      const b = m.box;
      const content = { left: b.bl + b.pl, top: b.bt + b.pt, width: w - b.bl - b.br - b.pl - b.pr, height: h - b.bt - b.bb - b.pt - b.pb };
      this.painter.place(this.#inner, { width: w, height: h, content }, m.paint, this.#entry);
    }

    /**
     * Takes the presentation away. `graceMs` > 0 keeps the (hidden) host in the DOM a little longer: a page that removes and
     * re-adds its image often holds `nextSibling` (our host) as the insertion reference.
     */
    remove(graceMs = 0) {
      this.#watch.disconnect();
      this.batch.forget(this);
      const host = this.#host;
      this.#host = this.#inner = null;
      this.#hidden = true;
      if (!host) return;
      host.style.setProperty('display', 'none', 'important');
      if (graceMs > 0) setTimeout(() => host.remove(), graceMs); else host.remove();
    }
  }

  provide('present/sibling-view.js', { SiblingView });
})(globalThis);
