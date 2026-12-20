import test from 'node:test';
import assert from 'node:assert/strict';
import { loadContent } from './helpers.mjs';

const ML = await loadContent();
const { PageCache, ReadingOrder, pageHint, pageIdentity, Scheduler } = ML;
const tiles = ML;

// ------------------------------------------------------------------ cache
test('PageCache: bounded by entries AND bytes, blobs freed only when unused', () => {
  const freed = [];
  const c = new PageCache({ maxEntries: 3, maxBytes: 100 }, (e) => freed.push(e.key));
  const a = c.put('a', { bytes: 40 });
  c.retain(a);                                   // being displayed
  c.put('b', { bytes: 40 });
  c.put('c', { bytes: 40 });                     // 120 bytes > 100: evicts the oldest ('a', in use)
  assert.deepEqual(freed, []);
  assert.equal(c.has('a'), false);
  c.release(a);
  assert.deepEqual(freed, ['a']);
  c.get('b');                                    // 'b' becomes most recent
  c.put('d', { bytes: 10 });
  c.put('e', { bytes: 10 });                     // 4 entries > 3: evicts 'c'
  assert.deepEqual(freed, ['a', 'c']);
  assert.ok(c.bytes <= 100);
  c.delete('d');
  assert.deepEqual(freed, ['a', 'c', 'd']);
  c.clear();
  assert.equal(c.size, 0);
  assert.equal(c.bytes, 0);
  assert.deepEqual(freed.sort(), ['a', 'b', 'c', 'd', 'e']);
});

test('PageCache: a single entry larger than the byte limit is still kept', () => {
  const c = new PageCache({ maxEntries: 5, maxBytes: 10 }, () => {});
  c.put('big', { bytes: 500 });
  assert.equal(c.has('big'), true);
});

test('PageCache: replacing a key frees the previous entry', () => {
  const freed = [];
  const c = new PageCache({ maxEntries: 5, maxBytes: 1000 }, (e) => freed.push(e.url));
  c.put('k', { url: 'blob:1', bytes: 1 });
  c.put('k', { url: 'blob:2', bytes: 1 });
  assert.deepEqual(freed, ['blob:1']);
});

// ------------------------------------------------------------------ reading order
test('pageHint / pageIdentity', () => {
  assert.equal(pageHint('https://x.com/img/012.jpg?v=3'), 12);
  assert.equal(pageHint('https://x.com/a/page-7-hd.webp'), 7);
  assert.equal(pageHint('https://x.com/a/cover.png'), null);
  assert.equal(pageIdentity('https://x.com/a/1.jpg?token=abc#x'), 'https://x.com/a/1.jpg');
});

test('ReadingOrder: strips use DOM index, readers use the number in the file name, else first-seen order; sticky', () => {
  const o = new ReadingOrder();
  assert.equal(o.assign('https://x.com/s/a.jpg', 4), 4);
  assert.equal(o.assign('https://x.com/s/a.jpg?token=other', 9), 4);          // same page, volatile query
  assert.equal(o.assign('https://x.com/r/015.jpg'), 15);
  const o2 = new ReadingOrder();
  assert.equal(o2.assign('https://x.com/r/zeta.jpg'), 0);
  assert.equal(o2.assign('https://x.com/r/alpha.jpg'), 1);
});

test('ReadingOrder.after: next pages by file-name number, else by first-seen order; never the current one', () => {
  const o = new ReadingOrder();
  const urls = [3, 4, 5, 6].map((n) => `https://x.com/p/${n}.jpg`);
  urls.forEach((u) => o.note(u));
  assert.deepEqual(o.after(urls[0], 2, urls), [urls[1], urls[2]]);
  assert.deepEqual(o.after(urls[2], 5, urls), [urls[3]]);
  assert.deepEqual(o.after(urls[3], 2, urls), []);
  const w = new ReadingOrder();
  const named = ['https://x.com/a/one.jpg', 'https://x.com/a/two.jpg', 'https://x.com/a/three.jpg'];
  named.forEach((u) => w.note(u));
  assert.deepEqual(w.after(named[0], 1, named), [named[1]]);
});

// ------------------------------------------------------------------ tiles
test('isTall: taller than 2.5x width and 4000 px', () => {
  assert.equal(tiles.isTall(800, 30000), true);
  assert.equal(tiles.isTall(800, 3900), false);
  assert.equal(tiles.isTall(2000, 4500), false);
  assert.equal(tiles.isTall(800, 2400), false);
});

function stripWithGaps(width, height, gaps) {
  const rgba = new Uint8ClampedArray(width * height * 4).fill(255);
  for (let y = 0; y < height; y++) {
    if (gaps.some(([a, b]) => y >= a && y < b)) continue;
    for (let x = 0; x < width; x += 3) { const i = (y * width + x) * 4; rgba[i] = rgba[i + 1] = rgba[i + 2] = 20; }   // "text" row
  }
  return rgba;
}

test('rowRanges finds blank rows', () => {
  const rg = tiles.rowRanges(stripWithGaps(30, 100, [[40, 50]]), 30, 100);
  assert.ok(rg[10] > 100);
  assert.ok(rg[45] <= tiles.BLANK_MAX);
});

