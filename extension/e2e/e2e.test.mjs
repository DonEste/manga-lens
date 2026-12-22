// End-to-end tests of the extension in a real Chrome. Run: node --test e2e/e2e.test.mjs   (see README.md)
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import net from 'node:net';
import { launch, waitFor, sleep, pageColor, HOSTS } from './harness.mjs';
import { pageImage, stripRow } from './png.mjs';
import { pixel } from './png.mjs';
import { pixelHash } from './mock-engine.mjs';

const REAL = process.env.MM_REAL === '1';
let h;
before(async () => { h = await launch({ real: REAL }); });
after(async () => { await h?.close(); });

// ---------------------------------------------------------------- helpers
const near = (a, b, tol = 0.6) => ['x', 'y', 'w', 'h'].every((k) => Math.abs(a[k] - b[k]) <= tol);
const sameColor = (a, b, tol = 18) => a && b && a.every((v, i) => Math.abs(v - b[i]) <= tol);
const T = { timeout: 120000 };
const note = (m) => console.log('   # ' + m);
const mockOnly = (t) => { if (!h.engine) { t.skip('needs the Node mock engine'); return false; } return true; };
const hashOf = (n, w = 600, hgt = 840) => pixelHash(pageImage(n, w, hgt));

/** Opens a tab, runs fn, always closes it. */
async function withTab(route, fn, { host = 'reader', enable = true } = {}) {
  const p = await h.newPage(h.url(host, route));
  try { if (enable) await h.enable(p); return await fn(p); } finally { await p.close().catch(() => {}); }
}
/** Opens, measures the original geometry, then turns translation on. */
async function measured(route, sels, fn, host = 'reader') {
  const p = await h.newPage(h.url(host, route));
  try {
    const base = {}; for (const s of sels) base[s] = await p.loaded(s);
    await h.enable(p);
    return await fn(p, base);
  } finally { await p.close().catch(() => {}); }
}
/** Waits for the translation of `sel`; with `page` its centre colour must be that page's; with `base` the geometry must not change. */
async function translated(p, sel, base, page, label = sel) {
  const a = await p.waitTranslated(sel, { msg: `translation of ${label}` });
  if (page && !sameColor(a.center, pageColor(page))) {
    const after = []; for (let i = 0; i < 6; i++) { await sleep(150); const b = await p.analyze(sel); after.push(b ? (b.translated ? 'R' + b.center : 'orig') : '?'); }
    assert.fail(`${label}: centre ${a.center} is not page ${page} ${pageColor(page)} (src …${a.src.slice(-14)}); afterwards: ${after.join(' ')}`);
  }
  if (base) assert.ok(near(a.rect, base), `${label}: geometry changed ${JSON.stringify(base)} → ${JSON.stringify(a.rect)}`);
  return a;
}
const snapshot = (p) => p.eval(`(()=>{const hs=[...document.querySelectorAll('*')].filter(e=>e.shadowRoot).map(e=>e.shadowRoot.innerHTML);
  const cv=[...document.querySelectorAll('canvas')].map(c=>{try{return c.toDataURL().length}catch{return -1}});
  return JSON.stringify({html:document.documentElement.outerHTML,shadow:hs,canvas:cv})})()`);
/** Removes expected network noise (engine deliberately down) logged since the mark. */
function forgiveNetwork(mark) { for (let i = h.errors.length - 1; i >= mark; i--) if (h.errors[i].kind === 'log:network') h.errors.splice(i, 1); }

// ================================================================ one case per reader
test('a · single image: src changes by button, arrows and hash; preload', T, async () => {
  await measured('/a?f=gen#3', ['#page'], async (p, b) => {
    await translated(p, '#page', b['#page'], 3);
    await p.click('#next'); await translated(p, '#page', null, 4, 'after clicking next');
    await p.key('ArrowRight', 'ArrowRight', 39); await translated(p, '#page', null, 5, 'after the → key');
    await p.eval(`location.hash = '#9'`); await translated(p, '#page', null, 9, 'after a hash change');
  });
});

test('b · vertical strip with loading=lazy', T, async () => {
  const sel = (n) => `#strip img:nth-of-type(${n})`;
  await measured('/b?f=gen', [sel(1)], async (p, b) => {
    await translated(p, sel(1), b[sel(1)], 1, 'first image');
    assert.equal(await p.eval(`(()=>{const e=document.querySelector('${sel(8)}');return e.complete&&e.naturalWidth>0})()`), false, 'the 8th lazy image should not be loaded yet');
    await p.eval(`document.querySelector('${sel(8)}').scrollIntoView({block:'center'})`);
    const r = await p.loaded(sel(8));
    const a = await translated(p, sel(8), r, 8, '8th image once visible');
    assert.ok(near(a.rect, r));
  });
});

test('c · double page (two img)', T, async () => {
  await measured('/c?f=gen#1', ['#left', '#right'], async (p, b) => {
    await translated(p, '#right', b['#right'], 1, 'right'); await translated(p, '#left', b['#left'], 2, 'left');
    await p.click('#next');
    await translated(p, '#right', null, 3, 'right after advancing'); await translated(p, '#left', null, 4, 'left after advancing');
  });
});

test('d · full navigation (?p=N reloads the page)', T, async () => {
  await measured('/d?f=gen&p=3', ['#page'], async (p, b) => {
    await translated(p, '#page', b['#page'], 3);
    await p.click('#next');
    await waitFor(() => p.eval(`location.search.includes('p=4')`), { msg: 'navigation to p=4' });
    await waitFor(() => p.eval(`document.readyState==='complete'`));
    await translated(p, '#page', null, 4, 'after the reload');
  });
});

test('e · picture / srcset with density and widths', T, async () => {
  await measured('/e?f=gen#1', ['#p1', '#p2'], async (p, b) => {
    await translated(p, '#p1', b['#p1'], 1, 'picture (density)'); await translated(p, '#p2', b['#p2'], 1, 'img srcset (widths)');
    await p.click('#next');
    await translated(p, '#p1', null, 2, 'picture after advancing'); await translated(p, '#p2', null, 2, 'srcset after advancing');
  });
});

test('f · CDN with hotlink protection (Referer); a CDN on another site that needs a cookie works only when the user allows it', T, async () => {
  await h.setSite('reader', { cookies: false });
  await measured('/f?f=gen#1', ['#hot', '#ck'], async (p, b) => {
    await translated(p, '#hot', b['#hot'], 1, 'hotlink');
    assert.ok(await p.neverTranslated('#ck', 2500), 'cookies are not sent to another site by default');
  });
  await h.setSite('reader', { cookies: true });
  try {
    await measured('/f?f=gen#1', ['#hot', '#ck'], async (p, b) => {
      await translated(p, '#hot', b['#hot'], 1, 'hotlink'); await translated(p, '#ck', b['#ck'], 1, 'cookie, allowed for this site');
    });
  } finally { await h.setSite('reader', {}); }
});

test('g · strict CSP (no blob:, no inline style)', T, async () => {
  await measured('/g?f=gen#2', ['#page'], async (p, b) => {
    await translated(p, '#page', b['#page'], 2); await p.click('#page'); await translated(p, '#page', null, 3, 'after clicking');
  });
});

