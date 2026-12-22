// The translator decides, per page element, whether and when to translate it, and keeps what is shown in step with the
// page. It does not know what kind of element it deals with (kinds/registry.js), how bytes travel (page-runner.js), when
// jobs run (jobs.js, scheduler.js) or how a translation is drawn (present/). Per element:
//   check(el): kind.identify -> same picture? keep : drop the old one -> eligible? -> kind.read -> begin
//   begin: cache hit -> show; otherwise a job for the page; pageReady / pageFailed come back from the job queue
//   show: the kind's presentation is created and the translation is put over the element
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use, requireDeps } = ML;
  const { NOT_READY, TallProgress, isTall, centerDistance, LIMITS, isAbort, t } =
    use('translator.js', 'NOT_READY', 'TallProgress', 'isTall', 'centerDistance', 'LIMITS', 'isAbort', 't');

  class Translator {
    #original = false;
    #pageWatch = null;

    /**
     * @param {object} d  every collaborator, created in content/main.js
     * @param {KindRegistry} d.kinds
     * @param {object} d.env             kind environment (kinds/env.js): settings, stage, probe, eligible()...
     * @param {Sources} d.sources        document order of the page elements
     * @param {PageCache} d.cache
     * @param {ReadingOrder} d.order
     * @param {PageJobs} d.jobs
     * @param {TargetBook} d.targets
     * @param {StatusReporter} d.status
     * @param {Prefetcher} d.prefetcher
     * @param {Snapshot} d.snapshot
     * @param {() => boolean} d.isActive
     * @param {() => void} d.onWaiting   some page is waiting for the engine to come up
     */
    constructor(d) {
      requireDeps('Translator', d, ['kinds', 'env', 'sources', 'cache', 'order', 'jobs', 'targets', 'status', 'prefetcher', 'snapshot', 'isActive', 'onWaiting']);
      Object.assign(this, d);
    }

    start({ original = false } = {}) {
      this.#original = original;
      // layout shifts (images loading above, fonts, zoom) move elements without resizing them
      this.#pageWatch = new ResizeObserver(() => this.resync());
      this.#pageWatch.observe(document.documentElement);
      if (document.body) this.#pageWatch.observe(document.body);
    }

    /** Restores the page completely. Each step is guarded: in an orphaned context (extension reloaded) chrome.* throws. */
    stop() {
      const safe = (fn) => { try { fn(); } catch { /* keep restoring the page */ } };
      safe(() => this.#pageWatch?.disconnect()); this.#pageWatch = null;
      for (const tg of this.targets.values()) { safe(() => tg.view?.remove()); safe(() => tg.progress?.remove()); }   // the page first
      safe(() => this.env.stage.destroy());
      safe(() => this.snapshot.dismiss());
      safe(() => this.jobs.cancelAll());
      for (const el of [...this.targets.keys()]) safe(() => this.invalidate(el));
      this.targets.clear();
      safe(() => this.cache.clear());
      safe(() => this.prefetcher.stop());
      safe(() => this.env.probe.clear());
      safe(() => this.status.stop());
    }

    // ---------------------------------------------------------------- deciding what to translate
    async check(el) {
      if (!this.isActive() || !el.isConnected) return;
      const kind = this.kinds.of(el);
      if (!kind) return;
      const id = kind.identify(el, this.env);
      if (id === NOT_READY) return;
      if (id === null) return this.invalidate(el);
      const current = this.targets.get(el);
      if (current && current.key === id.key) { if (current.phase === 'ready') current.view.refresh(); return; }
      if (current) this.invalidate(el);
      if (!(kind.eligible ? kind.eligible(el, this.env) : this.env.eligible(el))) return;
      const source = await kind.read(el, id, this.env);
      if (!source || !this.isActive() || this.targets.has(el)) return;
      if (Math.max(source.width, source.height) < LIMITS.MIN_NATURAL) return;
      this.#begin(el, kind, id, source);
    }

    #begin(el, kind, id, source) {
      const tall = kind.tallStrips && isTall(source.width, source.height);
      const pageKey = source.blob ? id.key : `${tall ? 't' : 'u'}:${source.url}`;
      const target = this.targets.set(el, { el, kind, key: id.key, pageKey, phase: 'working', entry: null, view: null, progress: null, message: '' });
      const hit = this.cache.get(pageKey);
      if (hit) { this.#show(target, hit); this.prefetcher.schedule(); return; }
      this.env.stage.get().badge(target, 'working', t('badgeWorking'));
      this.jobs.request({
        pageKey, tall, el, url: source.url, blob: source.blob, mode: source.blob ? 'bytes' : 'url',
        page: this.order.assignInDocument(source.url ?? id.key, el, this.sources.orderedElements()),
        progress: tall ? new TallProgress({
          target, stage: this.env.stage, naturalHeight: source.height,
          isCurrent: () => this.targets.isCurrent(target), isHidden: () => this.#original,
        }) : null,
      }, target, centerDistance(el.getBoundingClientRect()));
      this.status.schedule();
    }

    // ---------------------------------------------------------------- results from the job queue
    pageReady(target, entry) {
      if (!this.targets.isCurrent(target)) return;
      this.#show(target, entry);
      this.prefetcher.schedule();
    }

    pageFailed(target, err) {
      if (isAbort(err) || err.code === 'cancelled' || !this.targets.isCurrent(target)) return;
      if (err.pattern) this.status.addMissing(err.pattern);
      const message = err.message || t('errInternal');
      this.status.setMessage(message);
      target.message = message;
      target.phase = err.wait ? 'waiting' : 'error';
      this.env.stage.get().badge(target, target.phase === 'error' ? 'error' : 'working', target.phase === 'error' ? message : t('badgeWaiting'));
      if (err.wait) this.onWaiting();
      this.status.schedule();
    }

    #show(target, entry) {
      if (target.entry) this.cache.release(target.entry);
      this.cache.retain(entry);
      target.entry = entry;
      target.phase = 'ready';
      this.env.stage.peek()?.clearBadge(target);
      target.progress?.remove();
      target.progress = null;
      target.view?.remove();
      target.view = target.kind.present(target, this.env);
      target.view.setHidden(this.#original);       // before the image: when the original is shown nothing is built
      target.view.setImage(entry);
      this.status.schedule();
    }

    // ---------------------------------------------------------------- changes in the page
    /** Called when the page rewrites `style`/`class` of a tracked element: put the translation back. */
    restyle(el) {
      const tg = this.targets.get(el);
      if (tg?.phase === 'ready') tg.view.refresh();
    }

    /** The element lost its picture, or left the page (`removedFromDom`: its host stays hidden a moment, see SiblingView.remove). */
    invalidate(el, removedFromDom = false) {
      const tg = this.targets.get(el);
      if (!tg) return;
      this.targets.delete(el);
      tg.view?.remove(removedFromDom ? 2000 : 0);
      tg.progress?.remove();
      this.env.stage.peek()?.clearBadge(tg);
      if (tg.entry) this.cache.release(tg.entry);
      this.jobs.drop(tg);
      this.status.schedule();
    }

    /** Layout may have changed (resize, framework re-render): put every presentation back exactly over its element. */
    resync() {
      for (const tg of this.targets.values()) { tg.view?.refreshSoon(); tg.progress?.refreshSoon(); }
    }

    // ---------------------------------------------------------------- commands
    setOriginal(value) {
      this.#original = value;
      for (const tg of this.targets.values()) { tg.view?.setHidden(value); tg.progress?.setHidden(value); }
      this.snapshot.setHidden(value);
    }

    /** Re-asks for what is waiting for the engine (and optionally what failed). */
    retry(includeErrors) {
      this.status.clearIssues();
      for (const [el, tg] of [...this.targets.entries()]) {
        if (tg.phase === 'waiting' || (includeErrors && tg.phase === 'error')) { this.invalidate(el); this.check(el); }
      }
      this.status.schedule();
    }

    failWaiting(message) {
      for (const tg of this.targets.values()) {
        if (tg.phase === 'waiting') { tg.phase = 'error'; this.env.stage.get().badge(tg, 'error', message); }
      }
      this.status.setMessage(message);
    }

    clearCache() { this.cache.clear(); }

    captureVisible() { return this.snapshot.capture(this.#original); }
  }

  provide('translator.js', { Translator });
})(globalThis);
