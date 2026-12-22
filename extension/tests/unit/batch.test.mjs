// "Translate everything" (batch-plan.js, batch.js, PageJobs.batch), pages cut into strips (stitch-plan.js,
// kinds/tiled.js), the popup helpers and the status cleaning. No browser: small fakes stand for the page.
import test from 'node:test';
import assert from 'node:assert/strict';
import { load, loadContent } from './helpers.mjs';

class FakeKeyboardEvent {
  constructor(type, init) { Object.assign(this, init, { type }); }
}
const tainted = { getContext: () => ({ drawImage() {} }), toBlob() { throw new Error('SecurityError'); } };
const stubs = {
  innerWidth: 1000, innerHeight: 800, chrome: { i18n: { getMessage: (k) => k } }, KeyboardEvent: FakeKeyboardEvent,
  document: { createElement: () => tainted },
};
const ML = await loadContent({ stubs });
const tick = () => new Promise((r) => setTimeout(r, 0));
const box = (left, top, width, height) => ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top });

// ------------------------------------------------------------------ pure decisions
test('page numbers come from the fragment first, then from the path and query', () => {
  assert.equal(ML.pageNumber('https://hitomi.la/reader/4422853.html#12'), 12);
  assert.equal(ML.pageNumber('https://vw.mangaz.com/virgo/view/195451/i:8'), 8);
  assert.equal(ML.pageNumber('https://x.example/read?chapter=3&page=41'), 41);
  assert.equal(ML.pageNumber('https://www.cmoa.jp/bib/speedreader/'), null);
  assert.equal(ML.pageNumber('not a url'), null);
});

test('going back is only known when both URLs carry a page number', () => {
  assert.equal(ML.wentBack('https://r.example/r.html#2', 'https://r.example/r.html#1'), true);
  assert.equal(ML.wentBack('https://r.example/r.html#2', 'https://r.example/r.html#3'), false);
  assert.equal(ML.wentBack('https://r.example/a', 'https://r.example/b'), false);
});

test('mode: pages under the screen mean a scrolling reader', () => {
  assert.equal(ML.chooseMode({ below: 0 }), 'paged');
  assert.equal(ML.chooseMode({ below: 1 }), 'paged');
  assert.equal(ML.chooseMode({ below: 2 }), 'scroll');
});

test('a page changed when the URL or the pictures on screen are different', () => {
  const s = (url, ...keys) => ({ url, keys });
  assert.equal(ML.pageChanged(s('u', 'a'), s('u', 'a')), false);
  assert.equal(ML.pageChanged(s('u', 'a'), s('v', 'a')), true);
  assert.equal(ML.pageChanged(s('u', 'a'), s('u', 'b')), true);
  assert.equal(ML.pageChanged(s('u', 'a', 'b'), s('u', 'b')), true);
  assert.equal(ML.pageChanged(s('u', 'a'), s('v')), false, 'nothing on screen yet: not a change');
  assert.equal(ML.nothingNew(['a', 'b'], new Set(['a', 'b', 'c'])), true);
  assert.equal(ML.nothingNew(['a', 'd'], new Set(['a'])), false);
  assert.equal(ML.nothingNew([], new Set(['a'])), false);
  assert.equal(ML.opposite('left'), 'right');
  assert.equal(ML.KEYS.left.keyCode, 37);
});