test('planTiles: covers the image exactly, overlap on both sides, cuts snap to blank rows', () => {
  const W = 800, H = 30000;
  const ranges = new Uint8Array(H).fill(200);
  const gaps = [1500, 3050, 4700, 6000];             // blank rows near the nominal cut points (1280 * k)
  for (const g of gaps) for (let y = g; y < g + 6; y++) ranges[y] = 0;
  const plan = tiles.planTiles(W, H, ranges);
  assert.equal(plan[0].cutTop, 0);
  assert.equal(plan.at(-1).cutBottom, H);
  for (let i = 1; i < plan.length; i++) assert.equal(plan[i].cutTop, plan[i - 1].cutBottom);   // no gaps, no overlap in the shown ranges
  for (const t of plan) {
    assert.ok(t.top <= t.cutTop && t.bottom >= t.cutBottom && t.top >= 0 && t.bottom <= H);
    assert.ok(t.cutBottom - t.cutTop > 0);
  }
  const cuts = plan.slice(1).map((t) => t.cutTop);
  assert.ok(cuts.some((c) => gaps.includes(c)), `expected a cut on a blank row, got ${cuts.slice(0, 6)}`);
  assert.ok(plan.at(-1).cutBottom - plan.at(-1).cutTop > 400, 'no tiny last tile');
});

test('planTiles without row information still tiles evenly', () => {
  const plan = tiles.planTiles(800, 10000);
  assert.ok(plan.length >= 5);
  assert.equal(plan.at(-1).cutBottom, 10000);
});

test('tileOrder: nearest to the focus first', () => {
  const plan = tiles.planTiles(800, 10000);
  const mid = plan.find((t) => t.cutTop <= 5000 && t.cutBottom > 5000);
  assert.equal(tiles.tileOrder(plan, 5000)[0], mid.index);
  assert.equal(tiles.tileOrder(plan, 0)[0], 0);
  assert.equal(tiles.tileOrder(plan, 99999)[0], plan.at(-1).index);
  assert.equal(new Set(tiles.tileOrder(plan, 5000)).size, plan.length);
  const rest = plan.filter((t) => t.index % 2 === 0);                      // a subset (tiles still to do)
  assert.deepEqual([...tiles.tileOrder(rest, 5000)].sort((a, b) => a - b), rest.map((t) => t.index));
  assert.ok(rest.map((t) => t.index).includes(tiles.tileOrder(rest, 0)[0]));
});

test('layoutSlices: neighbours touch exactly at any scale (no seams), boxes add up to the shown height', () => {
  const plan = tiles.planTiles(800, 30000, new Uint8Array(30000).fill(200));
  for (const shown of [30000, 20000, 15000, 9999, 12345.5, 777]) {
    const s = tiles.layoutSlices(plan, 30000, shown);
    assert.equal(s[0].boxTop, 0);
    for (let i = 1; i < s.length; i++) assert.equal(s[i].boxTop, s[i - 1].boxTop + s[i - 1].boxHeight, `scale ${shown}, slice ${i}`);
    assert.equal(s.at(-1).boxTop + s.at(-1).boxHeight, Math.round(shown));
    for (let i = 0; i < s.length; i++) {
      assert.ok(s[i].imgTop <= 0);
      assert.ok(s[i].imgTop + s[i].imgHeight >= s[i].boxHeight, 'the image covers its box');
    }
  }
});

test('fnv1a is stable and sensitive', () => {
  assert.equal(tiles.fnv1a(new Uint8Array([1, 2, 3])), tiles.fnv1a(new Uint8Array([1, 2, 3])));
  assert.notEqual(tiles.fnv1a(new Uint8Array([1, 2, 3])), tiles.fnv1a(new Uint8Array([1, 2, 4])));
});

// ------------------------------------------------------------------ scheduler
const tick = () => new Promise((r) => setTimeout(r, 0));
function fakeRuns() {
  const runs = new Map();    // key -> {resolve, reject, aborted}
  const started = [];
  const run = (job) => new Promise((resolve, reject) => {
    const r = { resolve, reject, aborted: false };
    runs.set(job.key, r);
    started.push(job.key);
    job.signal.addEventListener('abort', () => { r.aborted = true; reject(new DOMException('aborted', 'AbortError')); });
  });
  return { run, runs, started };
}

test('Scheduler: visible before prefetch, at most 2 running, at most 1 prefetch', async () => {
  const f = fakeRuns();
  const s = new Scheduler({ run: f.run, maxActive: 2, maxPrefetch: 1 });
  s.submit('p1', { priority: 1, order: 0 });
  s.submit('p2', { priority: 1, order: 1 });
  s.submit('v1', { priority: 0, order: 5 });
  await tick();
  assert.deepEqual([...f.started].sort(), ['p1', 'v1']);   // one prefetch + the visible job
  f.runs.get('v1').resolve('A');
  await tick();
  assert.deepEqual([...f.started].sort(), ['p1', 'v1']);   // p2 must wait: the prefetch slot is taken by p1
  f.runs.get('p1').resolve('B');
  await tick();
  assert.deepEqual([...f.started].sort(), ['p1', 'p2', 'v1']);
});

