// Work queue that is drained in idle slices, so that walking a huge page never blocks it.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  class IdleQueue {
    #items = [];
    #handle = 0;

    /** @param {(item:any)=>void} process */
    constructor(process) { this.process = process; }

    push(item) { this.#items.push(item); }

    start() {
      if (this.#handle || !this.#items.length) return;
      const run = (deadline) => {
        this.#handle = 0;
        const t0 = performance.now();
        while (this.#items.length && (deadline?.timeRemaining ? deadline.timeRemaining() > 2 : performance.now() - t0 < 8)) {
          this.process(this.#items.pop());
        }
        this.start();
      };
      this.#handle = self.requestIdleCallback ? requestIdleCallback(run, { timeout: 500 }) : setTimeout(run, 16);
    }

    clear() {
      if (this.#handle) (self.cancelIdleCallback || clearTimeout)(this.#handle);
      this.#handle = 0;
      this.#items = [];
    }
  }

  provide('idle-queue.js', { IdleQueue });
})(globalThis);