test('strips: stacked without gaps, same width, page proportions', () => {
  const strip = (top, height = 258, o = {}) => ({ left: 23, top, width: 490, height, nw: 1078, nh: 568, ...o });
  assert.deepEqual(ML.stackOrder([strip(510), strip(0), strip(255)]), [1, 2, 0]);
  assert.deepEqual(ML.stackOrder([strip(0), strip(259.5)]), [0, 1], 'rounding between strips is fine');
  assert.equal(ML.stackOrder([strip(0)]), null, 'one image is not a page in strips');
  assert.equal(ML.stackOrder([strip(0), strip(300)]), null, 'gap');
  assert.equal(ML.stackOrder([strip(0), strip(200)]), null, 'overlap');
  assert.equal(ML.stackOrder([strip(0), strip(258, 258, { left: 600 })]), null, 'side by side (a two-page spread)');
  assert.equal(ML.stackOrder([strip(0), strip(258, 258, { nw: 900 })]), null, 'different natural widths');
  assert.equal(ML.stackOrder([strip(0), strip(258, 258, { nw: 0 })]), null, 'not loaded');
  assert.equal(ML.stackOrder(Array.from({ length: 9 }, (_, i) => strip(i * 258))), null, 'too many');
  assert.equal(ML.stackOrder(Array.from({ length: 5 }, (_, i) => strip(i * 258))), null, 'too tall for one page: a long strip');
  assert.deepEqual(ML.layoutOrder([strip(258, 258, { nw: 0 }), strip(0, 258, { nw: 0 })]), [1, 0], 'layout alone works before loading');
  assert.equal(ML.layoutOrder([strip(0), strip(264)]), null, 'a strip with margins is not one page');
  assert.deepEqual(ML.unionRect([box(10, 0, 100, 50), box(10, 50, 100, 60)]), box(10, 0, 100, 110));
});

// ------------------------------------------------------------------ tiled kind
function stripsPage({ tops = [0, 255, 510], left = 23, src = 'blob:p', complete = true } = {}) {
  const imgs = tops.map((top, i) => {
    const img = { localName: 'img', complete, naturalWidth: 1078, naturalHeight: 568, currentSrc: `${src}${i}`, getBoundingClientRect: () => box(left, top, 490, 258) };
    const wrap = { localName: 'div', children: [img], getElementsByTagName: () => [img] };
    img.parentElement = wrap;
    return { img, wrap };
  });
  const container = { localName: 'div', children: imgs.map((x) => x.wrap), getElementsByTagName: () => imgs.map((x) => x.img), parentElement: null };
  for (const x of imgs) x.wrap.parentElement = container;
  return imgs.map((x) => x.img);
}

test('kinds: the tiled kind is tried before plain images', () => {
  assert.deepEqual(ML.kinds.all.map((k) => k.name), ['tiled', 'image', 'canvas', 'background']);
  const [first] = stripsPage();
  assert.equal(ML.kinds.of(first).name, 'tiled');
  assert.equal(ML.kinds.of({ localName: 'img', parentElement: null }).name, 'image');
});

test('tiled: the first strip stands for the page, the others ask for it to be checked', () => {
  const tiled = ML.kinds.get('tiled');
  const [a, b, c] = stripsPage();
  const rechecked = [];
  const env = { recheck: (el) => rechecked.push(el) };
  const id = tiled.identify(a, env);
  assert.equal(id.key, 's:blob:p0|blob:p1|blob:p2');
  assert.deepEqual(id.tiles, [a, b, c]);
  assert.equal(tiled.identify(b, env), null);
  assert.equal(tiled.identify(c, env), null);
  assert.deepEqual(rechecked, [a, a]);
});

test('tiled: waits while a strip loads; images that are not stacked behave as plain images', () => {
  const tiled = ML.kinds.get('tiled');
  const [loading] = stripsPage({ complete: false });
  assert.equal(tiled.identify(loading, { recheck() {} }), ML.NOT_READY);
  const [lazy] = stripsPage({ tops: [0, 846, 1692], complete: false });   // a lazy vertical strip with gaps: never waits
  assert.deepEqual(tiled.identify(lazy, { recheck() {} }), ML.NOT_READY, 'plain image kind: not loaded yet');
  assert.equal(ML.kinds.get('tiled').eligible(lazy, { eligible: () => 'plain', isNear: () => true, settings: { minSize: 1 } }), 'plain');
  const [spreadLeft] = stripsPage({ tops: [0, 0] });          // structurally similar, but side by side
  spreadLeft.parentElement.parentElement.getElementsByTagName = () => [spreadLeft, { ...spreadLeft, getBoundingClientRect: () => box(600, 0, 490, 258) }];
  assert.deepEqual(tiled.identify(spreadLeft, { recheck() {} }), { key: 'blob:p0' }, 'plain image identity');
});