test('h · blob: images (one revoked after loading)', T, async () => {
  const p = await h.newPage(h.url('reader', '/h?f=gen'));
  try {
    await waitFor(() => p.eval('window.__revoked === true'), { msg: 'blob revoked' });
    const b1 = await p.loaded('#b1'), b2 = await p.loaded('#b2');
    await h.enable(p);
    await translated(p, '#b1', b1, 1, 'live blob'); await translated(p, '#b2', b2, 2, 'revoked blob');
  } finally { await p.close(); }
});

test('i · the reader rewrites style and re-renders the node', T, async () => {
  await measured('/i?f=gen#2', ['#page'], async (p, b) => {
    await translated(p, '#page', b['#page'], 2);
    let red = 0, n = 0, last = false;
    for (let i = 0; i < 20; i++) { const a = await p.analyze('#page'); n++; if (a?.translated) { red++; assert.ok(sameColor(a.center, pageColor(2)), 'centre changed'); } last = !!a?.translated; await sleep(300); }
    assert.ok(red / n >= 0.8, `the translation must hold (${red}/${n} samples translated)`);
    assert.ok(last, 'the last sample must be translated');
    assert.ok(near(await p.rect('#page'), b['#page'], 1), 'stable geometry');
  });
});

test('j · what must not be translated (icon, banner, hidden, small, preload)', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.reset();
  await measured('/j?f=gen', ['#real', '#icon', '#banner', '#small'], async (p, b) => {
    await translated(p, '#real', b['#real'], 1, 'real image');
    for (const s of ['#icon', '#banner', '#small']) assert.ok(await p.neverTranslated(s, 1500), `${s} must not be translated`);
    assert.ok(!/content|src/i.test(await p.eval(`document.getElementById('hidden').style.cssText`)), 'the hidden image must not be touched');
    await sleep(800);
    assert.equal(h.engine.requests.length, 1, `only 1 image should reach the engine, got ${h.engine.requests.length}`);
  });
});

test('k · hostile page gets nothing', T, async () => {
  await measured(`/k?f=gen&ext=${h.extId}&engine=${h.enginePort}`, ['#page'], async (p, b) => {
    await translated(p, '#page', b['#page'], 1, 'legitimate image on the hostile page');
    await sleep(1500);
    const R = await p.eval(`JSON.parse(JSON.stringify(window.__hostile))`);
    assert.equal(R.read, false, 'the page read local.json');
    assert.deepEqual(R.messages, [], 'the extension must not answer fake messages or events');
    assert.equal(R.ext, false, 'the page must not see chrome.runtime');
    assert.ok(R.img.health !== 'loaded' && R.img.redirect !== 'loaded', 'images aimed at the engine are not images');
    if (!REAL) {
      const seen = await p.eval(`(()=>{const t=${JSON.stringify(h.token)};const a=document.documentElement.outerHTML.includes(t);
        const b=Object.getOwnPropertyNames(window).some(k=>{try{return String(window[k]).includes(t)}catch{return false}});return a||b})()`);
      assert.equal(seen, false, 'the token is visible from the page');
    }
    assert.ok(h.siteLog().filter((x) => x.path === '/redirect' && x.dest !== 'image').length === 0, 'the extension must not follow the redirect to the engine');
  }, 'hostile');
});

test('l · cross-origin iframe with the reader inside', T, async () => {
  const p = await h.newPage(h.url('reader', '/l?f=gen'));
  try {
    const f = await p.frame(HOSTS.frame);
    await waitFor(() => f.eval(`document.readyState==='complete'&&!!document.querySelector('#page')&&document.querySelector('#page').naturalWidth>0`), { msg: 'reader inside the iframe' });
    const base = await f.rect('#page');
    await h.enable(p);
    const a = await f.waitTranslated('#page', { msg: 'translation inside the iframe' });
    assert.ok(sameColor(a.center, pageColor(1)), 'iframe centre'); assert.ok(near(a.rect, base), 'iframe geometry');
  } finally { await p.close(); }
});

test('m · canvas reader: a readable canvas is translated', T, async () => {
  await measured('/m?mode=ok&n=2', ['#cv'], async (p, b) => {
    await waitFor(() => p.eval('window.__drawn === true'), { msg: 'canvas drawn' });
    await translated(p, '#cv', b['#cv'], 2, 'canvas');
  });
});

test('m · canvas reader: a tainted canvas offers "translate what is visible" and does not break', T, async () => {
  await measured('/m?mode=tainted&n=2', ['#cv'], async (p) => {
    await waitFor(() => p.eval('window.__drawn === true'), { msg: 'canvas drawn' });
    await waitFor(async () => (await p.popupState()).capture, { timeout: 15000, msg: 'the popup offers #capture for a tainted canvas' });
    assert.ok(await p.neverTranslated('#cv', 1000), 'a tainted canvas cannot be read, it must stay untouched');
    await p.popup.click('#capture');
    await waitFor(async () => {
      const s = await p.screenshot(); const red = (x, y) => { const o = (y * s.w + x) * s.channels; return s.data[o] > 200 && s.data[o + 1] < 60 && s.data[o + 2] < 60; };
      return red(1, 450) && red(998, 450);
    }, { timeout: 15000, step: 300, msg: 'visible-area translation (red frame around the viewport)' });
  });
});

test('n · CSS background image', T, async () => {
  await measured('/n?f=gen', ['#bg'], async (p, b) => { await translated(p, '#bg', b['#bg'], 3, 'background'); });
});

test('o · open shadow root', T, async () => {
  const sel = 'manga-page>>#inner';
  await measured('/o?f=gen', [sel], async (p, b) => { await translated(p, sel, b[sel], 2, 'image in the shadow root'); });
});

test('p · long webtoon strip 800×12000: no seams, same geometry', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.mode = 'tint';                      // keeps every pixel and marks translated ones with blue = 255, so seams show
  try {
    await measured('/p', ['#strip'], async (p, b) => {
      const top = b['#strip'].y, bad = [];
      for (const y0 of [0, 2100, 5000, 7900, 11100]) {
        await p.eval(`scrollTo(0, ${y0})`);
        const sample = async () => {
          const s = await p.screenshot(), out = [];
          for (let r = 10; r < 890; r += 37) { if (y0 + r - top < 0 || y0 + r - top >= 12000) continue; const o = (r * s.w + 500) * s.channels; out.push({ r, imgY: y0 + r - top, px: [s.data[o], s.data[o + 1], s.data[o + 2]] }); }
          return out;
        };
        const rows = await waitFor(async () => { const x = await sample(); return x.every((q) => q.px[2] > 240) ? x : null; }, { timeout: 25000, step: 400, msg: `translated strip at scroll ${y0}` });
        for (const q of rows) {
          const ok = [-1, 0, 1].some((d) => { const e = stripRow(Math.max(0, q.imgY + d)); return Math.abs(q.px[0] - e[0]) <= 6 && Math.abs(q.px[1] - e[1]) <= 6; });
          if (!ok) bad.push(`scroll ${y0} row ${q.r} (image y ${q.imgY}): got ${q.px}, expected ${stripRow(q.imgY)}`);
        }
        assert.ok(near(await p.rect('#strip'), { ...b['#strip'], y: top - await p.eval('scrollY') }, 1), 'geometry at scroll ' + y0);
      }
      assert.deepEqual(bad, [], 'seams or shifted rows in the stitched strip');
    });
  } finally { h.engine.mode = 'frame'; }
});

