import test from 'node:test';
import assert from 'node:assert/strict';
import { load, loadContent } from './helpers.mjs';

const tainted = { getContext: () => ({ drawImage() {}, getImageData() { throw new Error('SecurityError'); } }) };
const stubs = { innerWidth: 1000, innerHeight: 800, chrome: { i18n: { getMessage: (k) => k } }, document: { createElement: () => tainted } };
const ML = await loadContent({ stubs });
const tick = () => new Promise((r) => setTimeout(r, 0));
const rect = { left: 0, top: 0, right: 600, bottom: 800, width: 600, height: 800 };

// ------------------------------------------------------------------ wiring
test('wiring: a missing or misordered file fails with a message that names the file and what it lacks', async () => {
  const { CONTENT_FILES } = await load('background/content-files.js');
  const all = CONTENT_FILES.filter((f) => f !== 'content/main.js');
  await assert.rejects(loadContent({ files: ['content/wiring.js', 'content/prefetcher.js'], stubs }), /prefetcher\.js needs .*planPrefetch.*content-files\.js/);
  const early = ['content/wiring.js', 'content/kinds/image.js', ...all.filter((f) => f !== 'content/wiring.js')];
  await assert.rejects(loadContent({ files: early, stubs }), /kinds\/image\.js needs .*kinds/);
  const without = all.filter((f) => f !== 'content/page-settings.js');
  await assert.rejects(loadContent({ files: without, stubs }), /needs .*LIMITS/);
  await assert.rejects(loadContent({ files: all.slice(1), stubs }), /wiring\.js must be loaded first/);
});

test('wiring: constructors name what was not passed in', () => {
  const cases = {
    Translator: /Translator is missing kinds, env, sources/,
    Sources: /Sources is missing kinds, settings, events/,
    PageRunner: /PageRunner is missing bus, cache, kinds, isActive/,
    PageJobs: /PageJobs is missing runner, cache, onReady, onFailed/,
    Prefetcher: /Prefetcher is missing settings/,
    StatusReporter: /StatusReporter is missing bus, counts, isActive/,
    Snapshot: /Snapshot is missing bus, stage, onError/,
    SiblingView: /SiblingView is missing target, painter, batch/,
    TallProgress: /TallProgress is missing target/,
  };
  for (const [name, message] of Object.entries(cases)) assert.throws(() => new ML[name]({}), message, name);
  assert.throws(() => ML.createKindEnv({}), /kind environment is missing settings, tweaks, probe/);
  assert.throws(() => new ML.Sources({ kinds: {}, settings: {}, events: {} }), /Sources events is missing onCheck/);
});

// ------------------------------------------------------------------ kinds registry
const fakeKind = (over = {}) => ({ name: 'fake', matches: () => false, identify: () => null, read: () => null, present: () => ({}), ...over });

test('kinds: the shipped kinds are registered, tiled before image before canvas before background', () => {
  assert.deepEqual(ML.kinds.all.map((k) => k.name), ['tiled', 'image', 'canvas', 'background']);
  const img = { localName: 'img' }, canvas = { localName: 'canvas' }, div = { localName: 'div' }, script = { localName: 'script' };
  assert.equal(ML.kinds.of(img).name, 'image');
  assert.equal(ML.kinds.of(canvas).name, 'canvas');
  assert.equal(ML.kinds.of(div).name, 'background');
  assert.equal(ML.kinds.of(script), null);
  assert.equal(ML.kinds.selector, 'img,canvas');
  assert.deepEqual([...ML.kinds.attributeFilter].sort(), ['class', 'height', 'sizes', 'src', 'srcset', 'style', 'width']);
});

test('kinds: registration is validated', () => {
  const r = new ML.KindRegistry();
  assert.throws(() => r.register({}), /needs a name/);
  assert.throws(() => r.register({ name: 'x', matches() {} }), /"x" must implement identify\(\)/);
  const k = r.register(fakeKind({ name: 'video', selector: 'video[poster]' }));
  assert.equal(k.watchStyle, false);
  assert.deepEqual(k.sourceAttributes, []);
  assert.throws(() => { k.name = 'other'; }, TypeError);                          // frozen
  assert.throws(() => r.register(fakeKind({ name: 'video' })), /registered twice/);
});