test('tiled: eligibility is measured on the whole page, not on one strip', () => {
  const tiled = ML.kinds.get('tiled');
  const [a] = stripsPage();
  const env = { isNear: () => true, settings: { minSize: 300 }, eligible: () => false };
  assert.equal(tiled.eligible(a, env), true, 'one strip is 258 px high, the page 768 px');
  assert.equal(tiled.eligible(a, { ...env, isNear: () => false }), false);
  assert.equal(tiled.eligible(a, { ...env, settings: { minSize: 800 } }), false);
});

test('tiled: strips from another site that the page cannot read report a tainted canvas', async () => {
  const tiled = ML.kinds.get('tiled');
  const [a] = stripsPage();
  let markedTainted = false;
  const env = { recheck() {}, markTainted: () => { markedTainted = true; } };
  assert.equal(await tiled.read(a, tiled.identify(a, env), env), null);
  assert.equal(markedTainted, true);
});

test('registry: `before` puts a kind ahead of another one, and needs it to exist', () => {
  const r = new ML.KindRegistry();
  const k = (name) => ({ name, matches: () => true, identify: () => null, read: () => null, present: () => ({}) });
  r.register(k('a'));
  r.register(k('b'));
  r.register(k('a2'), { before: 'a' });
  assert.deepEqual(r.all.map((x) => x.name), ['a2', 'a', 'b']);
  assert.throws(() => r.register(k('z'), { before: 'nope' }), /must come before "nope"/);
});

// ------------------------------------------------------------------ PageJobs.batch
function jobsWith(run) {
  const cache = new ML.PageCache({ maxEntries: 8, maxBytes: 1e9 }, () => {});
  const runner = { run: (job, spec) => run(job, spec, cache) };
  const jobs = new ML.PageJobs({ runner, cache, onReady: (t, e) => cache.retain(e), onFailed: () => {} });
  return { jobs, cache };
}

test('PageJobs.batch: pages in order, one at a time, true when done, false when failed, cached ones at once', async () => {
  const started = [];
  const j = jobsWith(async (job, spec, cache) => {
    started.push(spec.pageKey);
    if (spec.pageKey === 'bad') throw new Error('engine');
    return cache.put(spec.pageKey, { bytes: 1 }, { retain: true });
  });
  j.cache.put('cached', { bytes: 1 });
  const results = await Promise.all(j.jobs.batch(['p1', 'cached', 'bad', 'p2'].map((pageKey) => ({ pageKey }))));
  assert.deepEqual(results, [true, true, false, true]);
  assert.deepEqual(started, ['p1', 'bad', 'p2']);
  assert.equal(j.jobs.batchKeys.size, 0, 'nothing left behind');
});

test('PageJobs.batch: prefetch planning does not cancel batch pages; cancelBatch does', async () => {
  // a page that only ends when it is aborted, as the real runner does
  const j = jobsWith((job) => new Promise((_, reject) => job.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))));
  const waits = j.jobs.batch([{ pageKey: 'b1' }, { pageKey: 'b2' }]);
  await tick();
  j.jobs.prefetch([]);                                       // the reader moved: prefetch of anything else is dropped
  assert.equal(j.jobs.has('b2'), true);
  j.jobs.cancelBatch();
  assert.equal(j.jobs.has('b1'), false);
  assert.equal(j.jobs.has('b2'), false);
  assert.deepEqual(await Promise.all(waits), [false, false]);
});

// ------------------------------------------------------------------ BatchRunner, paged readers
/**
 * A reader showing one page at a time. `forward` is the key that turns to the next page; the URL keeps the page number
 * (`#n`) unless `numbered` is false. Translation takes `delay` polls per page.
 */
