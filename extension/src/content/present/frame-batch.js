// Layout work for many presentations, done once per frame and without layout thrashing: every item first READS what it
// needs (measure), then everybody WRITES (commit); items that must check what the browser really drew do that in a
// second read phase (verify) followed by small writes (correct). Items implement the Presentation interface
// (see present/layer.js); verify/correct are optional.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  class FrameBatch {
    #pending = new Set();
    #raf = 0;

    /** Asks for the item to be laid out in the next frame (asking again before then changes nothing). */
    request(item) {
      this.#pending.add(item);
      if (!this.#raf) this.#raf = requestAnimationFrame(() => this.flush());
    }

    forget(item) { this.#pending.delete(item); }

    clear() {
      cancelAnimationFrame(this.#raf);
      this.#raf = 0;
      this.#pending.clear();
    }

    flush() {
      this.#raf = 0;
      const items = [...this.#pending];
      this.#pending.clear();
      const each = (fn) => { for (let i = 0; i < items.length; i++) { try { fn(items[i], i); } catch { /* one broken item must not stop the others */ } } };
      const measured = [], verified = [];
      each((item, i) => { measured[i] = item.measure(); });
      each((item, i) => item.commit(measured[i]));
      each((item, i) => { verified[i] = item.verify?.(); });
      each((item, i) => item.correct?.(verified[i]));
    }
  }

  provide('present/frame-batch.js', { FrameBatch });
})(globalThis);
