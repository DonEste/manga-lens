// Translating ahead: while the reader looks at one page, the next ones are translated at low priority. Deciding which
// pages is pure (prefetch-plan.js); this class gathers the facts, debounces, and hands the result to the job queue.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use, requireDeps } = ML;
  const { planPrefetch, inViewport, centerDistance, sameSite, LIMITS } =
    use('prefetcher.js', 'planPrefetch', 'inViewport', 'centerDistance', 'sameSite', 'LIMITS');

  const DEBOUNCE_MS = 200;
  const MAX_PRELOADED = 60;

  class Prefetcher {
    /**
     * @param {object} o
     * @param {PageSettings} o.settings
     * @param {KindRegistry} o.kinds
     * @param {object} o.env           kind environment (kinds/env.js)
     * @param {PageJobs} o.jobs
     * @param {PageCache} o.cache
     * @param {ReadingOrder} o.order
     * @param {Sources} o.sources
     * @param {TargetBook} o.targets
     * @param {() => boolean} o.isActive
     */
    constructor(o) {
      requireDeps('Prefetcher', o, ['settings', 'kinds', 'env', 'jobs', 'cache', 'order', 'sources', 'targets', 'isActive']);
      Object.assign(this, o);
      this.preloaded = new Set();      // URLs the page preloaded itself (single-image readers) that are big enough to be pages
      this.timer = 0;
    }

    /** Settings, translated pages or the reading position changed: look again soon. */
    schedule() {
      if (this.timer || !this.isActive()) return;
      this.timer = setTimeout(() => { this.timer = 0; this.#plan(); }, DEBOUNCE_MS);
    }

    /** The page preloaded an image (resource timing): a candidate for the next page of a single-image reader. */
    onPreload(url) {
      if (!this.isActive() || this.preloaded.has(url) || this.preloaded.size > MAX_PRELOADED) return;
      this.order.note(url);
      this.env.probe.size(url).then((size) => {
        if (size && Math.max(size.w, size.h) >= LIMITS.MIN_NATURAL && Math.min(size.w, size.h) >= 200) {
          this.preloaded.add(url);
          this.schedule();
        }
      });
    }

    stop() {
      clearTimeout(this.timer);
      this.timer = 0;
      this.preloaded.clear();
    }

    /** The translated page nearest to the centre of the screen, among the kinds that have a reading order. */
    #current() {
      let best = null, bestDistance = Infinity;
      for (const tg of this.targets.values()) {
        if (!tg.kind.ordered) continue;
        const r = tg.el.getBoundingClientRect();
        if (!inViewport(r)) continue;
        const d = centerDistance(r);
        if (d < bestDistance) { best = tg; bestDistance = d; }
      }
      return best && { el: best.el, key: best.key };
    }

    #plan() {
      if (!this.isActive()) return;
      const count = this.settings.prefetch;
      const current = count > 0 && !this.targets.hasWaiting() ? this.#current() : null;
      if (!current) { this.jobs.prefetch([]); return; }
      const elements = this.sources.orderedElements();
      const wanted = planPrefetch({
        count, current, elements,
        hasTarget: (el) => this.targets.has(el),
        isNear: (el) => this.env.isNear(el),
        candidate: (el) => this.kinds.of(el)?.prefetchCandidate?.(el, this.env) ?? null,
        preloaded: [...this.preloaded],
        order: this.order,
        sameSite,
      });
      this.jobs.prefetch(wanted.map(({ url, el }) => ({
        pageKey: `u:${url}`, tall: false, url, el, mode: 'url', progress: null, page: this.order.assignInDocument(url, el, elements),
      })));
    }
  }

  provide('prefetcher.js', { Prefetcher });
})(globalThis);
