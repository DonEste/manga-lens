// What the popup is told about this page: counts, hosts that need permission, a canvas that cannot be read, the last
// message. Reports are coalesced (at most one every 300 ms) and only sent while the page is switched on.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, requireDeps } = ML;

  class StatusReporter {
    /**
     * @param {object} o
     * @param {object} o.bus
     * @param {() => object} o.counts        {translated, working, errors, waiting}
     * @param {() => boolean} o.isActive
     */
    constructor(o) {
      requireDeps('StatusReporter', o, ['bus', 'counts', 'isActive']);
      Object.assign(this, { bus: o.bus, counts: o.counts, isActive: o.isActive });
      this.missing = new Set();      // host patterns without permission
      this.tainted = false;          // a canvas could not be read
      this.message = '';
      this.batch = null;             // progress of "translate everything" (batch.js)
      this.timer = 0;
    }

    addMissing(pattern) { this.missing.add(pattern); }

    markTainted() { this.tainted = true; this.schedule(); }

    setMessage(message) { this.message = message; this.schedule(); }

    /** Progress of "translate everything"; a run that ends after translation was switched off reports nothing. */
    setBatch(progress) { if (!this.isActive()) return; this.batch = progress; this.schedule(); }

    /** Forgets what went wrong (before trying again). */
    clearIssues() { this.message = ''; this.missing.clear(); }

    schedule() {
      if (this.timer || !this.isActive()) return;
      this.timer = setTimeout(() => {
        this.timer = 0;
        this.bus.send({ type: 'status', ...this.counts(), missingHosts: [...this.missing], tainted: this.tainted, message: this.message, batch: this.batch });
      }, 300);
    }

    stop() {
      clearTimeout(this.timer);
      this.timer = 0;
      this.clearIssues();
      this.tainted = false;
      this.batch = null;
    }
  }

  provide('status.js', { StatusReporter });
})(globalThis);