test('kinds: a new kind is picked up by lookup, scans and attribute watching without touching anything else', () => {
  const r = new ML.KindRegistry();
  const poster = { localName: 'video', hasPoster: true };
  r.register(fakeKind({ name: 'poster', selector: 'video[poster]', matches: (el) => el.localName === 'video', sourceAttributes: ['poster'] }));
  r.register(fakeKind({ name: 'rest', matches: () => true, watchStyle: true }));
  assert.equal(r.of(poster).name, 'poster');
  assert.equal(r.selector, 'video[poster]');
  assert.deepEqual(r.attributeFilter, ['poster', 'style', 'class']);
});

test('kinds: ownerOf maps an element that belongs to another one (<source> in <picture>)', () => {
  const img = { localName: 'img' };
  const picture = { localName: 'picture', querySelector: () => img };
  const source = { localName: 'source', parentElement: picture };
  assert.equal(ML.kinds.ownerOf(source), img);
  assert.equal(ML.kinds.ownerOf({ localName: 'source', parentElement: { localName: 'div' } }), null);
  assert.equal(ML.kinds.ownerOf(img), img);
});

test('kinds: the image adapter identifies by current URL and waits for the picture to load', () => {
  const k = ML.kinds.get('image');
  assert.equal(k.identify({ currentSrc: '', src: '' }), null);
  assert.equal(k.identify({ currentSrc: 'https://x/1.png', complete: false, naturalWidth: 0 }), ML.NOT_READY);
  assert.deepEqual(k.identify({ currentSrc: 'https://x/1.png', complete: true, naturalWidth: 800 }), { key: 'https://x/1.png' });
  assert.deepEqual(k.read({ naturalWidth: 800, naturalHeight: 1200 }, { key: 'https://x/1.png' }), { url: 'https://x/1.png', width: 800, height: 1200 });
});

test('kinds: the canvas adapter does nothing until the element is eligible, and reports a tainted canvas', () => {
  const k = ML.kinds.get('canvas');
  const el = { width: 800, height: 800 };
  assert.equal(k.identify(el, { eligible: () => false }), ML.NOT_READY);
  let reported = 0;
  assert.equal(k.identify(el, { eligible: () => true, markTainted: () => reported++ }), ML.NOT_READY);
  assert.equal(reported, 1);
});

// ------------------------------------------------------------------ translator orchestration (fakes only)
function fakeSession({ kind, entryFor } = {}) {
  const registry = new ML.KindRegistry();
  const log = [];
  const view = () => {
    const v = { removed: false, hidden: null, refreshed: 0 };
    v.setHidden = (h) => { v.hidden = h; log.push(`hidden:${h}`); };
    v.setImage = (e) => { v.entry = e; log.push('image'); };
    v.refresh = () => { v.refreshed++; };
    v.remove = () => { v.removed = true; };
    v.refreshSoon = () => {};
    return v;
  };
  const k = registry.register({
    name: 'fake', matches: () => true, identify: (el) => el.id, read: (el) => el.source, present: () => view(), tallStrips: true, ...kind,
  });
  const requests = [], dropped = [];
  const jobs = { request: (spec, target, order) => requests.push({ spec, target, order }), drop: (t) => dropped.push(t), cancelAll() {}, prefetch() {} };
  const cache = new ML.PageCache({ maxEntries: 10, maxBytes: 1e9 }, (e) => log.push(`dispose:${e.key}`));
  const badges = [];
  const stage = { batch: {}, get: () => ({ badge: (t, k2, text) => badges.push([k2, text]), clearBadge() {} }), peek: () => null, destroy() {} };
  const env = { stage, probe: { clear() {} }, eligible: () => env.ok, ok: true };
  const status = { schedule() {}, addMissing() {}, setMessage() {}, clearIssues() {}, stop() {} };
  const tr = new ML.Translator({
    kinds: registry, env, sources: { orderedElements: () => [] }, cache, order: new ML.ReadingOrder(), jobs, targets: new ML.TargetBook(),
    status, prefetcher: { schedule() {}, stop() {} }, snapshot: { dismiss() {}, setHidden() {}, capture() {} }, isActive: () => true, onWaiting: () => log.push('waiting'),
  });
  return { tr, env, requests, dropped, cache, log, badges, k, entryFor };
}
const element = (id, source) => ({ id, source, isConnected: true, getBoundingClientRect: () => rect });