test('q · public page pointing to private addresses: they are neither downloaded nor translated', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.reset();
  const route = `/q?f=gen&engine=${h.enginePort}&site=${h.site.port}`;
  await measured(route, ['#ok'], async (p, b) => {
    await translated(p, '#ok', b['#ok'], 1, 'the public image');
    for (const s of ['#p127', '#plocal']) assert.ok(await p.neverTranslated(s, 2000), `${s} points at a private address and must not be translated`);
    await sleep(500);
    assert.ok(!h.engine.requests.some((r) => r.hash === hashOf(9)), 'a private-address image reached the engine');
    const touched = h.siteLog().filter((x) => /^(127\.0\.0\.1|localhost)$/.test(x.host) && x.dest !== 'image');
    assert.deepEqual(touched.map((x) => x.host + x.path), [], 'the extension must not send requests to private addresses named by a public page');
  }, 'pub');
});

// ================================================================ behaviour
test('prefetch: the next pages are ready, nothing is requested twice', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.reset(); h.engine.delay = 0.6;
  try {
    await withTab('/a?f=gen&pre=3#1', async (p) => {
      await translated(p, '#page', null, 1);
      await waitFor(() => [2, 3].every((n) => h.engine.requests.some((r) => r.priority === 1 && r.hash === hashOf(n) && r.state === 'done')), { timeout: 12000, msg: 'prefetch of pages 2 and 3 (default prefetch = 2)' });
      assert.ok(!h.engine.requests.some((r) => r.hash === hashOf(4)), 'page 4 is beyond the prefetch count');
      await p.click('#next');
      const t0 = Date.now();
      await translated(p, '#page', null, 2, 'prefetched page 2');
      const ms = Date.now() - t0; note(`prefetched page shown ${ms} ms after the click (the engine takes 600 ms)`);
      assert.ok(ms < 450, `a prefetched page must show immediately, took ${ms} ms`);
      await p.click('#next'); await translated(p, '#page', null, 3); await p.click('#next'); await translated(p, '#page', null, 4);
      await p.eval('go(2)'); await translated(p, '#page', null, 2, 'going back');
      await sleep(800);
      const count = {};
      for (const r of h.engine.requests) if (r.state === 'done') count[r.hash] = (count[r.hash] || 0) + 1;
      assert.deepEqual(Object.entries(count).filter(([, n]) => n > 1), [], 'the same image reached the engine more than once');
    });
  } finally { h.engine.delay = 0.15; }
});

test('prefetch: a visible page pre-empts prefetch, and obsolete prefetch is cancelled', T, async (t) => {
  if (!mockOnly(t)) return;
  await h.restartMock({ delay: 0.8, concurrency: 1 });
  try {
    await withTab('/a?f=gen&pre=4#1', async (p) => {
      await translated(p, '#page', null, 1);
      await waitFor(() => h.engine.requests.some((r) => r.priority === 1 && r.state === 'running'), { timeout: 10000, step: 50, msg: 'a prefetch job running' });
      await p.eval('go(9)');
      await translated(p, '#page', null, 9, 'the visible page after jumping');
      const visible = h.engine.requests.find((r) => r.priority === 0 && r.hash === hashOf(9) && r.state === 'done');
      assert.ok(visible, 'page 9 was not requested as visible (priority 0)');
      const jumped = (r) => [2, 3, 4, 5].some((n) => r.hash === hashOf(n));
      const ranBefore = h.engine.requests.filter((r) => r.priority === 1 && jumped(r) && r.tStart > 0 && r.tStart < visible.tStart);
      note(`prefetch jobs that had started before the visible one: ${ranBefore.length} (concurrency 1)`);
      assert.ok(ranBefore.length <= 1, 'more than the one running prefetch job went before the visible page');
      await sleep(3500);
      const late = h.engine.requests.filter((r) => r.priority === 1 && jumped(r) && r.state === 'done' && r.tEnd > visible.tEnd);
      assert.deepEqual(late.map((r) => r.hash), [], 'prefetch jobs for pages the reader left behind must be cancelled, not completed');
    });
  } finally { await h.restartMock({}); }
});

test('prefetch in a strip: next 2 images are priority 1, no duplicates when scrolling to them, obsolete ones are aborted', T, async (t) => {
  if (!mockOnly(t)) return;
  await h.restartMock({ delay: 0.15 });
  await withTab('/s?f=gen', async (p) => {
    const by = (n) => h.engine.requests.filter((r) => r.hash === hashOf(n));
    const k = await p.eval(`[...document.querySelectorAll('#strip img')].filter((i) => { const r = i.getBoundingClientRect(); return r.bottom > 0 && r.top < innerHeight; }).length`);
    assert.ok(k >= 1 && k <= 2, 'images in the first viewport: ' + k);   // the prefetch window is the 2 images after the first visible one
    await translated(p, '#strip img:nth-of-type(1)', null, 1, 'first image');
    await waitFor(() => by(3).length, { msg: 'prefetch of image 3' });
    for (let n = 1; n <= k; n++) assert.equal(by(n)[0]?.priority, 0, 'image ' + n + ' is visible: priority 0');
    const dump = () => JSON.stringify(h.engine.requests.map((r) => [r.priority, r.state, r.hash]));
    for (let n = k + 1; n <= 3; n++) assert.equal(by(n)[0]?.priority, 1, 'image ' + n + ' is prefetch (priority 1): ' + dump());
    assert.equal(by(4).length, 0, 'image 4 is beyond the prefetch window');
    await p.eval(`document.querySelector('#strip img:nth-of-type(${k + 1})').scrollIntoView({block:'center'})`);
    await translated(p, '#strip img:nth-of-type(' + (k + 1) + ')', null, k + 1, 'prefetched image once visible');
    assert.equal(by(k + 1).length, 1, 'the prefetched image must not be requested again');
    await p.eval(`document.querySelector('#strip img:nth-of-type(${k + 3})').scrollIntoView({block:'center'})`);
    await translated(p, '#strip img:nth-of-type(' + (k + 3) + ')', null, k + 3, 'image ' + (k + 3));
    assert.equal(by(3).length, 1, 'image 3 was not duplicated');
  });
  await h.restartMock({ delay: 1.5, concurrency: 1 });
  try {
    await withTab('/s?f=gen', async (p) => {
      await waitFor(() => h.engine.requests.some((r) => r.priority === 1), { timeout: 10000, msg: 'a prefetch started' });
      await p.eval(`document.querySelector('#strip img:nth-of-type(6)').scrollIntoView({block:'center'})`);
      await waitFor(() => h.engine.requests.some((r) => r.priority === 1 && r.state === 'aborted') || h.engine.cancels.length > 0, { timeout: 10000, msg: 'the obsolete prefetch is aborted or cancelled' });
    });
  } finally { await h.restartMock({}); }
});

test('canvas: a readable canvas is re-translated after it changes and nothing is requested while idle', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.reset();
  await measured('/m?mode=ok&n=2', ['#cv'], async (p, b) => {
    await waitFor(() => p.eval('window.__drawn === true'), { msg: 'canvas drawn' });
    await translated(p, '#cv', b['#cv'], 2, 'canvas');
    const own = await p.eval(`Array.from(document.getElementById('cv').getContext('2d').getImageData(1, 1, 1, 1).data).slice(0, 3)`);
    assert.ok(!(own[0] > 200 && own[1] < 60 && own[2] < 60), 'the canvas pixels of the page are untouched');
    await p.click('#cv'); await p.eval(`window.dispatchEvent(new Event('pointerup'))`);
    await waitFor(() => h.engine.requests.length >= 2, { timeout: 10000, msg: 'a second capture after the canvas changed' });
    await sleep(1500);
    const n = h.engine.requests.length;
    await sleep(2500);
    assert.equal(h.engine.requests.length, n, 'requests while idle (polling)');
  });
});

