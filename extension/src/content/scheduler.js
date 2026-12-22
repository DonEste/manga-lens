// Job scheduler: visible pages (priority 0) before prefetch (priority 1), at most `maxActive` jobs at once and at most
// `maxPrefetch` of them prefetch. A visible job pre-empts a running prefetch job (which is aborted and queued again).
// Asking again for a key that already exists joins the existing job (and may promote it): never a duplicate.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  const abortError = (message = 'aborted') => new DOMException(message, 'AbortError');
  const isAbort = (e) => e?.name === 'AbortError';

  class Scheduler {
    /** @param {{run:(job:object)=>Promise<any>, maxActive?:number, maxPrefetch?:number}} o  `run` gets job.signal. */
    constructor({ run, maxActive = 2, maxPrefetch = 1 }) {
      this.run = run;
      this.maxActive = maxActive;
      this.maxPrefetch = maxPrefetch;
      this.jobs = new Map();       // key -> job that can still be joined
      this.live = new Set();       // jobs whose run() has not finished (a cancelled one may outlive its map entry)
    }

    get(key) { return this.jobs.get(key); }

    get running() { return this.live.size; }

    /** Joins or creates the job for `key`. Returns the job; `job.promise` settles with the result. */
    submit(key, { priority = 0, order = 0 } = {}) {
      let job = this.jobs.get(key);
      if (job?.cancelled) { this.jobs.delete(key); job = undefined; }     // never join a job that is being torn down
      if (job) {
        if (priority < job.priority) job.priority = priority;     // promotion: a prefetch became visible
        job.order = Math.min(job.order, order);
        this.#pump();
        return job;
      }
      job = { key, priority, order, state: 'queued', ctrl: null, signal: null, preempted: false, cancelled: false };
      job.promise = new Promise((resolve, reject) => { job.resolve = resolve; job.reject = reject; });
      job.promise.catch(() => {});   // callers that never await it must not trigger unhandled rejections
      this.jobs.set(key, job);
      this.#pump();
      return job;
    }

    /** Back to prefetch priority: nobody looks at it any more, but it is still wanted. */
    demote(key) {
      const job = this.jobs.get(key);
      if (!job || job.priority === 1) return;
      job.priority = 1;
      this.#pump();
    }

    cancel(key) {
      const job = this.jobs.get(key);
      if (!job) return false;
      job.cancelled = true;
      if (job.state === 'running') { job.ctrl.abort(); this.jobs.delete(key); }
      else this.#settle(job, null, abortError('cancelled'));
      return true;
    }

    /** Cancels every prefetch job (priority 1) whose key is not in `keep`: the reader moved on. */
    retainPrefetch(keep) {
      for (const job of [...this.jobs.values()]) if (job.priority === 1 && !keep.has(job.key)) this.cancel(job.key);
    }

    cancelAll() {
      for (const key of [...this.jobs.keys()]) this.cancel(key);
    }

    #settle(job, value, error) {
      if (this.jobs.get(job.key) === job) this.jobs.delete(job.key);   // a newer job may own the key now
      this.live.delete(job);
      job.state = 'done';
      if (error) job.reject(error); else job.resolve(value);
      this.#pump();
    }

    #best(priority) {
      let best = null;
      for (const j of this.jobs.values()) {
        if (j.state === 'queued' && j.priority === priority && (!best || j.order < best.order)) best = j;
      }
      return best;
    }

    #start(job) {
      job.state = 'running';
      this.live.add(job);
      job.ctrl = new AbortController();
      job.signal = job.ctrl.signal;
      Promise.resolve().then(() => {
        if (job.signal.aborted) throw abortError();   // pre-empted/cancelled before it began
        return this.run(job);
      }).then(
        (v) => this.#finish(job, v, null),
        (e) => this.#finish(job, null, e),
      );
    }

    #finish(job, value, error) {
      if (job.preempted && !job.cancelled && error) {          // aborted to make room: wait for another turn
        job.preempted = false;
        job.state = 'queued';
        this.#pump();
        return;
      }
      this.#settle(job, value, job.cancelled && !error ? abortError('cancelled') : error);
    }

    #pump() {
      for (;;) {
        const all = [...this.live].filter((j) => j.state === 'running' && !j.cancelled);
        if (this.live.size >= this.maxActive + 2) return;     // cancelled jobs still unwinding: do not pile up
        const visible = this.#best(0);
        if (all.length < this.maxActive) {
          const prefetchRunning = all.filter((j) => j.priority === 1).length;
          const pick = visible || (prefetchRunning < this.maxPrefetch ? this.#best(1) : null);
          if (!pick) return;
          this.#start(pick);
        } else if (visible) {
          const victim = all.filter((j) => j.priority === 1).sort((a, b) => b.order - a.order)[0];
          if (!victim) return;
          victim.preempted = true;
          victim.ctrl.abort();
          return;                                      // #finish pumps again when the victim stops
        } else return;
      }
    }
  }

  provide('scheduler.js', { Scheduler, abortError, isAbort });
})(globalThis);