test('translator: nothing happens while the kind says not ready, not eligible, unreadable or too small', async () => {
  const s = fakeSession();
  await s.tr.check(element(ML.NOT_READY, null));
  s.env.ok = false;
  await s.tr.check(element({ key: 'a' }, { url: 'https://x/a.png', width: 800, height: 1200 }));
  s.env.ok = true;
  await s.tr.check(element({ key: 'a' }, null));
  await s.tr.check(element({ key: 'a' }, { url: 'https://x/a.png', width: 300, height: 399 }));
  assert.equal(s.requests.length, 0);
});

test('translator: a readable element becomes a visible job; keys depend on tall strips and blobs', async () => {
  const s = fakeSession();
  await s.tr.check(element({ key: 'a' }, { url: 'https://x/a.png', width: 800, height: 1200 }));
  await s.tr.check(element({ key: 'b' }, { url: 'https://x/b.png', width: 800, height: 9000 }));
  await s.tr.check(element({ key: 'c:hash' }, { blob: { size: 1 }, width: 800, height: 800 }));
  const [a, b, c] = s.requests.map((r) => r.spec);
  assert.deepEqual([a.pageKey, a.tall, a.mode, a.progress], ['u:https://x/a.png', false, 'url', null]);
  assert.deepEqual([b.pageKey, b.tall, b.mode], ['t:https://x/b.png', true, 'url']);
  assert.ok(b.progress, 'a tall strip reports progress');
  assert.deepEqual([c.pageKey, c.tall, c.mode], ['c:hash', false, 'bytes']);
  assert.equal(s.requests[0].order, Math.hypot(300 - 500, 400 - 400));              // distance from the screen centre
  assert.deepEqual(s.badges[0], ['working', 'badgeWorking']);
});

test('translator: a kind without tallStrips is never cut into tiles', async () => {
  const s = fakeSession({ kind: { tallStrips: false } });
  await s.tr.check(element({ key: 'b' }, { url: 'https://x/b.png', width: 800, height: 9000 }));
  assert.equal(s.requests[0].spec.tall, false);
});

test('translator: result -> presentation created, hidden state applied BEFORE the image, entry held', async () => {
  const s = fakeSession();
  const el = element({ key: 'a' }, { url: 'https://x/a.png', width: 800, height: 1200 });
  await s.tr.check(el);
  const { target } = s.requests[0];
  const entry = s.cache.put('u:https://x/a.png', { url: 'blob:1', bytes: 10 }, { retain: true });   // as the runner does
  s.tr.pageReady(target, entry);
  assert.equal(target.phase, 'ready');
  assert.deepEqual(s.log.filter((x) => x.startsWith('hidden') || x === 'image'), ['hidden:false', 'image']);
  assert.equal(entry.uses, 2, 'one hold for the job, one for the target');
  s.tr.setOriginal(true);
  assert.equal(target.view.hidden, true);
  await s.tr.check(el);                                                              // same picture: put back in place, no new job
  assert.equal(target.view.refreshed, 1);
  assert.equal(s.requests.length, 1);
});

test('translator: a changed picture drops the old translation and its visible job; a lost picture too', async () => {
  const s = fakeSession();
  const el = element({ key: 'a' }, { url: 'https://x/a.png', width: 800, height: 1200 });
  await s.tr.check(el);
  const first = s.requests[0].target;
  const entry = s.cache.put('u:https://x/a.png', { url: 'blob:1', bytes: 10 }, { retain: true });
  s.tr.pageReady(first, entry);
  el.id = { key: 'b' }; el.source = { url: 'https://x/b.png', width: 800, height: 1200 };
  await s.tr.check(el);
  assert.equal(first.view.removed, true);
  assert.deepEqual(s.dropped, [first]);
  assert.equal(entry.uses, 1, 'the target released its hold');
  el.id = null;
  await s.tr.check(el);
  assert.equal(s.dropped.length, 2);
});

