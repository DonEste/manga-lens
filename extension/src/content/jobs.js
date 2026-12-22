// Job orchestration: one job per page key. Visible pages (priority 0) run before prefetch (priority 1); asking again for a
// key joins the job that exists. The translator says WHAT it needs (request / prefetch / drop); the scheduler decides
// WHEN (scheduler.js); the PageRunner does the work. When a job settles, every target waiting for it is told.
// A job carries its own `spec` (what to run) and `users` (the targets waiting for it).
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use, requireDeps } = ML;
  const { Scheduler, abortError } = use('jobs.js', 'Scheduler', 'abortError');

  class PageJobs {
    /**
     * @param {object} o
     * @param {PageRunner} o.runner
     * @param {PageCache} o.cache
     * @param {(target:object, entry:object)=>void} o.onReady    a page is ready for a target (it must retain `entry` if it keeps it)
     * @param {(target:object, error:Error)=>void} o.onFailed
     */
    constructor(o) {
      requireDeps('PageJobs', o, ['runner', 'cache', 'onReady', 'onFailed']);
      Object.assign(this, { runner: o.runner, cache: o.cache, onReady: o.onReady, onFailed: o.onFailed });
      this.scheduler = new Scheduler({ run: (job) => this.#run(job), maxActive: 2, maxPrefetch: 1 });
      this.batchKeys = new Set();     // pages of "translate everything": prefetch planning must not cancel them
    }

    has(pageKey) { return !!this.scheduler.get(pageKey); }

    /** The page of `spec` is needed for `target` now. `order`: distance from the centre of the screen (nearest first). */
    request(spec, target, order) {
      const job = this.scheduler.submit(spec.pageKey, { priority: 0, order });
      job.spec ??= spec;
      (job.users ??= new Set()).add(target);
      this.#attach(job);
    }

    /** These pages (in this order) are worth having ahead of time; prefetch of anything else is cancelled. */
    prefetch(specs) {
      const keep = new Set();
      specs.forEach((spec, i) => {
        keep.add(spec.pageKey);
        if (this.cache.has(spec.pageKey) || this.scheduler.get(spec.pageKey)) return;
        const job = this.scheduler.submit(spec.pageKey, { priority: 1, order: i });
        job.spec = spec;
        this.#attach(job);
      });
      for (const key of this.batchKeys) keep.add(key);
      this.scheduler.retainPrefetch(keep);
    }

    /**
     * Every page of `specs`, in this order, behind what is on screen ("translate everything", scroll mode).
     * Returns one promise per spec that resolves to true when the page is translated (or already was), false if not.
     */
    batch(specs) {
      return specs.map((spec, i) => {
        if (this.cache.has(spec.pageKey)) return Promise.resolve(true);
        const existing = this.scheduler.get(spec.pageKey);
        const job = existing ?? this.scheduler.submit(spec.pageKey, { priority: 1, order: 1000 + i });
        job.spec ??= spec;
        this.batchKeys.add(spec.pageKey);
        this.#attach(job);
        const done = () => { if (this.scheduler.get(spec.pageKey) !== job) this.batchKeys.delete(spec.pageKey); };
        return job.promise.then(() => { done(); return true; }, () => { done(); return false; });
      });
    }

    /** Stops "translate everything": its queued pages are dropped (pages someone looks at are kept). */
    cancelBatch() {
      for (const key of this.batchKeys) {
        const job = this.scheduler.get(key);
        if (job && job.priority === 1 && !job.users?.size) this.scheduler.cancel(key);
      }
      this.batchKeys.clear();
    }

    /**
     * `target` no longer needs its page: a visible job nobody else waits for is cancelled, unless "translate
     * everything" wants it too: then it goes back to the batch's priority.
     */
    drop(target) {
      const job = this.scheduler.get(target.pageKey);
      if (!job) return;
      job.users?.delete(target);
      if (job.users?.size || job.priority !== 0) return;
      if (this.batchKeys.has(target.pageKey)) this.scheduler.demote(target.pageKey);
      else this.scheduler.cancel(target.pageKey);
    }

    cancelAll() { this.scheduler.cancelAll(); }

    async #run(job) {
      if (!job.spec) throw abortError();
      const entry = await this.runner.run(job, job.spec);
      if (job.cancelled) { this.cache.release(entry); throw abortError('cancelled'); }
      return entry;
    }

    /** One handler per job tells everybody who waits for it; then the hold that kept the entry alive is released. */
    #attach(job) {
      if (job.attached) return;
      job.attached = true;
      job.promise.then(
        (entry) => {
          try { for (const target of [...(job.users ?? [])]) this.onReady(target, entry); } finally { this.cache.release(entry); }
        },
        (error) => { for (const target of [...(job.users ?? [])]) this.onFailed(target, error); },
      ).catch(() => {});
    }
  }

  provide('jobs.js', { PageJobs });
})(globalThis);
