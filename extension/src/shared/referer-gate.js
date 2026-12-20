// A Referer rule is global for a host (requests made by the service worker carry no tab id), so downloads
// of the same host with different Referers are serialised: holders with the same Referer share the rule,
// a different Referer waits until the current holders finish. The rule only exists while someone holds it.
export class RefererGate {
  #hosts = new Map();   // host -> {referer, holders, queue: [{referer, resolve}]}
  #apply;
  #remove;
  #chain = Promise.resolve();   // apply/remove run in call order, so a late remove never undoes a new apply

  /** @param {(host:string, referer:string)=>Promise<void>} apply  @param {(host:string)=>Promise<void>} remove */
  constructor(apply, remove) {
    this.#apply = (h, r) => this.#serial(() => apply(h, r));
    this.#remove = (h) => this.#serial(() => remove(h));
  }

  #serial(fn) {
    const p = this.#chain.then(fn);
    this.#chain = p.catch(() => {});
    return p;
  }

  /** Resolves to a `release` function once the rule for (host, referer) is in place. */
  async acquire(host, referer, signal) {
    host = host.toLowerCase();
    let h = this.#hosts.get(host);
    if (!h) { h = { referer: null, holders: 0, queue: [] }; this.#hosts.set(host, h); }
    if (h.holders > 0 && h.referer !== referer) {
      await new Promise((resolve, reject) => {
        const w = { referer, resolve };
        h.queue.push(w);
        signal?.addEventListener('abort', () => {
          const i = h.queue.indexOf(w);
          if (i >= 0) { h.queue.splice(i, 1); reject(new DOMException('aborted', 'AbortError')); }
        }, { once: true });
      });
      // `release` handed us the slot already counted (holders and referer set)
      return this.#releaser(host, h);
    }
    h.holders++;
    if (h.referer !== referer) {
      h.referer = referer;
      h.ready = this.#apply(host, referer);
    }
    try { await h.ready; } catch (e) { h.holders--; h.referer = null; h.ready = null; this.#cleanup(host, h); throw e; }
    return this.#releaser(host, h);
  }

  #releaser(host, h) {
    let done = false;
    return async () => {
      if (done) return;
      done = true;
      h.holders--;
      if (h.holders > 0) return;
      if (h.queue.length) {
        const next = h.queue.shift();
        h.referer = next.referer;
        h.holders = 1;
        const same = [];
        while (h.queue.length && h.queue[0].referer === next.referer) same.push(h.queue.shift());
        h.holders += same.length;
        h.ready = this.#apply(host, next.referer);
        try { await h.ready; } catch { /* the waiters' fetch will fail on its own */ }
        next.resolve();
        for (const w of same) w.resolve();
        return;
      }
      h.referer = null;
      this.#cleanup(host, h);
      try { await this.#remove(host); } catch { /* rule already gone */ }
    };
  }

  #cleanup(host, h) {
    if (h.holders === 0 && h.queue.length === 0 && this.#hosts.get(host) === h) this.#hosts.delete(host);
  }
}