test('Scheduler: nearest visible job first', async () => {
  const f = fakeRuns();
  const s = new Scheduler({ run: f.run });
  s.submit('x1', { order: 0 }); s.submit('x2', { order: 0 });          // both slots busy
  s.submit('far', { order: 50 }); s.submit('near', { order: 10 }); s.submit('mid', { order: 30 });
  await tick();
  f.runs.get('x1').resolve(1);
  await tick();
  f.runs.get('x2').resolve(1);
  await tick();
  assert.deepEqual(f.started, ['x1', 'x2', 'near', 'mid']);
});

test('Scheduler: a visible job pre-empts a running prefetch, which is queued again and completes later', async () => {
  const f = fakeRuns();
  const s = new Scheduler({ run: f.run, maxActive: 1, maxPrefetch: 1 });
  const p = s.submit('pre', { priority: 1 });
  await tick();
  assert.deepEqual(f.started, ['pre']);
  s.submit('vis', { priority: 0 });
  await tick();
  assert.equal(f.runs.get('pre').aborted, true);
  assert.deepEqual(f.started, ['pre', 'vis']);
  f.runs.get('vis').resolve('V');
  await tick();
  assert.deepEqual(f.started, ['pre', 'vis', 'pre']);   // started again
  f.runs.get('pre').resolve('P');
  assert.equal(await p.promise, 'P');
});

test('Scheduler: asking for a running/queued key joins it, never duplicates, and promotes priority', async () => {
  const f = fakeRuns();
  const s = new Scheduler({ run: f.run, maxActive: 1, maxPrefetch: 1 });
  s.submit('busy', { priority: 0 });
  const pre = s.submit('page', { priority: 1 });
  const again = s.submit('page', { priority: 0, order: 1 });     // user turned to the prefetched page
  assert.equal(again, pre);
  assert.equal(pre.priority, 0);
  await tick();
  f.runs.get('busy').resolve(1);
  await tick();
  assert.equal(f.started.filter((k) => k === 'page').length, 1);
  f.runs.get('page').resolve('R');
  assert.equal(await again.promise, 'R');
});

test('Scheduler: retainPrefetch cancels obsolete prefetch (queued and running) but never visible jobs', async () => {
  const f = fakeRuns();
  const s = new Scheduler({ run: f.run, maxActive: 2, maxPrefetch: 2 });
  const p1 = s.submit('p1', { priority: 1 });
  const p2 = s.submit('p2', { priority: 1 });
  const p3 = s.submit('p3', { priority: 1 });       // queued
  const v = s.submit('v', { priority: 0 });
  await tick();
  s.retainPrefetch(new Set(['p2']));
  await tick();
  await assert.rejects(p1.promise, { name: 'AbortError' });
  await assert.rejects(p3.promise, { name: 'AbortError' });
  assert.equal(s.get('v'), v);
  assert.equal(s.get('p2'), p2);
});

test('Scheduler: failures settle the job and free the slot', async () => {
  const f = fakeRuns();
  const s = new Scheduler({ run: f.run, maxActive: 1 });
  const a = s.submit('a'), b = s.submit('b');
  await tick();
  f.runs.get('a').reject(new Error('boom'));
  await assert.rejects(a.promise, /boom/);
  await tick();
  assert.deepEqual(f.started, ['a', 'b']);
  f.runs.get('b').resolve(1);
  assert.equal(await b.promise, 1);
  assert.equal(s.get('a'), undefined);
});

// ------------------------------------------------------------------ scheduler: resubmitting a cancelled key
test('Scheduler: a key cancelled while running can be submitted again and gets a fresh job (no stuck spinner)', async () => {
  const f = fakeRuns();
  const s = new Scheduler({ run: f.run, maxActive: 2 });
  const first = s.submit('k', { priority: 0 });
  await tick();
  s.cancel('k');
  const second = s.submit('k', { priority: 0 });
  assert.notEqual(second, first);
  await assert.rejects(first.promise, { name: 'AbortError' });
  await tick();
  assert.equal(s.get('k'), second);                   // the old job's cleanup must not delete the new entry
  f.runs.get('k').resolve('fresh');
  assert.equal(await second.promise, 'fresh');
});

test('Scheduler: a pre-empted job that had already finished is not run again', async () => {
  const done = new Map(), started = [];
  const run = (job) => new Promise((resolve) => { started.push(job.key); done.set(job.key, resolve); });   // ignores abort, like a request that just completed
  const s = new Scheduler({ run, maxActive: 1, maxPrefetch: 1 });
  const pre = s.submit('pre', { priority: 1 });
  await tick();
  s.submit('vis', { priority: 0 });                    // pre-empts 'pre'
  done.get('pre')('done anyway');
  await tick();
  assert.equal(await pre.promise, 'done anyway');
  assert.equal(started.filter((k) => k === 'pre').length, 1);
});
