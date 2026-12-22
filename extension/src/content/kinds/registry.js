// KINDS OF PAGE ELEMENTS. One adapter per kind of element that can hold a page image (<img>, a CSS background, a
// <canvas>...). Everything the rest of the extension knows about a kind is in its adapter; nobody else switches on the
// element type. To support a new kind (say <video poster> or SVG <image>) write one file in kinds/ that calls
// kinds.register({...}) and add the file to background/content-files.js (before sources.js). Nothing else changes.
//
// ADAPTER INTERFACE (all functions are called with the element; `env` is created in kinds/env.js)
//   name                 unique string
//   matches(el)          cheap structural test: is this element one this kind handles? (first match in registration
//                        order wins, so register the more specific kinds first)
//   identify(el, env)    what is this element showing right now? Returns {key} (key: string that changes when the
//                        picture changes), null (nothing translatable: drop any translation) or NOT_READY (ask later:
//                        still loading, not eligible, blank...). Must be synchronous. Kinds whose identity is costly to
//                        compute (a canvas hashes its pixels) call env.eligible(el) first.
//   read(el, id, env)    gets the source, sync or async: {url?, blob?, width, height} in image pixels, or null.
//                        Give a `blob` only when the engine cannot download it (the bytes then go through the extension).
//   present(target, env) returns a Presentation (see present/layer.js) that will show the translation over `target.el`
// OPTIONAL
//   selector             CSS selector that finds all elements of the kind (used to scan a page quickly)
//   discover(el, settings) for kinds without selector: true if this element is worth tracking (called during idle scans)
//   styleHint(el)        true if a style change may have turned an untracked element into a candidate
//   sourceAttributes[]   attributes that replace the source: the old translation is dropped at once
//   contentAttributes[]  attributes that may change the content: the element is checked again
//   watchStyle           style/class changes put the translation back in place and re-check the element
//   repaints             the content changes without any event (canvas): re-check shortly after user input
//   eligible(el, env)    worth translating now (default: env.eligible(el), which needs `el` itself to be big enough)
//   tallStrips           very tall images of this kind are cut into tiles
//   ordered              elements take part in document-order page numbering and prefetch
//   relatedElement(el)   an element that is not of this kind but influences one that is (<source> of an <img>): return that one
//   anchorOf(el)         node after which a sibling host is inserted (default: the element)
//   pageBytes(el)        Blob of what the page itself shows, when the service worker cannot download it (may be null)
//   prefetchCandidate(el, env)  URL worth translating ahead for an element that is not shown yet, or null
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  const NOT_READY = Symbol('not-ready');
  const REQUIRED = ['matches', 'identify', 'read', 'present'];
  const DEFAULTS = {
    selector: null, sourceAttributes: [], contentAttributes: [], watchStyle: false, repaints: false, tallStrips: false, ordered: false,
  };

  class KindRegistry {
    #list = [];

    /**
     * Validates and adds an adapter. Returns it (frozen, with the defaults filled in).
     * `before`: name of a registered kind that this one must be tried before (a more specific variant of it).
     */
    register(def, { before } = {}) {
      if (!def || typeof def.name !== 'string' || !def.name) throw new TypeError('manga-lens: a kind of page element needs a name');
      if (this.get(def.name)) throw new Error(`manga-lens: the kind "${def.name}" is registered twice`);
      for (const fn of REQUIRED) {
        if (typeof def[fn] !== 'function') throw new TypeError(`manga-lens: the kind "${def.name}" must implement ${fn}()`);
      }
      const kind = Object.freeze({ ...DEFAULTS, ...def });
      const at = before ? this.#list.findIndex((k) => k.name === before) : -1;
      if (before && at < 0) throw new Error(`manga-lens: the kind "${def.name}" must come before "${before}", which is not registered`);
      if (at >= 0) this.#list.splice(at, 0, kind); else this.#list.push(kind);
      return kind;
    }

    get(name) { return this.#list.find((k) => k.name === name) ?? null; }

    get all() { return [...this.#list]; }

    /** The kind that handles `el`, or null. */
    of(el) { return this.#list.find((k) => k.matches(el)) ?? null; }

    /** `el` itself if some kind handles it, else the element a kind says it belongs to (or null). */
    ownerOf(el) {
      if (this.of(el)) return el;
      for (const k of this.#list) { const owner = k.relatedElement?.(el); if (owner) return owner; }
      return null;
    }

    /** One selector for every kind that can be found with a selector ('' when none). */
    get selector() { return [...new Set(this.#list.filter((k) => k.selector).map((k) => k.selector))].join(','); }

    /** Attributes a MutationObserver must watch for these kinds. */
    get attributeFilter() {
      const names = new Set();
      for (const k of this.#list) {
        k.sourceAttributes.forEach((a) => names.add(a));
        k.contentAttributes.forEach((a) => names.add(a));
        if (k.watchStyle) { names.add('style'); names.add('class'); }
      }
      return [...names];
    }
  }

  // The registry the kinds/*.js files add themselves to; main.js hands it to the code that needs it.
  provide('kinds/registry.js', { KindRegistry, NOT_READY, kinds: new KindRegistry() });
})(globalThis);