test('translator: failures: waiting for the engine, errors, and aborts that are not failures', async () => {
  const s = fakeSession();
  await s.tr.check(element({ key: 'a' }, { url: 'https://x/a.png', width: 800, height: 1200 }));
  const { target } = s.requests[0];
  s.tr.pageFailed(target, Object.assign(new Error('x'), { name: 'AbortError' }));
  assert.equal(target.phase, 'working');
  s.tr.pageFailed(target, Object.assign(new Error('off'), { wait: true }));
  assert.equal(target.phase, 'waiting');
  assert.ok(s.log.includes('waiting'));
  s.tr.pageFailed(target, Object.assign(new Error('bad'), { code: 'engine' }));
  assert.equal(target.phase, 'error');
  assert.deepEqual(s.badges.at(-1), ['error', 'bad']);
});

// ------------------------------------------------------------------ cache: held before it can be evicted
test('PageCache: an entry put with {retain} survives the eviction its own insertion causes, and is freed on release', () => {
  const freed = [];
  const c = new ML.PageCache({ maxEntries: 1, maxBytes: 1e9 }, (e) => freed.push(e.key));
  const a = c.put('a', { bytes: 1 }, { retain: true });
  c.put('b', { bytes: 1 });                       // evicts 'a' (maxEntries 1) while it is held
  assert.deepEqual(freed, []);
  assert.equal(c.has('a'), false);
  c.release(a);
  assert.deepEqual(freed, ['a']);
  const big = c.put('big', { bytes: 5e9 }, { retain: true });       // larger than the limit: kept, not freed behind the caller's back
  assert.equal(big.evicted, false);
});

// ------------------------------------------------------------------ jobs
function jobsWith(run) {
  const cache = new ML.PageCache({ maxEntries: 1, maxBytes: 1e9 }, () => {});
  const ready = [], failed = [];
  const runner = { run: (job, spec) => run(job, spec, cache) };
  const jobs = new ML.PageJobs({ runner, cache, onReady: (t, e) => { cache.retain(e); ready.push([t, e]); }, onFailed: (t, e) => failed.push([t, e]) });
  return { jobs, cache, ready, failed };
}

test('PageJobs: everybody waiting for a page gets it; the job hold is released after they have taken theirs', async () => {
  const j = jobsWith(async (job, spec, cache) => cache.put(spec.pageKey, { bytes: 1 }, { retain: true }));
  const a = { pageKey: 'k', name: 'a' }, b = { pageKey: 'k', name: 'b' };
  j.jobs.request({ pageKey: 'k' }, a, 1);
  j.jobs.request({ pageKey: 'k' }, b, 2);                 // joins the same job
  await tick(); await tick();
  assert.deepEqual(j.ready.map(([t]) => t.name), ['a', 'b']);
  assert.equal(j.ready[0][1].uses, 2, 'two targets, no hold left');
  assert.equal(j.ready[0][1], j.ready[1][1]);
});

test('PageJobs: a job cancelled while it finishes does not leave the entry held', async () => {
  let release;
  const j = jobsWith((job, spec, cache) => new Promise((resolve) => { release = () => resolve(cache.put(spec.pageKey, { bytes: 1 }, { retain: true })); }));
  const t = { pageKey: 'k' };
  j.jobs.request({ pageKey: 'k' }, t, 0);
  await tick();
  j.jobs.drop(t);                                          // nobody wants it any more: cancelled
  release();
  await tick(); await tick();
  assert.equal(j.ready.length, 0);
  assert.equal(j.cache.map.get('k').uses, 0);
});

