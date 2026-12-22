// The fixed layer: one closed shadow root above the page that never captures clicks. It holds the overlay
// presentations (canvas, tall strips in progress, screenshots) and the small progress/error badges.
//
// PRESENTATION INTERFACE. Everything that is drawn for an element (SiblingView, OverlayView, badges) implements:
//   setHidden(hidden)   show the original (true) or the translation (false)
//   refresh()           put it exactly over its element now
//   refreshSoon()       the same, batched with the others in the next frame
//   remove(graceMs)     take it away
// and the frame protocol of FrameBatch: measure() reads, commit(measured) writes (verify()/correct() are optional).
// Translation views also have setImage(entry) ({url}: a blob URL owned by the page cache).
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use } = ML;
  const { FrameBatch } = use('present/layer.js', 'FrameBatch');

  const CSS = `
    :host{all:initial}
    .ov{position:fixed;left:0;top:0;overflow:hidden;pointer-events:none;contain:strict}
    .sl{position:absolute;left:0;right:0;overflow:hidden}
    .sl img{position:absolute;left:0;width:100%;display:block;max-width:none;border:0;margin:0;padding:0}
    .badge{position:fixed;left:0;top:0;display:flex;gap:6px;align-items:center;max-width:260px;padding:3px 8px;
      border-radius:12px;font:12px/1.3 system-ui,sans-serif;color:#fff;background:rgba(32,40,64,.85);pointer-events:none;will-change:transform}
    .badge.error{background:rgba(179,38,30,.92)}
    .spin{flex:none;width:10px;height:10px;border:2px solid rgba(255,255,255,.35);border-top-color:#fff;border-radius:50%}
    .error .spin{display:none}`;
    // No CSS animation or transition inside the closed root: document.getAnimations() would hand the page an element in
    // it, and from there the root (getRootNode) and the translated images.

  /** A badge over an element ("working", "waiting", an error). */
  class Badge {
    constructor(layer, target) {
      this.layer = layer;
      this.target = target;
      this.node = document.createElement('div');
      this.node.setAttribute('role', 'status');
      this.label = document.createElement('span');
      const spin = document.createElement('span');
      spin.className = 'spin';
      this.node.append(spin, this.label);
      layer.root.append(this.node);
    }

    set(kind, text) {
      this.node.className = kind === 'error' ? 'badge error' : 'badge';
      if (this.label.textContent !== text) this.label.textContent = text;
    }

    measure() { return this.target.el.getBoundingClientRect(); }

    commit(r) {
      const n = this.node;
      if (r.bottom < 0 || r.top > innerHeight || r.width === 0) { n.style.display = 'none'; return; }
      n.style.display = '';
      n.style.transform = `translate(${Math.round(Math.max(r.left, 0) + 8)}px,${Math.round(Math.max(r.top, 0) + 8)}px)`;
    }

    refresh() { this.commit(this.measure()); }

    refreshSoon() { this.layer.batch.request(this); }

    remove() { this.layer.batch.forget(this); this.layer.items.delete(this); this.node.remove(); }
  }

  class Layer {
    /** @param {FrameBatch} batch */
    constructor(batch) {
      this.batch = batch;
      this.host = document.createElement('div');
      this.host.setAttribute('style', 'all:initial!important;position:fixed!important;inset:0!important;pointer-events:none!important;z-index:2147483647!important');
      this.root = this.host.attachShadow({ mode: 'closed' });
      const style = document.createElement('style');
      style.textContent = CSS;
      this.root.append(style);
      this.items = new Set();                       // presentations that follow their element on scroll/resize
      this.badges = new WeakMap();                  // target -> Badge
      this.onScroll = () => this.refreshAll();
      document.documentElement.append(this.host);
      addEventListener('scroll', this.onScroll, { passive: true, capture: true });
      addEventListener('resize', this.onScroll, { passive: true });
    }

    add(item) { this.items.add(item); }

    refreshAll() { for (const item of this.items) this.batch.request(item); }

    destroy() {
      removeEventListener('scroll', this.onScroll, { capture: true });
      removeEventListener('resize', this.onScroll);
      for (const item of this.items) this.batch.forget(item);
      this.host.remove();
      this.items.clear();
    }

    /** Shows (or updates) the badge of `target`. kind: 'working' | 'error'. */
    badge(target, kind, text) {
      let b = this.badges.get(target);
      if (!b) { b = new Badge(this, target); this.badges.set(target, b); this.items.add(b); }
      b.set(kind, text);
      b.refreshSoon();
    }

    clearBadge(target) {
      this.badges.get(target)?.remove();
      this.badges.delete(target);
    }
  }

  /** Owns the page-wide frame batch and creates the fixed layer only when something needs it. */
  class Stage {
    #layer = null;

    constructor() { this.batch = new FrameBatch(); }

    /** The layer, created on first use. */
    get() { return (this.#layer ??= new Layer(this.batch)); }

    /** The layer if it exists (to clean up without creating it). */
    peek() { return this.#layer; }

    destroy() {
      this.#layer?.destroy();
      this.#layer = null;
      this.batch.clear();
    }
  }

  provide('present/layer.js', { Stage, Layer });
})(globalThis);