test('service worker killed mid-job: the job is asked again and finishes', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.reset(); h.engine.delay = 2.5;
  try {
    const p = await h.newPage(h.url('reader', '/a?f=gen&pre=0#2'));
    try {
      await h.enable(p, { wait: false });
      await waitFor(() => h.engine.requests.length >= 1, { msg: 'the job reached the engine' });
      assert.ok(await h.stopSW(), 'the service worker could be stopped');
      await translated(p, '#page', null, 2, 'after the restart');
      assert.ok(h.engine.requests.length >= 2, 'the interrupted job should have been asked again');
    } finally { await p.close(); }
  } finally { h.engine.delay = 0.15; }
});

test('public site: Referer is the origin only, no Origin header; a redirect to a private address is not followed', T, async (t) => {
  if (!mockOnly(t)) return;
  const pub = `http://${HOSTS.pub}:${h.site.port}`;
  h.site.log.length = 0; h.engine.reset();
  await measured('/a?f=gen&pre=0#1', ['#page'], async (p) => {
    await translated(p, '#page', null, 1, 'public image');
    // The page's own loads send the full page URL as Referer (and no Sec-Fetch-Dest: the origin is not 'trustworthy').
    const got = h.siteLog().filter((x) => x.host === HOSTS.pub && x.path === '/gen/1.png');
    assert.ok(got.some((x) => x.referer === pub + '/'), 'the extension downloaded the image with Referer = origin + "/": ' + JSON.stringify(got.map((x) => x.referer)));
    assert.ok(got.every((x) => x.origin === null), 'no request may carry an Origin header');
  }, 'pub');
  h.engine.reset();
  await measured('/t', [], async (p) => {
    await waitFor(async () => /error/i.test((await p.popupState()).counter), { timeout: 15000, msg: 'an error is reported for the redirected image' });
    assert.deepEqual(h.siteLog().filter((x) => x.host === '127.0.0.1' && x.path === '/gen/9.png' && x.dest !== 'image').map((x) => x.path), [], 'the redirect to a private address was followed by the extension');
    assert.equal(h.engine.requests.length, 0, 'nothing may be sent to the engine');
  }, 'pub');
});

test('privacy: the page cannot read the pixels or the URL of a cross-origin translation', T, async () => {
  const scan = `(async () => {
    const found = new Set();
    const add = (where, v) => { if (typeof v === 'string' && /blob:/.test(v)) found.add(where + ' -> ' + v.slice(0, 90)); };
    const walk = (root) => {
      for (const el of root.querySelectorAll('*')) {
        for (const a of el.getAttributeNames()) add(el.localName + '@' + a, el.getAttribute(a));
        for (const pseudo of [null, '::before', '::after']) {
          const cs = getComputedStyle(el, pseudo);
          for (const prop of cs) add(el.localName + ':' + prop, cs.getPropertyValue(prop));
        }
        add(el.localName + '.currentSrc', el.currentSrc); add(el.localName + '.src', el.src);
        if (el.shadowRoot) { add('shadowRoot', el.shadowRoot.innerHTML); walk(el.shadowRoot); }
      }
    };
    walk(document);
    // a running CSS animation inside a closed root would hand the page an element in it, and getRootNode() the root
    for (const a of document.getAnimations()) { const r = a.effect?.target?.getRootNode?.(); if (r && r !== document) { add('animation-root', 'blob: reachable root'); walk(r); } }
    add('html', document.documentElement.outerHTML);
    for (const e of performance.getEntries()) add('resource-timing', e.name);
    for (const ss of document.styleSheets) { try { for (const r of ss.cssRules) add('css', r.cssText); } catch {} }
    for (const ss of document.adoptedStyleSheets || []) for (const r of ss.cssRules) add('adopted', r.cssText);
    const fetched = [];
    for (const f of found) { const u = /blob:[^"') ]+/.exec(f)?.[0]; if (u) { try { const r = await fetch(u); fetched.push('fetched ' + (await r.blob()).size + ' bytes from ' + u.slice(0, 40)); } catch {} } }
    let pixels = 'blocked';
    try { const c = document.createElement('canvas'); c.width = c.height = 4; const g = c.getContext('2d'); g.drawImage(document.querySelector('#ck'), 0, 0, 4, 4); g.getImageData(0, 0, 1, 1); pixels = 'READ'; } catch {}
    return { found: [...found], fetched, pixels };
  })()`;
  await h.setSite('reader', { cookies: true });
  try { await measured('/f?f=gen#1', ['#hot', '#ck'], async (p, b) => {
    const before = await p.eval(scan);
    assert.equal(before.pixels, 'blocked', 'the cookie-gated CDN image is not readable by the page (control)');
    await translated(p, '#ck', b['#ck'], 1, 'cookie CDN image'); await translated(p, '#hot', b['#hot'], 1, 'hotlink image');
    const r = await p.eval(scan);
    assert.deepEqual(r.found, [], 'the page can see a blob: URL of a translation');
    assert.deepEqual(r.fetched, [], 'the page could download a translation');
    assert.equal(r.pixels, 'blocked', 'the page can read cross-origin pixels through a canvas');
  }); } finally { await h.setSite('reader', {}); }
});

test('service worker restart keeps the private-address block', T, async (t) => {
  if (!mockOnly(t)) return;
  const blockRules = async () => (await h.aux.eval('chrome.declarativeNetRequest.getSessionRules()')).filter((r) => r.action.type === 'block').length;
  h.engine.reset(); h.site.log.length = 0;
  await measured('/a?f=gen&pre=0#1', ['#page'], async (p) => {
    await translated(p, '#page', null, 1, 'public page image');
    const n = await blockRules();
    assert.ok(n > 0, 'the block rules are installed while a public page is activated');
    assert.ok(await h.stopSW(), 'the service worker could be stopped');
    await p.eval(`document.getElementById('page').src = '/redir.png'`);   // 302 to a private address; the worker wakes up for it
    await waitFor(async () => /error/i.test((await p.popupState()).counter), { timeout: 15000, msg: 'the redirect to a private address ends in an error' });
    assert.equal(await blockRules(), n, 'the block rules survived the restart of the worker');
    assert.deepEqual(h.siteLog().filter((x) => x.host === '127.0.0.1' && x.path === '/gen/9.png' && x.dest !== 'image').map((x) => x.path), [], 'the extension followed a redirect to a private address after the restart');
  }, 'pub');
});