function reader({ pages = 5, start = 1, forward = 'ArrowLeft', numbered = true, wrap = false, delay = 1 } = {}) {
  const r = { index: start - 1, presses: [], polls: 0 };
  const el = { getBoundingClientRect: () => box(100, 0, 600, 800) };
  const key = () => `page-${r.index + 1}`;
  const readyAt = new Map();
  const kind = { identify: () => ({ key: key() }), eligible: () => true };
  r.runner = (over = {}) => new ML.BatchRunner({
    sources: { orderedElements: () => [el] },
    kinds: { of: () => kind },
    env: { settings: { minSize: 300 } },
    targets: { get: () => { if (!readyAt.has(key())) readyAt.set(key(), r.polls + delay); return { key: key(), phase: r.polls >= readyAt.get(key()) ? 'ready' : 'working' }; } },
    jobs: { cancelBatch() {}, batch: () => [] },
    order: {},
    isActive: () => true,
    onProgress: (p) => { r.last = p; },
    onDone: (s) => { r.done = s; },
    page: {
      url: () => (numbered ? `https://r.example/read#${r.index + 1}` : 'https://r.example/read'),
      keyTarget: () => ({
        dispatchEvent: (ev) => {
          if (ev.type !== 'keydown') return;
          r.presses.push(ev.key);
          const back = forward === 'ArrowLeft' ? 'ArrowRight' : 'ArrowLeft';
          if (ev.key === forward) r.index = r.index + 1 < pages ? r.index + 1 : (wrap ? 0 : r.index);
          else if (ev.key === back) r.index = Math.max(0, r.index - 1);
        },
      }),
      sleep: async (ms) => { r.polls++; r.clock = (r.clock ?? 0) + ms; await new Promise((ok) => setImmediate(ok)); },
      now: () => r.clock ?? 0,
    },
    ...over,
  });
  return r;
}

test('batch, paged: turns with the left arrow until the last page, then reports and plays the sound', async () => {
  const r = reader({ pages: 4 });
  const summary = await r.runner().start();
  assert.equal(summary.mode, 'paged');
  assert.equal(summary.pages, 4);
  assert.equal(summary.stopped, false);
  assert.equal(r.done.pages, 4, 'onDone (the sound) is called');
  assert.ok(r.presses.every((k) => k === 'ArrowLeft'));
  assert.equal(r.index, 3);
  assert.equal(r.last.running, false);
});

test('batch, paged: a reader that goes forward with the right arrow is detected from its page number', async () => {
  const r = reader({ pages: 5, start: 3, forward: 'ArrowRight' });
  const summary = await r.runner().start();
  assert.equal(r.presses[0], 'ArrowLeft', 'tries the usual key first');
  assert.ok(r.presses.slice(1).every((k) => k === 'ArrowRight'));
  assert.equal(r.index, 4, 'reached the last page');
  assert.equal(summary.pages, 3, 'pages 3 to 5 (page 2 was only passed through)');
});

test('batch, paged: waits for each page to be translated before turning', async () => {
  const r = reader({ pages: 3, delay: 5 });
  const turnsAt = [];
  const runner = r.runner({ onProgress: () => turnsAt.push(r.polls) });
  await runner.start();
  assert.equal(r.done.pages, 3);
  assert.ok(r.polls >= 15, `polled ${r.polls} times`);
});

test('batch, paged: a reader that goes round to the first page stops there', async () => {
  const r = reader({ pages: 3, wrap: true, numbered: false });
  const summary = await r.runner().start();
  assert.equal(summary.pages, 3);
  assert.equal(r.presses.length, 3);
});

test('batch, paged: stop() ends it without the sound; a second start while running does nothing', async () => {
  const r = reader({ pages: 50, delay: 3 });
  const runner = r.runner();
  const done = runner.start();
  assert.equal(await runner.start(), null);
  await tick();
  runner.stop();
  const summary = await done;
  assert.equal(summary.stopped, true);
  assert.equal(r.done, undefined);
});

