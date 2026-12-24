// Content script entry and COMPOSITION ROOT: it creates every object, hands each one what it needs, and runs the
// lifecycle (commands from the service worker, engine health polling). Idempotent: loading the files twice does not
// start a second instance, and an orphaned instance (extension reloaded) shuts itself down.
//
// Who calls whom (the page is on the left, the engine far right):
//   Sources (observers) --events--> Translator.check --kinds--> PageJobs --Scheduler--> PageRunner --bus--> service worker
//   PageJobs --pageReady/pageFailed--> Translator --kind.present--> SiblingView / OverlayView (present/)
// The few back-references (events, job results) are closures over `translator`, which exists before any of them runs.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  if (ML.main && ML.main.alive()) return;
  if (ML.main) ML.main.shutdown();

  const {
    PageSettings, KindRegistry, kinds, tweaksFor, createKindEnv, ImageProbe, PageCache, ReadingOrder, Stage, Sources,
    PageRunner, PageJobs, Prefetcher, TargetBook, StatusReporter, Snapshot, Translator, BatchRunner, bus, t,
  } = ML.use('main.js', 'PageSettings', 'KindRegistry', 'kinds', 'tweaksFor', 'createKindEnv', 'ImageProbe', 'PageCache', 'ReadingOrder', 'Stage',
    'Sources', 'PageRunner', 'PageJobs', 'Prefetcher', 'TargetBook', 'StatusReporter', 'Snapshot', 'Translator', 'BatchRunner', 'bus', 't');
  if (!(kinds instanceof KindRegistry) || kinds.all.length === 0) throw new Error('manga-lens: no kind of page element is registered (content/kinds/*.js)');

  let running = false;
  let showOriginal = false;
  let dead = false;
  let epoch = 0;          // bumped by deactivate: an older `hello` answer must not switch the page on again
  let healthTimer = 0;
  let healthDelay = 2000;
  const isActive = () => running;

  // ---- the object graph
  const settings = new PageSettings();
  const stage = new Stage();
  const cache = new PageCache({ maxEntries: 24, maxBytes: 160 * 1024 * 1024 }, (e) => URL.revokeObjectURL(e.url));
  const order = new ReadingOrder();
  const targets = new TargetBook();
  let translator;         // created last; everything below that points at it only runs afterwards

  const sources = new Sources({
    kinds, settings,
    events: {
      onCheck: (el) => translator.check(el),
      onSourceChanged: (el, removed) => translator.invalidate(el, removed),
      onTreeChanged: () => translator.resync(),
      onStyleChanged: (el) => translator.restyle(el),
      onPreload: (url) => prefetcher.onPreload(url),
    },
  });
  const status = new StatusReporter({ bus, counts: () => targets.counts(), isActive });
  const env = createKindEnv({
    settings, stage, tweaks: tweaksFor(location.hostname), probe: new ImageProbe(), isNear: (el) => sources.isNear(el), onTainted: () => status.markTainted(),
    recheck: (el) => setTimeout(() => { if (running) translator.check(el); }, 0),
  });
  const runner = new PageRunner({ bus, cache, kinds, isActive });
  const jobs = new PageJobs({ runner, cache, onReady: (tg, entry) => translator.pageReady(tg, entry), onFailed: (tg, err) => translator.pageFailed(tg, err) });
  const prefetcher = new Prefetcher({ settings, kinds, env, jobs, cache, order, sources, targets, isActive });
  const snapshot = new Snapshot({ bus, stage, onError: (message) => status.setMessage(message) });
  translator = new Translator({ kinds, env, sources, cache, order, jobs, targets, status, prefetcher, snapshot, isActive, onWaiting: () => scheduleHealth() });
  settings.onChange(() => prefetcher.schedule());
  const batch = new BatchRunner({
    sources, kinds, env, targets, jobs, order, isActive,
    onProgress: (p) => status.setBatch(p),
    onDone: (summary) => bus.send({ type: 'batchDone', pages: summary.pages, errors: summary.errors }),
  });

  // ---- engine off / loading: slow, polite polling, only while this tab is visible
  function scheduleHealth() {
    if (healthTimer || !running || document.visibilityState !== 'visible') return;
    healthTimer = setTimeout(pollHealth, healthDelay);
  }

  async function pollHealth() {
    healthTimer = 0;
    if (!running || !targets.hasWaiting()) return;
    const h = await bus.send({ type: 'health' });
    if (!running) return;
    if (h?.status === 'ready') { healthDelay = 2000; translator.retry(false); return; }
    if (h?.status === 'error') { translator.failWaiting(h.message || t('errEngineLoadFailed')); return; }
    healthDelay = Math.min(5000, healthDelay + 1000);
    scheduleHealth();
  }

  // ---- lifecycle
  const onResize = () => translator.resync();
  const onPageShow = (ev) => { if (ev.persisted) sources.recheckAll(); };
  const onVisible = () => { if (document.visibilityState === 'visible' && targets.hasWaiting()) scheduleHealth(); };

  function start(msg) {
    if (running || dead) return;
    running = true;
    settings.update(msg?.settings);
    bus.watchOrphan(shutdown);
    showOriginal = !!msg?.original;
    translator.start({ original: showOriginal });
    sources.start();
    document.addEventListener('visibilitychange', onVisible);
    addEventListener('pageshow', onPageShow);
    addEventListener('resize', onResize, { passive: true });
  }

  function stop() {
    if (!running) return;
    running = false;
    batch.stop();
    clearTimeout(healthTimer); healthTimer = 0;
    document.removeEventListener('visibilitychange', onVisible);
    removeEventListener('pageshow', onPageShow);
    removeEventListener('resize', onResize);
    sources.stop();
    translator.stop();
    bus.unwatch();
  }

  /** Another output language: every translation on the page is dropped and asked for again. */
  function changeSettings(next) {
    const before = settings.target;
    settings.update(next);
    if (!running || settings.target === before) return;
    stop();
    start({ original: showOriginal });
  }

  function shutdown() {
    if (dead) return;
    stop();
    dead = true;
    try { chrome.runtime.onMessage.removeListener(onMessage); } catch { /* context already gone */ }
  }

  function onMessage(m, sender) {
    if (dead || sender.id !== chrome.runtime.id || m?.type !== 'command') return;
    switch (m.action) {
      case 'activate': start(m); if (running) translator.setOriginal(showOriginal = !!m.original); break;
      case 'deactivate': epoch++; stop(); break;
      case 'original': showOriginal = !!m.value; translator.setOriginal(showOriginal); break;
      case 'retry': translator.retry(true); break;
      case 'settings': changeSettings(m.settings); break;
      case 'clearCache': translator.clearCache(); break;
      case 'capture': translator.captureVisible(); break;
      case 'batch': if (m.run) { if (running) batch.start().catch(() => {}); } else batch.stop(); break;
    }
  }

  ML.main = { alive: () => !dead && !bus.dead(), shutdown };
  chrome.runtime.onMessage.addListener(onMessage);

  // Ask once whether this tab is activated (reload, navigation inside the origin, auto-enable for the site).
  // (retried: the worker may be waking up when the page loads, and a frame that misses its answer would stay off for good)
  (async () => {
    for (let i = 0; i < 4 && !dead; i++) {
      const seen = epoch;
      const r = await bus.send({ type: 'hello' });
      if (r) { if (r.active && !dead && seen === epoch) start(r); return; }
      await new Promise((ok) => setTimeout(ok, 400 * (i + 1)));
    }
  })();
})(globalThis);