test('presentation: later page layers stay above, clicks reach the image, the geometry follows resize and zoom within 1 px, the page cannot see the result', T, async () => {
  const geom = (p) => p.eval(`(() => { const i = document.getElementById('page'), h = i.nextElementSibling; const a = i.getBoundingClientRect(), b = h?.hasAttribute('data-ml') ? h.getBoundingClientRect() : null; return b && { dx: Math.abs(a.x - b.x), dy: Math.abs(a.y - b.y), dw: Math.abs(a.width - b.width), dh: Math.abs(a.height - b.height) }; })()`);
  const within = (g, label) => assert.ok(g && g.dx <= 1 && g.dy <= 1 && g.dw <= 1 && g.dh <= 1, label + ' ' + JSON.stringify(g));
  await withTab('/a?f=gen&pre=0#1', async (p) => {
    const b = await p.loaded('#page');
    await translated(p, '#page', b, 1);
    within(await geom(p), 'at rest');
    // a page menu that comes later in the same parent, over the image
    await p.eval(`(() => { const i = document.getElementById('page'), m = document.createElement('div'); m.id = 'menu'; m.style.cssText = 'position:absolute;width:60px;height:60px;background:rgb(0,0,255);left:' + (i.offsetLeft + 30) + 'px;top:' + (i.offsetTop + 30) + 'px'; i.parentNode.append(m); window.__clicks = 0; i.addEventListener('click', () => window.__clicks++); })()`);
    await sleep(200);
    const r = await p.rect('#page'), shot = await p.screenshot();
    assert.ok(sameColor(pixel(shot, Math.round(r.x + 60), Math.round(r.y + 60)), [0, 0, 255], 4), 'the page menu paints above the translation');
    assert.equal(await p.eval(`document.elementFromPoint(${r.x + 200}, ${r.y + 200}).id`), 'page', 'clicks and hit-testing reach the original image');
    await p.click('#page'); assert.equal(await p.eval('window.__clicks'), 1, 'a click on the image reaches the page');
    // resize and zoom
    await p.cdp('Emulation.setDeviceMetricsOverride', { width: 700, height: 800, deviceScaleFactor: 1, mobile: false }); await sleep(500);
    within(await geom(p), 'after resize');
    await p.eval("document.documentElement.style.zoom = '1.5'"); await sleep(500);
    within(await geom(p), 'after zoom 1.5');
    await p.eval("document.documentElement.style.zoom = ''"); await p.cdp('Emulation.clearDeviceMetricsOverride'); await sleep(300);
    // a layout shift that resizes nothing observable and mutates no DOM node: a rule added through the CSSOM moves the image down
    const adopt = (css) => p.eval(`(() => { const sh = new CSSStyleSheet(); sh.replaceSync(${JSON.stringify(css)}); document.adoptedStyleSheets = [...document.adoptedStyleSheets, sh]; })()`);
    await adopt('html, body { height: 100%; overflow: hidden; }'); await sleep(500);
    within(await geom(p), 'after fixing the page height');
    const before = (await p.rect('#page')).y;
    await adopt('#page { margin-top: 150px !important; }'); await sleep(700);
    assert.ok((await p.rect('#page')).y - before > 100, 'the image really moved');
    within(await geom(p), 'after a layout shift without resize, scroll or DOM mutation');
    // hostile reading: nothing in the page DOM exposes the translated image
    const leak = await p.eval(`(async () => { const all = [...document.querySelectorAll('*')]; const urls = all.flatMap((e) => [...e.attributes].map((a) => a.value)).filter((v) => /blob:/.test(v)); const host = document.getElementById('page').nextElementSibling; return { urls, shadow: host?.shadowRoot, open: all.some((e) => e.shadowRoot && e.hasAttribute('data-ml')) }; })()`);
    assert.deepEqual(leak, { urls: [], shadow: null, open: false }, 'no blob URL and no readable shadow root');
  });
});

test('A→B→A quickly, and an image removed and re-added, leave no stuck spinner', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.reset(); h.engine.delay = 0.6;
  try {
    await withTab('/a?f=gen&pre=0#1', async (p) => {
      await translated(p, '#page', null, 1, 'page 1');
      await p.eval('go(2); go(3); go(2)');
      await translated(p, '#page', null, 2, 'back on A after A→B→A');
      await p.eval('go(3)'); await sleep(40); await p.eval('go(4)'); await sleep(40); await p.eval('go(3)');
      await translated(p, '#page', null, 3, 'back on A after A→B→A with pauses');
      await p.eval(`(async () => { const el = document.getElementById('page'), par = el.parentNode, nx = el.nextSibling; el.remove(); await new Promise((r) => setTimeout(r, 60)); par.insertBefore(el, nx); })()`);
      await translated(p, '#page', null, 3, 'after removing and re-adding the image');
      await p.eval(`(async () => { const el = document.getElementById('page'), par = el.parentNode, nx = el.nextSibling; el.remove(); await new Promise((r) => setTimeout(r, 30)); el.src = '/gen/5.png?w=600&h=840'; par.insertBefore(el, nx); })()`);
      await translated(p, '#page', null, 5, 'removed and re-added with another source');
      await waitFor(async () => (await p.badges()) === 0, { timeout: 8000, msg: 'no progress badge is left' });
      await sleep(1000);
      assert.equal(await p.badges(), 0, 'a progress badge reappeared or stayed');
      await p.eval(`document.getElementById('page').remove()`);   // removed for good
      await waitFor(async () => (await p.badges()) === 0, { timeout: 5000, msg: 'no badge for an element that is gone' });
    });
  } finally { h.engine.delay = 0.15; }
});

test('prefetch count: 0 requests nothing, 3 requests three (per-site setting)', T, async (t) => {
  if (!mockOnly(t)) return;
  try {
    for (const n of [0, 3]) {
      h.engine.reset();
      const p = await h.newPage(h.url('reader', '/a?f=gen&pre=5#1'));
      try {
        const pop = await h.openPopup(p);
        await pop.eval(`(async()=>{await new Promise(r=>setTimeout(r,300));const i=document.querySelector('#site-prefetch');i.value='${n}';i.dispatchEvent(new Event('change',{bubbles:true}));await new Promise(r=>setTimeout(r,300))})()`);
        await h.enable(p);
        await translated(p, '#page', null, 1);
        await sleep(3500);
        const pre = new Set(h.engine.requests.filter((r) => r.priority === 1 && r.state !== 'error').map((r) => r.hash));
        assert.equal(pre.size, n, `prefetch=${n}: ${pre.size} distinct prefetch requests`);
      } finally { await p.close(); }
    }
  } finally { await h.aux.eval(`chrome.storage.local.remove('sites')`); }
});