test('batch, paged: switching translation off stops it', async () => {
  const r = reader({ pages: 50, delay: 2 });
  let active = true;
  const runner = r.runner({ isActive: () => active });
  const done = runner.start();
  await tick();
  active = false;
  assert.equal((await done).stopped, true);
});

// ------------------------------------------------------------------ BatchRunner, scrolling readers
test('batch, scroll: every page under the screen is queued in order and counted', async () => {
  const els = [0, 900, 1800, 2700].map((top, i) => ({ i, getBoundingClientRect: () => box(0, top, 700, 900) }));
  const asked = [];
  const outcome = [true, true, false, true];
  const runner = new ML.BatchRunner({
    sources: { orderedElements: () => els },
    kinds: { of: () => ({ prefetchCandidate: (el) => `https://cdn.example/${el.i}.jpg` }) },
    env: { settings: { minSize: 300 } },
    targets: { get: () => null },
    jobs: { batch: (specs) => { asked.push(...specs); return specs.map((_, i) => Promise.resolve(outcome[i])); }, cancelBatch() {} },
    order: { assignInDocument: (url, el) => el.i },
    isActive: () => true,
    onProgress: () => {},
    onDone: () => {},
  });
  const summary = await runner.start();
  assert.equal(summary.mode, 'scroll');
  assert.deepEqual(asked.map((s) => [s.pageKey, s.page, s.mode]), [0, 1, 2, 3].map((i) => [`u:https://cdn.example/${i}.jpg`, i, 'url']));
  assert.deepEqual([summary.pages, summary.errors, summary.total], [3, 1, 4]);
});

// ------------------------------------------------------------------ popup and status helpers
test('popup: the Translate everything button and its progress line', async () => {
  const { batchView } = await load('shared/engine-ui.js');
  assert.deepEqual(batchView(false, null), { button: null, text: null, args: [] });
  assert.deepEqual(batchView(true, null), { button: 'btnBatch', text: null, args: [] });
  assert.deepEqual(batchView(true, { running: true, mode: 'paged', pages: 3, total: 0, errors: 0 }), { button: 'btnBatchStop', text: 'batchPaged', args: [3] });
  assert.deepEqual(batchView(true, { running: true, mode: 'scroll', pages: 3, total: 9, errors: 0 }), { button: 'btnBatchStop', text: 'batchScroll', args: [3, 9] });
  assert.deepEqual(batchView(true, { running: false, mode: 'paged', pages: 7, total: 0, errors: 0 }), { button: 'btnBatch', text: 'batchDone', args: [7, 0] });
  assert.deepEqual(batchView(true, { running: false, mode: 'paged', pages: 7, total: 0, errors: 2 }), { button: 'btnBatch', text: 'batchDoneErrors', args: [7, 2] });
});

test('status: batch progress from a content script is cleaned, and the running one wins in the aggregate', async () => {
  const { cleanBatch, aggregate } = await load('shared/status.js');
  assert.equal(cleanBatch(null), null);
  assert.deepEqual(cleanBatch({ running: 'yes', mode: '<b>', pages: -1, total: 2.5, errors: 1e9, extra: 1 }),
    { running: false, mode: 'paged', pages: 0, total: 0, errors: 100000 });
  const running = { running: true, mode: 'paged', pages: 2, total: 0, errors: 0 };
  assert.deepEqual(aggregate([{ batch: { ...running, running: false } }, { batch: running }, {}]).batch, running);
  assert.equal(aggregate([{}]).batch, null);
});

test('sound: a short falling thump', async () => {
  const { thumpEnvelope, THUMP } = await load('shared/sound.js');
  const e = thumpEnvelope(10);
  assert.equal(e.start, 10);
  assert.ok(e.end - e.start <= 0.6);
  assert.ok(THUMP.from > THUMP.to && THUMP.peak <= 1);
});

