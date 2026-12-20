// Priority semaphore: at most `max` holders; waiters leave in order of lowest `priority`, then oldest.
export class Semaphore {
  #max;
  #inUse = 0;
  #seq = 0;
  #waiting = [];

  constructor(max) {
    this.#max = max;
  }

  get active() { return this.#inUse; }
  get waiting() { return this.#waiting.length; }

  /** Resolves to a `release` function. Rejects with AbortError if `signal` aborts first. */
  acquire(priority = 0, signal) {
    return new Promise((resolve, reject) => {
      if (signal?.aborted) return reject(new DOMException('aborted', 'AbortError'));
      let released = false;
      const release = () => {
        if (released) return;
        released = true;
        this.#inUse--;
        this.#next();
      };
      if (this.#inUse < this.#max && this.#waiting.length === 0) {
        this.#inUse++;
        return resolve(release);
      }
      const w = { priority, seq: this.#seq++, enter: () => resolve(release), onAbort: null };
      w.onAbort = () => {
        const i = this.#waiting.indexOf(w);
        if (i >= 0) this.#waiting.splice(i, 1);
        reject(new DOMException('aborted', 'AbortError'));
      };
      signal?.addEventListener('abort', w.onAbort, { once: true });
      this.#waiting.push(w);
    });
  }

  #next() {
    while (this.#inUse < this.#max && this.#waiting.length) {
      let best = 0;
      for (let i = 1; i < this.#waiting.length; i++) {
        const a = this.#waiting[i], b = this.#waiting[best];
        if (a.priority < b.priority || (a.priority === b.priority && a.seq < b.seq)) best = i;
      }
      const [w] = this.#waiting.splice(best, 1);
      this.#inUse++;
      w.enter();
    }
  }
}