test('PageJobs: failures reach the waiting targets; prefetch runs without users and is cancelled when no longer wanted', async () => {
  const j = jobsWith(async () => { throw Object.assign(new Error('boom'), { code: 'engine' }); });
  const t = { pageKey: 'k' };
  j.jobs.request({ pageKey: 'k' }, t, 0);
  await tick(); await tick();
  assert.equal(j.failed[0][1].message, 'boom');

  const started = [];
  const p = jobsWith((job) => new Promise(() => started.push(job.key)));
  p.jobs.prefetch([{ pageKey: 'p1' }, { pageKey: 'p2' }]);
  await tick();
  assert.deepEqual(started, ['p1']);                       // one prefetch at a time
  assert.equal(p.jobs.has('p2'), true);
  p.jobs.prefetch([]);
  assert.equal(p.jobs.has('p1'), false);
  assert.equal(p.jobs.has('p2'), false);
});

// ------------------------------------------------------------------ prefetch planner
const imgs = (n) => Array.from({ length: n }, (_, i) => ({ id: i }));
const plan = (o) => ML.planPrefetch({
  count: 2, current: { el: o.elements?.[0], key: 'https://x/1.png' }, elements: [], hasTarget: () => false, isNear: () => false,
  candidate: (el) => `https://x/${el.id + 1}.png`, preloaded: [], order: new ML.ReadingOrder(), sameSite: ML.sameSite, ...o,
});

test('prefetch plan: the next `count` page elements after the current one, skipping those handled by the visible path', () => {
  const els = imgs(6);
  assert.deepEqual(plan({ elements: els }).map((w) => w.url), ['https://x/2.png', 'https://x/3.png']);
  const near = new Set([els[1]]);
  assert.deepEqual(plan({ elements: els, isNear: (e) => near.has(e) }).map((w) => w.url), ['https://x/3.png']);     // the slot of a skipped one is not reused
  const has = new Set([els[1], els[2]]);
  assert.deepEqual(plan({ elements: els, hasTarget: (e) => has.has(e) }), []);
  assert.deepEqual(plan({ elements: els, candidate: () => null }), []);
  assert.deepEqual(plan({ elements: els, count: 5 }).length, 5);
  const last = plan({ elements: els, current: { el: els[5], key: 'k' }, preloaded: [] });
  assert.deepEqual(last, [], 'at the end of a strip nothing follows and nothing was preloaded');
});

test('prefetch plan: a single-image reader prefetches what the page preloaded, in reading order, same site only', () => {
  const order = new ML.ReadingOrder();
  const urls = [3, 4, 5].map((n) => `https://x.com/p/${n}.jpg`);
  urls.forEach((u) => order.note(u));
  const only = [{ id: 0 }];
  const got = ML.planPrefetch({
    count: 2, current: { el: only[0], key: urls[0] }, elements: only, hasTarget: () => false, isNear: () => false, candidate: () => null,
    preloaded: [...urls, 'https://other.net/p/9.jpg'], order, sameSite: ML.sameSite,
  });
  assert.deepEqual(got, [{ url: urls[1], el: null }, { url: urls[2], el: null }]);
});

test('ReadingOrder.assignInDocument: strips use the DOM position, a lone element does not', () => {
  const o = new ML.ReadingOrder();
  const els = imgs(3);
  assert.equal(o.assignInDocument('https://x/a.jpg', els[2], els), 2);
  assert.equal(o.assignInDocument('https://x/007.jpg', els[0], [els[0]]), 7);        // a single element: the number in the file name
  assert.equal(o.assignInDocument('https://x/z.jpg', null, els), 2);                 // not an element: first-seen order (z is the third URL)
});

// ------------------------------------------------------------------ tall strips
test('tall plan: probe size is capped, ranges are stretched to the real height', () => {
  assert.deepEqual(ML.probeSize(800, 90000), { width: 256, height: 60000 });
  assert.deepEqual(ML.probeSize(200, 5000), { width: 200, height: 5000 });
  const r = Uint8Array.from([1, 2, 3]);
  assert.equal(ML.stretchRanges(r, 3, 3), r);
  assert.deepEqual([...ML.stretchRanges(r, 3, 6)], [1, 1, 2, 2, 3, 3]);
});

test('tall plan: planStrip equals planTiles on the stretched ranges and covers the strip', () => {
  const H = 90000, probeH = 60000;
  const probe = new Uint8Array(probeH).fill(200);
  const plan2 = ML.planStrip(800, H, probe, probeH);
  assert.deepEqual(plan2, ML.planTiles(800, H, ML.stretchRanges(probe, probeH, H)));
  assert.equal(plan2[0].cutTop, 0);
  assert.equal(plan2.at(-1).cutBottom, H);
});