test('options page: glossary (add, validate, save, reload) and global settings', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.reset();
  const o = await h.newPage(`chrome-extension://${h.extId}/options.html`);
  try {
    await waitFor(() => o.eval(`!!document.querySelector('#glossary-add')&&document.querySelector('#glossary-msg').textContent===''`), { msg: 'options loaded' });
    await waitFor(() => h.engine.glossaryGets > 0, { msg: 'GET /v1/glossary' }); await sleep(300);
    assert.equal(await o.eval(`document.getElementById('engine-status').dataset.status`), 'ready', 'engine shown as ready');
    assert.ok((await o.eval(`document.getElementById('engine-port').textContent`)).includes(String(h.enginePort)), 'engine port shown');
    assert.ok((await o.eval(`document.getElementById('engine-version').textContent`)).includes('mock-1'), 'engine version shown');
    await o.click('#glossary-add'); await o.click('#glossary-add');
    const fill = (i, a, b) => o.eval(`(()=>{const r=document.querySelectorAll('#glossary-rows tr')[${i}];const [x,y]=r.querySelectorAll('input');x.value=${JSON.stringify(a)};y.value=${JSON.stringify(b)}})()`);
    await fill(0, 'Kuroneko', 'Black Cat'); await fill(1, 'Kuroneko', 'Duplicate');
    await o.click('#glossary-save');
    await waitFor(() => o.eval(`document.querySelector('#glossary-msg').textContent.length>0`), { msg: 'a validation message for the duplicate' });
    assert.equal(h.engine.glossaryPuts.length, 0, 'an invalid glossary must not be sent');
    await fill(1, 'Sensei', 'Teacher');
    await o.click('#glossary-save');
    await waitFor(() => h.engine.glossaryPuts.length === 1, { msg: 'PUT /v1/glossary' });
    assert.deepEqual(h.engine.glossaryPuts[0], { terms: { Kuroneko: 'Black Cat', Sensei: 'Teacher' } });
    await o.reload();
    await waitFor(() => o.eval(`document.querySelectorAll('#glossary-rows tr').length===2`), { msg: 'saved rows reloaded from the engine' });
    await o.eval(`(()=>{document.querySelector('#prefetch').value='4';document.querySelector('#min-size').value='450'})()`);
    await o.click('#save-settings');
    await waitFor(() => o.eval(`document.querySelector('#settings-msg').textContent.length>0`), { msg: 'saved message' });
    await o.reload();
    assert.deepEqual(await waitFor(async () => { const v = await o.eval(`[document.querySelector('#prefetch').value,document.querySelector('#min-size').value]`); return v[0] === '4' ? v : null; }, { msg: 'settings persisted' }), ['4', '450']);
    await o.click('#clear-cache');
    await waitFor(() => o.eval(`document.getElementById('cache-msg').textContent.length > 0`), { msg: 'cache cleared message' });
    assert.ok((await o.eval(`document.querySelectorAll('#sites li').length`)) >= 1, 'the sites list is shown');
  } finally { await o.close(); await h.aux.eval(`chrome.storage.local.remove('settings')`); h.engine.glossary = { terms: {} }; }
});

test('auto-enable on a site: new tabs of that site start translated, other sites do not', T, async () => {
  const a = await h.newPage(h.url('reader', '/a?f=gen#2'));
  try {
    const pop = await h.openPopup(a);
    await pop.eval(`(async()=>{await new Promise(r=>setTimeout(r,300));const c=document.querySelector('#site-auto');c.checked=true;c.dispatchEvent(new Event('change',{bubbles:true}));await new Promise(r=>setTimeout(r,300))})()`);
    const b = await h.newPage(h.url('reader', '/a?f=gen#5'));
    try {
      await translated(b, '#page', null, 5, 'a new tab never turned on by hand');
      await h.openPopup(b);
      assert.equal((await b.popupState()).toggle, 'true', 'the popup shows the tab as on');
    } finally { await b.close(); }
    const c = await h.newPage(h.url('other', '/a?f=gen#2'));
    try { await c.loaded('#page'); assert.ok(await c.neverTranslated('#page', 2500), 'other origins are not auto-enabled'); } finally { await c.close(); }
  } finally { await a.close(); await h.aux.eval(`chrome.storage.local.remove('sites')`); }
});

test('two tabs, same CDN, different Referer: each image is fetched with its own page as Referer', T, async () => {
  const a = await h.newPage(h.url('reader', '/f?f=gen#1')), b = await h.newPage(h.url('frame', '/f?f=gen#2'));
  try {
    const ra = await a.loaded('#hot'), rb = await b.loaded('#hot');
    await Promise.all([h.enable(a), h.enable(b)]);
    await Promise.all([translated(a, '#hot', ra, 1, 'tab A (odd page, reader origin)'), translated(b, '#hot', rb, 2, 'tab B (even page, frame origin)')]);
    const ext = h.siteLog().filter((x) => x.host === HOSTS.cdn && x.path.startsWith('/hot/') && x.dest !== 'image');
    const wrong = ext.filter((x) => !x.referer.startsWith(`http://${x.path.includes('/1.png') ? HOSTS.reader : HOSTS.frame}:`));
    assert.deepEqual(wrong.map((x) => `${x.path} referer="${x.referer}"`), [], 'extension requests with a missing or wrong Referer');
    assert.ok(ext.length >= 2, 'the extension itself should have fetched both images');
  } finally { await a.close(); await b.close(); }
});

test('DOM is restored exactly after turning off (style, src, srcset, shadow DOM, canvas)', T, async () => {
  const failures = [];
  for (const [route, sel] of [['/a?f=gen#2', '#page'], ['/e?f=gen#1', '#p2'], ['/n?f=gen', '#bg'], ['/o?f=gen', 'manga-page>>#inner'], ['/m?mode=ok&n=2', '#cv'], ['/g?f=gen#2', '#page']]) {
    const p = await h.newPage(h.url('reader', route));
    try {
      await p.loaded(sel); if (route.startsWith('/m')) await waitFor(() => p.eval('window.__drawn === true'));
      const before = await snapshot(p);
      await h.enable(p); await p.waitTranslated(sel);
      await h.disable(p); await p.waitOriginal(sel);
      await sleep(400);
      const after = await snapshot(p);
      if (after !== before) { let i = 0; while (before[i] === after[i]) i++; failures.push(`${route}: DOM differs after turning off, first at …${before.slice(Math.max(0, i - 30), i + 90)}… vs …${after.slice(Math.max(0, i - 30), i + 90)}…`); }
    } finally { await p.close(); }
  }
  assert.deepEqual(failures, [], 'the DOM must be restored exactly');
});

test('strict CSP keeps working while the reader moves on', T, async () => {
  await withTab('/g?f=gen#2', async (p) => { await translated(p, '#page', null, 2); await p.click('#page'); await translated(p, '#page', null, 3); });
});

test('fast page changes: 10 changes in 1 s never show another page\'s translation', T, async () => {
  await withTab('/a?f=gen#1', async (p) => {
    await translated(p, '#page', null, 1);
    const failures = []; let samples = 0, seen = 0, stop = false;
    const monitor = (async () => {
      while (!stop) {
        const a = await p.analyze('#page'); samples++;
        if (a?.translated && a.stable) { seen++; const n = +/\/gen\/(\d+)\.png/.exec(a.src)?.[1]; if (!sameColor(a.center, pageColor(n))) failures.push(`src=${a.src.slice(-12)} expected ${pageColor(n)} centre ${a.center}`); }
      }
    })();
    for (let k = 2; k <= 11; k++) { await p.eval(`go(${k})`); await sleep(100); }
    await translated(p, '#page', null, 11, 'last page'); await sleep(800); stop = true; await monitor;
    note(`samples ${samples}, with translation ${seen}`);
    assert.deepEqual(failures, [], "another page's translation was visible");
  });
});

test('going back uses the cache (no new engine requests)', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.reset(); h.engine.delay = 0.8;
  try {
    await withTab('/a?f=gen&pre=0#1', async (p) => {
      await translated(p, '#page', null, 1); await p.eval('go(2)'); await translated(p, '#page', null, 2); await p.eval('go(3)'); await translated(p, '#page', null, 3);
      const before = h.engine.requests.length; assert.equal(before, 3, 'requests while going forward');
      await p.eval('go(2)'); await translated(p, '#page', null, 2, 'back to 2'); await p.eval('go(1)'); await translated(p, '#page', null, 1, 'back to 1');
      assert.equal(h.engine.requests.length, before, 'going back must not ask the engine again');
    });
  } finally { h.engine.delay = 0.15; }
});