// ------------------------------------------------------------------ fixes from the review
test('batch, paged: started on the first page of a left-to-right reader, it tries the other arrow', async () => {
  const r = reader({ pages: 4, start: 1, forward: 'ArrowRight' });
  const summary = await r.runner().start();
  assert.equal(r.presses[0], 'ArrowLeft');
  assert.ok(r.presses.slice(1).every((k) => k === 'ArrowRight'));
  assert.equal(r.index, 3, 'reached the last page');
  assert.equal(summary.pages, 4);
});

test('batch, paged: pictures the translator never takes do not hold it for minutes, and are not counted', async () => {
  const r = reader({ pages: 3 });
  const summary = await r.runner({ targets: { get: () => null } }).start();
  assert.equal(summary.pages, 0, 'nothing was translated');
  assert.ok(r.clock < 60_000, `took ${r.clock} ms of page time`);
});

test('batch, paged: a picture that never finishes loading (tainted canvas) does not hold it either', async () => {
  const r = reader({ pages: 2 });
  const summary = await r.runner({ kinds: { of: () => ({ identify: () => ML.NOT_READY, eligible: () => true }) } }).start();
  assert.equal(summary.pages, 0);
  assert.ok(r.clock < 60_000, `took ${r.clock} ms of page time`);
});

test('PageJobs: a batch page that a visible picture joined and left goes back to the batch instead of being cancelled', async () => {
  const j = jobsWith((job) => new Promise((_, reject) => job.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))));
  j.jobs.batch([{ pageKey: 'b1' }]);
  const target = { pageKey: 'b1' };
  j.jobs.request({ pageKey: 'b1' }, target, 0);
  assert.equal(j.jobs.scheduler.get('b1').priority, 0, 'promoted while shown');
  j.jobs.drop(target);
  assert.equal(j.jobs.has('b1'), true, 'still wanted by the batch');
  assert.equal(j.jobs.scheduler.get('b1').priority, 1);
  const other = { pageKey: 'v1' };
  j.jobs.request({ pageKey: 'v1' }, other, 0);
  j.jobs.drop(other);
  assert.equal(j.jobs.has('v1'), false, 'a page only the screen wanted is cancelled');
  j.jobs.cancelBatch();
});

test('tiled: a strip is never prefetched on its own, also while its page is still loading', () => {
  const tiled = ML.kinds.get('tiled');
  const env = { tweaks: { lazyUrl: (el) => el.currentSrc }, settings: { minSize: 100 } };
  const [loading] = stripsPage({ complete: false });
  assert.equal(tiled.prefetchCandidate(loading, env), null);
  const [loaded] = stripsPage();
  assert.equal(tiled.prefetchCandidate(loaded, env), null);
});

test('image: a lazy picture whose box looks like a webtoon strip is left for when it is shown', () => {
  const image = ML.kinds.get('image');
  const env = { tweaks: { lazyUrl: () => 'https://cdn.example/1.jpg' }, settings: { minSize: 300 } };
  const lazy = (w, h) => ({ complete: false, naturalWidth: 0, getBoundingClientRect: () => box(0, 2000, w, h) });
  assert.equal(image.prefetchCandidate(lazy(700, 1000), env), 'https://cdn.example/1.jpg');
  assert.equal(image.prefetchCandidate(lazy(700, 9000), env), null);
});

test('status: progress of a run that ends after translation was switched off is dropped', () => {
  let active = true;
  const sent = [];
  const s = new ML.StatusReporter({ bus: { send: (m) => sent.push(m) }, counts: () => ({}), isActive: () => active });
  s.setBatch({ running: true, pages: 1 });
  assert.deepEqual(s.batch, { running: true, pages: 1 });
  s.stop();
  active = false;
  s.setBatch({ running: false, pages: 5 });
  assert.equal(s.batch, null);
});