test('tall plan: next tile is the nearest remaining one', () => {
  const tiles = ML.planTiles(800, 10000);
  const remaining = new Set(tiles.map((t) => t.index));
  const first = ML.nextTile(tiles, remaining, 5000);
  assert.ok(tiles[first].cutTop <= 5000 && tiles[first].cutBottom > 5000);
  remaining.delete(first);
  assert.notEqual(ML.nextTile(tiles, remaining, 5000), first);
  assert.equal(ML.nextTile(tiles, new Set(), 0), undefined);
});

test('tall plan: stitchPlacement copies exactly the shown rows of a translated (and scaled) tile', () => {
  const tile = { top: 900, bottom: 2400, cutTop: 1000, cutBottom: 2300 };
  assert.deepEqual(ML.stitchPlacement(tile, 800, 800, 1500), { sy: 100, sw: 800, sh: 1300, dy: 1000, dw: 800, dh: 1300 });
  const scaled = ML.stitchPlacement(tile, 800, 1600, 3000);                          // the engine returned a 2x image
  assert.deepEqual(scaled, { sy: 200, sw: 1600, sh: 2600, dy: 1000, dw: 800, dh: 1300 });
});

// ------------------------------------------------------------------ site tweaks
const fakeImg = (attrs, currentSrc = '') => ({ currentSrc, getAttribute: (n) => attrs[n] ?? null });

test('site tweaks: lazy attributes and placeholders', () => {
  const tw = ML.tweaksFor('reader.example');
  const base = 'https://reader.example/ch/1/';
  assert.equal(tw.lazyUrl(fakeImg({}, 'https://x/loaded.png'), base), 'https://x/loaded.png');
  assert.equal(tw.lazyUrl(fakeImg({ src: 'data:image/gif;base64,AAA', 'data-src': '/img/2.jpg' }), base), 'https://reader.example/img/2.jpg');
  assert.equal(tw.lazyUrl(fakeImg({ src: '/img/blank.gif', 'data-original': 'p3.jpg' }), base), 'https://reader.example/ch/1/p3.jpg');
  assert.equal(tw.lazyUrl(fakeImg({ src: '/img/placeholder.png' }), base), null);
  assert.equal(tw.lazyUrl(fakeImg({ 'data-page': 'p4.jpg' }), base), null);          // not a known attribute
  assert.equal(tw.lazyUrl(fakeImg({ src: 'javascript:alert(1)' }), base), null);
  assert.equal(tw.isPlaceholder('https://x/1x1.gif'), true);
});