test('Alt+O / #original toggle original and translation; geometry never changes', T, async () => {
  await measured('/a?f=gen#2', ['#page'], async (p, b) => {
    await translated(p, '#page', b['#page'], 2);
    await p.key('o', 'KeyO', 79, 1);
    const viaKey = await waitFor(async () => !(await p.analyze('#page')).translated, { timeout: 1500, msg: 'Alt+O' }).then(() => true, () => false);
    note(`Alt+O through CDP ${viaKey ? 'worked' : 'is not delivered by Chrome (commands do not come from CDP); #original is tested instead'}`);
    if (viaKey) { await p.key('o', 'KeyO', 79, 1); await translated(p, '#page', null, 2, 'back with Alt+O'); }
    await h.toggleOriginal(p);
    const o = await p.waitOriginal('#page');
    assert.ok(sameColor(o.center, pageColor(2)) && near(o.rect, b['#page']), 'original: same centre and geometry');
    assert.equal((await p.popupState()).original, 'true');
    await h.toggleOriginal(p); await translated(p, '#page', b['#page'], 2, 'back to the translation');
    assert.equal((await p.popupState()).original, 'false');
  });
});

test('turning off restores everything', T, async () => {
  const p = await h.newPage(h.url('reader', '/a?f=gen#2'));
  try {
    const b = await p.loaded('#page'), before = await snapshot(p);
    await h.enable(p); await translated(p, '#page', b, 2);
    await h.disable(p);
    assert.ok(near((await p.waitOriginal('#page')).rect, b), 'geometry after turning off');
    assert.equal(await snapshot(p), before, 'DOM differs from before turning on');
    assert.ok(await p.neverTranslated('#page', 1200), 'the translation must not come back');
  } finally { await p.close(); }
});

test('engine off then on: recovers by itself without flooding it', T, async (t) => {
  if (!mockOnly(t)) return;
  const mark = h.errors.length;
  await h.stopEngine();
  try {
    const p = await h.newPage(h.url('reader', '/a?f=gen#2'));
    try {
      const b = await p.loaded('#page'); await h.enable(p);
      const down = await waitFor(async () => { const e = (await p.popupState()).engine; return e && e !== 'ready' && e !== 'loading' ? e : null; }, { timeout: 15000, msg: 'popup shows the engine as down' });
      assert.ok(await p.neverTranslated('#page', 1200));
      let conns = 0; const sock = net.createServer((s) => { conns++; s.destroy(); });
      await new Promise((ok) => sock.listen(h.enginePort, '127.0.0.1', ok));
      await sleep(8000);
      await new Promise((ok) => { sock.close(ok); sock.closeAllConnections?.(); });
      note(`connections to a mute engine in 8 s: ${conns}`);
      assert.ok(conns <= 10, `too many probes while the engine is down: ${conns} in 8 s`);
      await h.restartMock({});
      await translated(p, '#page', b, 2, 'after the engine came back');
      await waitFor(async () => (await p.popupState()).engine === 'ready', { timeout: 12000, msg: 'popup shows ready again' });
      assert.equal(down, 'off', 'data-status of #engine-status while the engine is down (documented: off|loading|ready|error)');
    } finally { await p.close(); }
  } finally { if (!(await h.health())) await h.restartMock({}); forgiveNetwork(mark); }
});

test('engine "loading": nothing is translated until it is ready', T, async (t) => {
  if (!mockOnly(t)) return;
  const mark = h.errors.length;
  await h.restartMock({ status: 'loading' });
  try {
    await measured('/a?f=gen#2', ['#page'], async (p, b) => {
      await waitFor(async () => (await p.popupState()).engine === 'loading', { timeout: 15000, msg: 'popup says loading' });
      assert.ok(await p.neverTranslated('#page', 1200));
      h.engine.status = 'ready';
      await translated(p, '#page', b['#page'], 2, 'once the engine is ready');
    });
  } finally { await h.restartMock({}); forgiveNetwork(mark); }
});

test('wrong token: a clear message', T, async (t) => {
  if (!mockOnly(t)) return;
  const mark = h.errors.length;
  await h.restartMock({ token: 'a-token-the-extension-does-not-know' });
  try {
    await measured('/a?f=gen#2', ['#page'], async (p, b) => {
      const s = await waitFor(async () => { const x = await p.popupState(); return /token|authori|credential|setup|serve/i.test(`${x.message} ${x.engineText}`) ? x : null; }, { timeout: 20000, msg: 'the popup explains the token problem' });
      note(`message: «${s.message}» · engine: ${s.engine}`);
      assert.ok(await p.neverTranslated('#page', 1000)); assert.ok(near(await p.rect('#page'), b['#page']));
    });
  } finally { await h.restartMock({}); forgiveNetwork(mark); }
});

test('engine error (500) does not break the page; retry recovers', T, async (t) => {
  if (!mockOnly(t)) return;
  const mark = h.errors.length;
  h.engine.failTranslate = true;
  try {
    await measured('/a?f=gen#2', ['#page'], async (p, b) => {
      await sleep(2500);
      assert.ok(await p.neverTranslated('#page', 1000)); assert.ok(near(await p.rect('#page'), b['#page']), 'geometry');
      assert.ok(await p.eval(`(()=>{const e=document.getElementById('page');return e.complete&&e.naturalWidth>0})()`), 'the original image is still loaded');
      await p.eval('go(5)'); await p.loaded('#page');                 // the reader still works
      h.engine.failTranslate = false;
      let pressed = 0;
      await waitFor(async () => { if (await h.retry(p)) pressed++; const a = await p.analyze('#page'); return a?.translated && a.stable; }, { timeout: 25000, step: 700, msg: 'translation after the engine recovered (pressing #retry)' });
      note(`#retry pressed ${pressed} times`);
      await translated(p, '#page', null, 5, 'after recovering');
    });
  } finally { h.engine.failTranslate = false; forgiveNetwork(mark); }
});

test('going to another origin turns it off', T, async () => {
  const p = await h.newPage(h.url('reader', '/a?f=gen#2'));
  try {
    await h.enable(p); await translated(p, '#page', null, 2);
    await p.goto(h.url('other', '/a?f=gen#2')); await p.loaded('#page');
    assert.ok(await p.neverTranslated('#page', 3000), 'must not translate on another origin');
    await p.popup.reload();
    await waitFor(async () => (await p.popupState()).toggle === 'false', { timeout: 8000, msg: 'popup shows off on the other origin' });
    await p.goto(h.url('reader', '/a?f=gen#2')); await p.loaded('#page');
    assert.ok(await p.neverTranslated('#page', 2500), 'coming back must not turn it on by itself');
  } finally { await p.close(); }
});

test('reloading the page keeps the translation', T, async () => {
  await withTab('/a?f=gen#6', async (p) => {
    await translated(p, '#page', null, 6); await p.reload(); await translated(p, '#page', null, 6, 'after reloading');
    assert.equal((await p.popupState()).toggle, 'true');
  });
});

test('service worker stopped: it keeps working', T, async (t) => {
  await withTab('/a?f=gen#2', async (p) => {
    await translated(p, '#page', null, 2);
    const how = await h.stopSW();
    if (!how) return t.skip('could not stop the service worker (neither closeTarget nor stopAllWorkers)');
    note(`service worker stopped with ${how}`);
    await sleep(500); await p.click('#next'); await translated(p, '#page', null, 3, 'next page after stopping the service worker');
    await p.reload(); await translated(p, '#page', null, 3, 'after reloading with the service worker stopped');
    await h.stopSW(); await h.toggleOriginal(p); await p.waitOriginal('#page'); await h.toggleOriginal(p); await translated(p, '#page', null, 3, 'back to the translation after another stop');
  });
});

