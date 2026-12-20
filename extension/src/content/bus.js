// Messaging with the service worker: one-off messages, one Port per job, and orphan detection
// (after the extension is reloaded or updated this script must switch itself off without errors).
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;
  const CHUNK = 768 * 1024;
  const PING_MS = 20000;   // keeps the service worker alive during a long job (it sleeps after 30 s without events)

  const fromBase64 = (b64) => {
    const s = atob(b64);
    const u8 = new Uint8Array(s.length);
    for (let i = 0; i < s.length; i++) u8[i] = s.charCodeAt(i);
    return u8;
  };
  const toBase64 = (u8) => {
    let s = '';
    for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
    return btoa(s);
  };

  class JobError extends Error {
    constructor(code, message, extra = {}) {
      super(message);
      this.code = code;
      this.wait = !!extra.wait;
      this.pattern = extra.pattern;
    }
  }

  const t = (key, subs) => { try { return chrome.i18n.getMessage(key, subs) || key; } catch { return key; } };
  const dead = () => { try { return !chrome.runtime?.id; } catch { return true; } };

  let onOrphan = () => {};
  let framePort = null;
  let framePortWanted = false;

  async function send(msg) {
    try {
      return await chrome.runtime.sendMessage(msg);
    } catch (e) {
      if (dead() || /context invalidated/i.test(String(e?.message))) onOrphan();
      return null;
    }
  }

  /** A Port that only exists so we notice when the extension goes away (its disconnect fires on reload). */
  function watchOrphan(callback) {
    onOrphan = callback;
    framePortWanted = true;
    if (framePort) return;
    try {
      framePort = chrome.runtime.connect({ name: 'frame' });
      framePort.onDisconnect.addListener(() => {
        framePort = null;
        try { void chrome.runtime.lastError; } catch { /* dead context */ }
        // Extension removed/reloaded: the context dies a moment after the port. Otherwise the worker merely went to sleep: reconnect.
        let tries = 0;
        const settle = () => {
          if (dead()) return onOrphan();
          if (++tries < 4) return void setTimeout(settle, 250 * tries);
          if (onOrphan !== null && framePortWanted) watchOrphan(onOrphan);
        };
        settle();
      });
    } catch { callback(); }
  }

  function unwatch() {
    framePortWanted = false;
    try { framePort?.disconnect(); } catch { /* closed */ }
    framePort = null;
  }

  /**
   * Runs one job. spec: {mode:'url'|'bytes'|'source'|'capture', url?, blob?, page?, priority?, order?}.
   * Resolves to a Blob (translated image, or the original for mode 'source'). Aborting `signal` closes the Port,
   * which makes the service worker abort the download/engine request.
   */
  function job(spec, signal) {
    return new Promise((resolve, reject) => {
      if (signal?.aborted) return reject(new DOMException('aborted', 'AbortError'));
      let port;
      try { port = chrome.runtime.connect({ name: 'job' }); } catch { onOrphan(); return reject(new DOMException('orphan', 'AbortError')); }
      const parts = [];
      let mime = 'image/webp';
      let settled = false;
      const ping = setInterval(() => { try { port.postMessage({ type: 'ping' }); } catch { /* closed */ } }, PING_MS);
      const finish = (fn, v) => {
        if (settled) return;
        settled = true;
        clearInterval(ping);
        signal?.removeEventListener('abort', onAbort);
        try { port.disconnect(); } catch { /* closed */ }
        fn(v);
      };
      const onAbort = () => finish(reject, new DOMException('aborted', 'AbortError'));
      signal?.addEventListener('abort', onAbort, { once: true });

      port.onMessage.addListener((m) => {
        if (m.type === 'head') mime = String(m.mime || mime);
        else if (m.type === 'chunk') parts.push(fromBase64(m.b64));
        else if (m.type === 'done') finish(resolve, new Blob(parts, { type: mime }));
        else if (m.type === 'error') finish(reject, new JobError(m.code, m.message, { wait: m.wait, pattern: m.pattern }));
      });
      port.onDisconnect.addListener(() => {
        try { void chrome.runtime.lastError; } catch { /* dead context */ }
        if (dead()) { settled = true; clearInterval(ping); onOrphan(); return; }
        finish(reject, new JobError('interrupted', t('errInterrupted')));
      });
      try {
        port.postMessage({
          type: 'job', mode: spec.mode, url: spec.url, page: spec.page, priority: spec.priority ?? 0, order: spec.order ?? 0,
          mime: spec.blob?.type,
        });
        if (spec.blob) sendBytes(port, spec.blob, () => settled).catch(() => {});
      } catch { finish(reject, new JobError('interrupted', t('errInterrupted'))); }
    });
  }

  async function sendBytes(port, blob, isDone) {
    for (let i = 0; i < blob.size; i += CHUNK) {
      if (isDone()) return;
      port.postMessage({ type: 'chunk', b64: toBase64(new Uint8Array(await blob.slice(i, i + CHUNK).arrayBuffer())) });
    }
    if (!isDone()) port.postMessage({ type: 'end' });
  }

  provide('bus.js', { bus: { send, job, watchOrphan, unwatch, dead }, JobError, t });
})(globalThis);