test('site tweaks: host overrides add to the defaults, for the host and its sub-domains only', () => {
  const table = { 'reader.example': { lazyAttributes: ['data-page'], placeholderPatterns: [/\/loading\//] } };
  const base = 'https://reader.example/';
  for (const host of ['reader.example', 'm.reader.example']) {
    const tw = ML.tweaksFor(host, table);
    assert.equal(tw.lazyUrl(fakeImg({ 'data-page': 'p4.jpg' }), base), 'https://reader.example/p4.jpg', host);
    assert.equal(tw.lazyUrl(fakeImg({ src: '/loading/x.png' }), base), null, host);
    assert.equal(tw.lazyUrl(fakeImg({ 'data-src': 'p5.jpg' }), base), 'https://reader.example/p5.jpg', host);   // defaults still apply
  }
  for (const host of ['notreader.example', 'example', 'other.test']) {
    assert.equal(ML.tweaksFor(host, table).lazyUrl(fakeImg({ 'data-page': 'p4.jpg' }), base), null, host);
  }
});

// ------------------------------------------------------------------ page runner: what the content script may fetch itself
function runnerWith({ jobImpl, here = { href: 'https://reader.example/ch/1', origin: 'https://reader.example' }, fetched = [], pageBytes = null }) {
  class FakeURL extends URL { static createObjectURL() { return 'blob:test'; } }
  const local = (async () => {
    const m = await loadContent({
      stubs: {
        ...stubs,
        URL: FakeURL,
        createImageBitmap: async () => ({ width: 100, close() {} }),
        fetch: async (url) => { fetched.push(url); return { ok: true, blob: async () => ({ size: 5 }) }; },
      },
    });
    const cache = new m.PageCache({ maxEntries: 5, maxBytes: 1e9 }, () => {});
    const kinds = { of: () => ({ pageBytes: async () => pageBytes }) };
    const bus = { job: jobImpl };
    return { runner: new m.PageRunner({ bus, cache, kinds, isActive: () => true, here }), cache, m };
  })();
  return local;
}
const jobSpec = (over = {}) => ({ pageKey: 'u:x', tall: false, url: 'https://reader.example/a.png', mode: 'url', page: 3, ...over });
const failing = (code) => Object.assign(new Error(code), { code });

test('PageRunner: asks the worker once more when it went to sleep, then stores the result held for the caller', async () => {
  let calls = 0;
  const { runner, cache } = await runnerWith({ jobImpl: async () => { if (++calls === 1) throw failing('interrupted'); return { size: 7 }; } });
  const entry = await runner.run({ priority: 0, order: 0, signal: {} }, jobSpec());
  assert.equal(calls, 2);
  assert.equal(entry.uses, 1);
  assert.equal(cache.has('u:x'), true);
});

test('PageRunner: falls back to fetching in the page only for same-origin or page-made URLs, never for other origins', async () => {
  const modes = [];
  const jobImpl = async (req) => { modes.push(req.mode); if (req.mode === 'url') throw failing('download'); return { size: 7 }; };
  const same = await runnerWith({ jobImpl });
  await same.runner.run({ priority: 0, order: 0, signal: {} }, jobSpec());
  assert.deepEqual(modes, ['url', 'bytes']);

  modes.length = 0;
  const fetched = [];
  const cross = await runnerWith({ jobImpl, fetched });
  await assert.rejects(cross.runner.run({ priority: 0, order: 0, signal: {} }, jobSpec({ url: 'https://cdn.other.test/a.png' })), { code: 'download' });
  assert.deepEqual(modes, ['url']);
  assert.deepEqual(fetched, [], 'no request from the page to another origin');

  modes.length = 0;
  const blobUrl = await runnerWith({ jobImpl: async (req) => { modes.push(req.mode); if (req.mode === 'url') throw failing('badUrl'); return { size: 7 }; } });
  await blobUrl.runner.run({ priority: 0, order: 0, signal: {} }, jobSpec({ url: 'blob:https://reader.example/1234' }));
  assert.deepEqual(modes, ['url', 'bytes']);

  const other = await runnerWith({ jobImpl: async () => { throw failing('engine'); } });
  await assert.rejects(other.runner.run({ priority: 0, order: 0, signal: {} }, jobSpec()), { code: 'engine' });   // other errors are never retried locally
});

test('PageRunner: a page switched off while the result is decoded leaves nothing behind', async () => {
  const { runner, cache } = await runnerWith({ jobImpl: async () => ({ size: 7 }) });
  runner.isActive = () => false;
  await assert.rejects(runner.run({ priority: 0, order: 0, signal: {} }, jobSpec()), { name: 'AbortError' });
  assert.equal(cache.size, 0);
});

test('wiring: a page element named __mangaLens (DOM clobbering) is not taken for the namespace', async () => {
  const fs = await import('node:fs');
  const path = await import('node:path');
  const { SRC } = await import('./helpers.mjs');
  const source = fs.readFileSync(path.join(SRC, 'content/wiring.js'), 'utf8');
  const clobbered = Object.create({ __mangaLens: { localName: 'form', main: 'not ours' } });     // like a named property on window
  new Function('globalThis', 'self', source)(clobbered, clobbered);
  assert.equal(typeof clobbered.__mangaLens.provide, 'function');
  assert.equal(clobbered.__mangaLens.main, undefined);
  const again = clobbered.__mangaLens;
  new Function('globalThis', 'self', source)(clobbered, clobbered);                        // injected a second time
  assert.equal(clobbered.__mangaLens, again, 'our own namespace is reused');
});