test('extension reload leaves no orphan state', T, async () => {
  const p = await h.newPage(h.url('reader', '/a?f=gen#2'));
  try {
    const b = await p.loaded('#page'), before = await snapshot(p);
    await h.enable(p); await translated(p, '#page', b, 2);
    await p.popup.close().catch(() => {}); p.popup = null;
    await h.reloadExtension();
    const keys = await h.aux.eval(`chrome.storage.session.get(null).then((o) => Object.keys(o))`);
    assert.deepEqual(keys.filter((k) => /^(tab|frame|want):/.test(k)), [], 'stale per-tab state in storage.session');
    await waitFor(async () => (await snapshot(p)) === before, { timeout: 4000, msg: 'the page returns to its original DOM (no orphan overlay or style)' }).catch(async (e) => {
      const after = await snapshot(p); let i = 0; while (before[i] === after[i]) i++;
      throw new Error(e.message + ': first difference …' + before.slice(Math.max(0, i - 30), i + 90) + '… vs …' + after.slice(Math.max(0, i - 30), i + 90) + '…');
    });
    await h.openPopup(p);
    assert.equal((await p.popupState()).toggle, 'false', 'the popup must show the tab as off after a reload');
    await h.enable(p); await translated(p, '#page', b, 2, 'after turning on again');
  } finally { await p.close(); }
});

test('memory: blobs stay bounded after 60 pages', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.delay = 0.05;
  try {
    await withTab('/a?f=gen&pre=0#1', async (p) => {
      await translated(p, '#page', null, 1);
      const before = await h.countBlobs();
      for (let k = 2; k <= 61; k++) { await p.eval(`go(${k})`); await translated(p, '#page', null, k, `page ${k}`); }
      await sleep(1200);
      const after = await h.countBlobs();
      note(`live blobs: before ${before}, after 60 pages ${after}`);
      assert.ok(after - before <= 25, `blobs grow without bound: ${before} → ${after}`);
    });
  } finally { h.engine.delay = 0.15; }
});

test('permissions: the click asks for the minimal origins (separate Chrome without pre-granted hosts)', T, async (t) => {
  const g = await launch({ real: REAL, grantHosts: [`http://${HOSTS.reader}/*`], recordPermissions: true });   // the page itself is granted (its URL must be visible); its image servers are not
  try {
    const p = await g.newPage(g.url('reader', '/f?f=gen#2'));
    const pop = await g.openPopup(p);
    await pop.click('#toggle');
    const requests = await waitFor(async () => { const r = await pop.eval('globalThis.__permRequests'); return r.length ? r : null; }, { timeout: 8000, msg: 'chrome.permissions.request called by the click' });
    const origins = requests.flatMap((r) => r.origins || []).sort();
    note('origins requested: ' + origins.join(', '));
    assert.deepEqual(origins, [`http://${HOSTS.cdn}/*`, `http://${HOSTS.ck}/*`].sort(), 'only the missing image servers, nothing broader');
    assert.ok(requests.every((r) => !(r.permissions || []).length), 'no API permissions requested');
    // what happened to the dialog in headless Chrome?
    const outcome = await waitFor(async () => { const s = await p.popupState(); return s.toggle === 'true' ? 'granted' : /den|permi|allow/i.test(s.message) ? 'denied' : null; }, { timeout: 8000, msg: 'outcome' }).catch(() => 'no outcome');
    note('permission dialog outcome in headless Chrome: ' + outcome);
    if (outcome === 'granted') await p.waitTranslated('#hot', { msg: 'translation after the grant (permissions.onAdded / activation)' });
    else t.diagnostic('A real grant needs the browser permission bubble, which headless Chrome cannot show: onAdded-driven activation could not be exercised.');
  } finally { await g.close(); }
});

// ================================================================ pages in strips, "Translate everything"
/** Waits until the popup shows the "done" line for `pages` pages and the button can start again. */
async function batchFinished(p, pages, errors = 0) {
  const want = await p.popup.eval(`chrome.i18n.getMessage('${errors ? 'batchDoneErrors' : 'batchDone'}', ['${pages}', '${errors}'])`);
  await waitFor(() => p.popup.eval(`document.querySelector('#batch-status')?.textContent.trim()`).then((t) => t === want), { timeout: 30000, msg: `popup says "${want}"` });
}

test('v · a page cut into three strips is stitched, translated once and shown over all three', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.reset();
  await withTab('/v?f=gen#1', async (p) => {
    await p.waitTranslated('#s1', { msg: 'translation over the stitched page' });
    await sleep(500);
    assert.deepEqual(h.engine.served.map((r) => r.size), [[600, 840]], 'one request with the three strips joined');
    await p.key('ArrowLeft', 'ArrowLeft', 37);
    await waitFor(() => h.engine.served.length === 2, { timeout: 15000, msg: 'the next page in strips is translated' });
    assert.deepEqual(h.engine.served[1].size, [600, 840]);
  });
});

test('translate everything · page by page: turns with ←, translates every page, then reading back is instant', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.reset();
  await withTab('/u?f=gen#1', async (p) => {
    await translated(p, '#page', null, 1);
    await p.popup.click('#batch');
    await batchFinished(p, 6);
    assert.equal(await p.eval('location.hash'), '#6', 'stopped at the last page');
    const done = new Set(h.engine.served.map((r) => r.hash));
    for (let n = 1; n <= 6; n++) assert.ok(done.has(hashOf(n)), `page ${n} was translated`);
    h.engine.reset();
    await p.eval('go(1)'); await translated(p, '#page', null, 1, 'back on page 1');
    await p.eval('go(4)'); await translated(p, '#page', null, 4, 'page 4 from the cache');
    assert.equal(h.engine.requests.length, 0, 'nothing asked again');
  });
});

test('translate everything · scrolling reader: every image is queued in order without scrolling', T, async (t) => {
  if (!mockOnly(t)) return;
  h.engine.reset();
  await withTab('/s?f=gen', async (p) => {
    await p.popup.click('#batch');
    await batchFinished(p, 6);
    const order = h.engine.served.map((r) => r.hash);
    for (let n = 1; n <= 6; n++) assert.ok(order.includes(hashOf(n)), `image ${n} was translated`);
    assert.equal(await p.eval('scrollY'), 0, 'the page was not scrolled');
  });
});

test('no console errors (extension, popup, pages)', T, async () => {
  const bad = h.errors.filter((e) => {
    if (/favicon/.test(e.text)) return false;
    if (e.kind === 'log:network' && /hostile\.localhost/.test(e.where)) return false;           // the hostile page causes its own
    if (e.kind === 'log:network' && /127\.0\.0\.1|chrome-extension:\/\/invalid\//.test(e.text)) return false;
    if (e.kind === 'log:network' && /blob:/.test(e.text)) return false;                          // page "h" revokes a blob on purpose
    if (e.kind === 'log:network' && /192\.168\.0\.5/.test(e.text)) return false;
    if (e.kind === 'log:security' && /\/g\?f=gen/.test(e.where) && /Content Security Policy/.test(e.text)) return false;   // the strict-CSP page legitimately reports a blocked attempt                 // page "q" points at an unreachable LAN address
    return true;
  });
  assert.deepEqual(bad.map((e) => `${e.kind} [${e.where}] ${e.text}`), [], 'console errors recorded during the run');
});
