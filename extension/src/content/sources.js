// Discovery of translatable elements. It watches the page (and every open shadow root) and reports through `events`;
// deciding what is translated is the translator's job, and what an element IS belongs to its kind (kinds/registry.js).
// Tracked elements are observed by one IntersectionObserver ("near" the viewport), mutations by one MutationObserver.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use, requireDeps } = ML;
  const { IdleQueue, isHttpUrl } = use('sources.js', 'IdleQueue', 'isHttpUrl');

  const RECHECK_BATCH = 50;
  const INPUT_EVENTS = ['pointerup', 'keyup', 'wheel', 'touchend'];

  class Sources {
    /**
     * @param {object} o
     * @param {KindRegistry} o.kinds
     * @param {PageSettings} o.settings
     * @param {{onCheck:(el:Element)=>void, onSourceChanged:(el:Element, removed?:boolean)=>void, onStyleChanged:(el:Element)=>void,
     *   onTreeChanged:()=>void, onPreload:(url:string)=>void}} o.events
     */
    constructor(o) {
      requireDeps('Sources', o, ['kinds', 'settings', 'events']);
      requireDeps('Sources events', o.events, ['onCheck', 'onSourceChanged', 'onStyleChanged', 'onTreeChanged', 'onPreload']);
      this.kinds = o.kinds;
      this.settings = o.settings;
      this.events = o.events;
      this.tracked = new Map();       // element -> its kind
      this.repainting = 0;            // tracked elements that repaint without events (input events stay free when none)
      this.ordered = null;            // cached document-order list of tracked elements that are page-ordered
      this.near = new WeakSet();
      this.seenRoots = new WeakSet();       // roots (document, open shadow roots) already observed
      this.rootRefs = new Set();            // the same, weakly, so that a removed shadow root can be collected
      this.io = this.mo = this.po = null;
      this.recheck = new Set();       // elements whose style may have changed
      this.recheckTimer = 0;
      this.repaintTimers = [];
      this.queue = new IdleQueue((el) => this.consider(el));
      this.running = false;
      this.onLoad = (ev) => {
        const el = ev.target, kind = el?.nodeType === 1 ? this.kinds.of(el) : null;
        if (kind?.selector && el.matches(kind.selector)) { this.track(el, kind); this.events.onCheck(el); }
      };
      this.onInput = () => this.scheduleRepaintCheck();
    }

    start() {
      if (this.running) return;
      this.running = true;
      this.io = new IntersectionObserver((entries) => {
        for (const en of entries) {
          if (en.isIntersecting) { this.near.add(en.target); this.events.onCheck(en.target); } else this.near.delete(en.target);
        }
      }, { rootMargin: '50% 50% 50% 50%', threshold: 0 });
      this.mo = new MutationObserver((records) => this.onMutations(records));
      this.observeRoot(document);
      for (const type of INPUT_EVENTS) addEventListener(type, this.onInput, { passive: true, capture: true });
      this.#watchPreloads();
    }

    stop() {
      this.running = false;
      this.io?.disconnect(); this.io = null;
      this.mo?.disconnect(); this.mo = null;
      this.po?.disconnect(); this.po = null;
      for (const ref of this.rootRefs) ref.deref()?.removeEventListener('load', this.onLoad, true);
      this.rootRefs.clear();
      this.seenRoots = new WeakSet();
      for (const type of INPUT_EVENTS) removeEventListener(type, this.onInput, { capture: true });
      clearTimeout(this.recheckTimer);
      this.repaintTimers.forEach(clearTimeout);
      this.repaintTimers = [];
      this.queue.clear();
      this.tracked.clear();
      this.repainting = 0;
      this.ordered = null;
    }

    isNear(el) { return this.near.has(el); }

    /** Tracked page elements in document order (shadow DOM ones keep their relative order). */
    orderedElements() {
      return (this.ordered ??= [...this.tracked].filter(([el, kind]) => kind.ordered && el.isConnected).map(([el]) => el).sort((a, b) => {
        const p = a.compareDocumentPosition(b);
        return p & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : p & Node.DOCUMENT_POSITION_PRECEDING ? 1 : 0;
      }));
    }

    /** Re-examines everything tracked (after bfcache restore). */
    recheckAll() { for (const el of this.tracked.keys()) this.events.onCheck(el); }

    #watchPreloads() {
      try {
        this.po = new PerformanceObserver((list) => {
          for (const e of list.getEntries()) {
            if (['img', 'link', 'other'].includes(e.initiatorType) && isHttpUrl(e.name)) this.events.onPreload(e.name);
          }
        });
        this.po.observe({ type: 'resource', buffered: true });
      } catch { /* PerformanceObserver not available */ }
    }

    // ---------------------------------------------------------------- roots and tracking
    observeRoot(rootNode) {
      if (this.seenRoots.has(rootNode)) return;
      this.seenRoots.add(rootNode);
      this.rootRefs.add(new WeakRef(rootNode));
      this.mo.observe(rootNode, { subtree: true, childList: true, attributes: true, attributeFilter: this.kinds.attributeFilter });
      rootNode.addEventListener('load', this.onLoad, true);
      this.scan(rootNode);
    }

    /** Forgets shadow roots whose host left the page (they would otherwise be kept alive by this object). */
    #pruneRoots() {
      for (const ref of [...this.rootRefs]) {
        const rootNode = ref.deref();
        if (rootNode && (!rootNode.host || rootNode.host.isConnected)) continue;
        this.rootRefs.delete(ref);
        if (!rootNode) continue;
        rootNode.removeEventListener('load', this.onLoad, true);
        this.seenRoots.delete(rootNode);
      }
    }

    track(el, kind = this.kinds.of(el)) {
      if (!kind || this.tracked.has(el)) return;
      this.tracked.set(el, kind);
      if (kind.repaints) this.repainting++;
      this.ordered = null;
      this.io?.observe(el);
    }

    untrack(el) {
      const kind = this.tracked.get(el);
      if (kind) { this.tracked.delete(el); if (kind.repaints) this.repainting--; this.ordered = null; }
      this.io?.unobserve(el);
      this.near.delete(el);
    }

    /** Finds what has a selector now; everything else (backgrounds, shadow hosts) is walked in idle slices. */
    scan(node) {
      if (node.nodeType === 1) this.consider(node);
      if (node.nodeType !== 1 && node.nodeType !== 11 && node.nodeType !== 9) return;
      const direct = this.kinds.selector;
      if (direct) for (const el of node.querySelectorAll(direct)) this.track(el);     // all of them, no cap
      for (const el of node.querySelectorAll('*')) this.queue.push(el);
      this.queue.start();
    }

    /** Classifies one element: open its shadow root, and track it if its kind says it is a candidate. */
    consider(el) {
      if (el.shadowRoot) this.observeRoot(el.shadowRoot);
      const kind = this.kinds.of(el);
      if (!kind || this.tracked.has(el)) return;
      if (kind.discover && !kind.discover(el, this.settings)) return;
      this.track(el, kind);
    }

    // ---------------------------------------------------------------- mutations
    onMutations(records) {
      let removed = false, treeChanged = false;
      for (const r of records) {
        if (r.type === 'attributes') { this.#onAttribute(r); continue; }
        for (const n of r.addedNodes) if (n.nodeType === 1) this.scan(n);
        this.ordered = null;
        treeChanged = true;
        if (r.removedNodes.length) removed = true;
      }
      if (treeChanged) this.events.onTreeChanged();
      if (removed) {
        for (const el of [...this.tracked.keys()]) if (!el.isConnected) { this.untrack(el); this.events.onSourceChanged(el, true); }
        this.#pruneRoots();
      }
    }

    #onAttribute(record) {
      const attr = record.attributeName;
      const el = this.kinds.ownerOf(record.target);
      const kind = el && this.kinds.of(el);
      if (!kind) return;
      if (kind.sourceAttributes.includes(attr)) {
        this.events.onSourceChanged(el);
        setTimeout(() => this.events.onCheck(el), 0);          // currentSrc is updated asynchronously
      } else if (kind.contentAttributes.includes(attr)) {
        this.events.onCheck(el);
      } else if (kind.watchStyle && (attr === 'style' || attr === 'class')) {
        if (this.tracked.has(el) || (attr === 'style' && kind.styleHint?.(el))) {
          this.events.onStyleChanged(el);
          this.recheck.add(el);
          this.recheckTimer ||= setTimeout(() => this.flushRecheck(), 250);
        }
      }
    }

    flushRecheck() {
      this.recheckTimer = 0;
      const batch = [...this.recheck].slice(0, RECHECK_BATCH);
      for (const el of batch) this.recheck.delete(el);
      if (this.recheck.size) this.recheckTimer = setTimeout(() => this.flushRecheck(), 50);    // the rest, nothing is dropped
      for (const el of batch) {
        if (!el.isConnected) continue;
        if (!this.tracked.has(el)) this.consider(el);
        else this.events.onCheck(el);
      }
    }

    /** Kinds that repaint without events (canvas): look again shortly after user input, never on a timer when idle. */
    scheduleRepaintCheck() {
      if (this.repainting === 0) return;
      this.repaintTimers.forEach(clearTimeout);
      this.repaintTimers = [350, 1200].map((ms) => setTimeout(() => {
        for (const [el, kind] of this.tracked) if (kind.repaints && this.near.has(el)) this.events.onCheck(el);
      }, ms));
    }
  }

  provide('sources.js', { Sources });
})(globalThis);
