// Explicit screenshot (for canvases the page does not let us read): the service worker captures the visible tab, the
// engine translates it, and the result covers the viewport until the user scrolls or presses a key.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide, use, requireDeps } = ML;
  const { OverlayView, t } = use('snapshot.js', 'OverlayView', 't');

  const viewport = { el: { getBoundingClientRect: () => ({ left: 0, top: 0, width: innerWidth, height: innerHeight, bottom: innerHeight, right: innerWidth }) } };

  class Snapshot {
    #view = null;
    #url = null;
    #timer = 0;
    #dismissOn = () => this.dismiss();

    /**
     * @param {object} o
     * @param {object} o.bus
     * @param {Stage} o.stage
     * @param {(message:string)=>void} o.onError
     */
    constructor(o) {
      requireDeps('Snapshot', o, ['bus', 'stage', 'onError']);
      Object.assign(this, { bus: o.bus, stage: o.stage, onError: o.onError });
    }

    /** @param {boolean} hidden the original is being shown */
    async capture(hidden) {
      this.dismiss();
      let blob;
      try { blob = await this.bus.job({ mode: 'capture', priority: 0 }); } catch (e) { this.onError(e.message || t('errCapture')); return; }
      this.#url = URL.createObjectURL(blob);
      this.#view = new OverlayView(this.stage.get(), viewport);
      this.#view.setHidden(hidden);
      this.#view.setImage({ url: this.#url });
      this.#timer = setTimeout(() => {                    // not at once: the click that asked for it may still scroll
        addEventListener('scroll', this.#dismissOn, { once: true, passive: true });
        addEventListener('keydown', this.#dismissOn, { once: true });
      }, 400);
    }

    setHidden(hidden) { this.#view?.setHidden(hidden); }

    dismiss() {
      clearTimeout(this.#timer);
      removeEventListener('scroll', this.#dismissOn);
      removeEventListener('keydown', this.#dismissOn);
      this.#view?.remove();
      this.#view = null;
      if (this.#url) URL.revokeObjectURL(this.#url);
      this.#url = null;
    }
  }

  provide('snapshot.js', { Snapshot });
})(globalThis);
