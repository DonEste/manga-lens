import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';

test('base64 round trip with large chunks and chunk iteration', async () => {
  const { toBase64, fromBase64, blobChunks, CHUNK } = await load('shared/base64.js');
  const u8 = new Uint8Array(5 * 1024 * 1024 + 7).map((_, i) => (i * 31) & 255);
  assert.deepEqual(fromBase64(toBase64(u8)), u8);
  const parts = [];
  for await (const b of blobChunks(new Blob([u8]))) parts.push(fromBase64(b));
  assert.equal(parts.length, Math.ceil(u8.length / CHUNK));
  assert.ok(Buffer.concat(parts).equals(Buffer.from(u8)));
});

test('private hosts', async () => {
  const { isPrivateHost: p } = await load('shared/hosts.js');
  for (const h of ['localhost', '127.0.0.1', '127.5.5.5', '10.1.2.3', '192.168.0.9', '172.16.0.1', '172.31.255.1', '169.254.1.1', '[::1]',
    '[fd12::1]', '[fe80::1]', 'printer.local', 'x.localhost', 'intranet', '0.0.0.0', '100.64.0.1', '[::ffff:7f00:1]', '[::ffff:c0a8:1]', 'nas.lan']) {
    assert.ok(p(h), h);
  }
  for (const h of ['example.com', '8.8.8.8', '172.32.0.1', '172.15.0.1', '192.169.0.1', 'cdn.site.co.jp', '[2606:4700::1111]', 'img.public.test']) {
    assert.ok(!p(h), h);
  }
});

test('image URL rules: public page vs local page, never the engine port', async () => {
  const { checkImageUrl: v } = await load('shared/hosts.js');
  const pub = { localPage: false, enginePort: 8777 };
  const loc = { localPage: true, enginePort: 8777 };
  assert.ok(v('https://cdn.example.com/a.jpg', pub).ok);
  for (const u of ['http://localhost/a.jpg', 'http://127.0.0.1:9000/a', 'http://192.168.1.2/a', 'http://[::1]/a', 'http://x.local/a', 'http://2130706433/a', 'http://0x7f.1/a']) {
    assert.equal(v(u, pub).ok, false, u);
  }
  assert.ok(v('http://localhost:5000/a.jpg', loc).ok);
  assert.ok(v('http://127.0.0.1:5000/a.jpg', loc).ok);
  assert.equal(v('http://127.0.0.1:8777/v1/health', loc).ok, false);
  assert.equal(v('http://localhost:8777/', loc).ok, false);
  for (const u of ['file:///c:/a.png', 'ftp://x.com/a', 'blob:https://x.com/1', 'data:image/png;base64,AA', 'https://u:p@x.com/a', 'not a url']) {
    assert.equal(v(u, loc).ok, false, u);
  }
});

test('private URL regex (used by the DNR block rule) matches private targets only', async () => {
  const { PRIVATE_URL_REGEXES } = await load('shared/hosts.js');
  const res = PRIVATE_URL_REGEXES.map((r) => new RegExp(r, 'i'));
  const re = { test: (u) => res.some((r) => r.test(u)) };
  assert.ok(PRIVATE_URL_REGEXES.every((r) => r.length < 200), 'small regexes: Chrome rejects rules over 2 KB compiled');
  for (const u of ['http://localhost/x', 'http://localhost:8080/x', 'https://127.0.0.1:1/', 'http://10.0.0.1/a?b', 'http://192.168.1.1', 'http://172.20.0.5/x',
    'http://169.254.169.254/latest', 'http://[::1]/x', 'http://printer.local/x', 'http://intranet/x', 'http://100.64.1.1/x', 'http://a.localhost:3000/x']) {
    assert.ok(re.test(u), u);
  }
  for (const u of ['https://example.com/a.jpg', 'http://8.8.8.8/x', 'https://cdn.site.co.jp/x', 'http://172.32.0.1/x', 'http://127.0.0.1.evil.com/x', 'https://localhost.evil.com/x', 'http://11.0.0.1/']) {
    assert.ok(!re.test(u), u);
  }
});

test('DNR rules: referer rule limited to the extension, block rule keeps the engine reachable', async () => {
  const { refererRule, privateBlockRules } = await load('background/dnr.js');
  const r = refererRule(3, 'img.cdn.com', 'https://reader.com/', 'abcdef');
  assert.deepEqual(r.condition.initiatorDomains, ['abcdef']);
  assert.deepEqual(r.condition.requestDomains, ['img.cdn.com']);
  assert.equal(r.action.requestHeaders[0].value, 'https://reader.com/');
  const rules = privateBlockRules(8777, 'abcdef');
  const allow = rules.at(-1), block = rules[0];
  assert.equal(new Set(rules.map((r) => r.id)).size, rules.length);
  assert.ok(rules.slice(0, -1).every((r) => r.action.type === 'block' && r.condition.regexFilter));
  assert.equal(block.action.type, 'block');
  assert.equal(allow.action.type, 'allow');
  assert.ok(allow.priority > block.priority);
  assert.equal(allow.condition.urlFilter, '|http://127.0.0.1:8777/');
  assert.deepEqual(block.condition.initiatorDomains, ['abcdef']);
});

test('host patterns', async () => {
  const p = await load('shared/patterns.js');
  assert.equal(p.registrableDomain('a1.cdn.com'), 'cdn.com');
  assert.equal(p.registrableDomain('img.foo.co.jp'), 'foo.co.jp');
  assert.equal(p.registrableDomain('x.site.com.br'), 'site.com.br');
  assert.equal(p.registrableDomain('127.0.0.1'), null);
  assert.equal(p.imagePattern('https://a1.cdn.com/x.jpg'), 'https://*.cdn.com/*');
  assert.equal(p.imagePattern('http://b2.cdn.co.jp/x.jpg'), 'http://*.cdn.co.jp/*');
  assert.equal(p.imagePattern('http://127.0.0.1:8080/x', { localPage: true }), 'http://127.0.0.1/*');
  assert.equal(p.imagePattern('http://reader.localhost:8080/x', { localPage: true }), 'http://reader.localhost/*');
  assert.equal(p.imagePattern('ftp://x.com/a'), null);
  assert.deepEqual(p.neededPatterns(['https://reader.site.com/c/1'], ['https://a.cdn.com/1.jpg', 'https://b.cdn.com/2.jpg']),
    ['https://reader.site.com/*', 'https://*.cdn.com/*']);
  assert.equal(p.patternLabel('https://*.cdn.com/*'), '*.cdn.com');
  assert.equal(p.classifyPage('chrome://extensions').ok, false);
  assert.equal(p.classifyPage('https://chromewebstore.google.com/detail/x').reason, 'webStore');
  assert.equal(p.classifyPage('https://x.com/doc.pdf').reason, 'pdf');
  assert.equal(p.classifyPage(undefined).reason, 'noAccess');
  assert.deepEqual(p.classifyPage('https://x.com/a?b#c'), { ok: true, origin: 'https://x.com' });
});

test('settings sanitising and per-site overrides', async () => {
  const s = await load('shared/settings.js');
  assert.deepEqual(s.sanitizeGlobal({ prefetch: 99, minSize: 5 }), { prefetch: 5, minSize: 150, target: 'es' });
  assert.deepEqual(s.sanitizeGlobal(null), { prefetch: 2, minSize: 300, target: 'es' });
  assert.equal(s.sanitizeGlobal({ target: 'de' }).target, 'de');
  for (const target of ['xx', '__proto__', 7, null]) assert.equal(s.sanitizeGlobal({ target }).target, 'es');
  assert.deepEqual(s.sanitizeGlobal({ prefetch: 'x' }), { prefetch: 2, minSize: 300, target: 'es' });
  assert.deepEqual(s.sanitizeSite({ auto: 1, prefetch: -3 }), { auto: true, prefetch: 0 });
  assert.deepEqual(s.sanitizeSite({}), { auto: false });
  assert.deepEqual(s.effective({ prefetch: 3, minSize: 300 }, { auto: true, minSize: 500 }), { prefetch: 3, minSize: 500, target: 'es' });
  assert.deepEqual(s.effective({ prefetch: 3, target: 'fr' }, undefined), { prefetch: 3, minSize: 300, target: 'fr' });
  assert.deepEqual(s.clampedFields({ prefetch: '9', minSize: '' }, s.sanitizeGlobal({ prefetch: '9' })), ['prefetch']);
  assert.deepEqual(s.clampedFields({ prefetch: '3', minSize: 300 }, { prefetch: 3, minSize: 300 }), []);
  assert.deepEqual(s.clampedFields({ minSize: 100 }, s.sanitizeGlobal({ minSize: 100 })), ['minSize']);
  assert.ok(s.isOrigin('https://a.com'));
  assert.ok(!s.isOrigin('https://a.com/x'));
  assert.ok(!s.isOrigin('javascript:alert(1)'));
});

test('glossary validation', async () => {
  const g = await load('shared/glossary.js');
  assert.deepEqual(g.validateRows([['a', 'b'], [' c ', ' d ']]), { ok: true, terms: { a: 'b', c: 'd' } });
  assert.deepEqual(g.validateRows([['a', '']]), { ok: false, row: 0, error: 'empty' });
  assert.deepEqual(g.validateRows([['a', 'b'], ['a', 'c']]), { ok: false, row: 1, error: 'duplicate' });
  assert.equal(g.validateRows([['x'.repeat(41), 'b']]).error, 'long');
  assert.equal(g.validateRows(Array.from({ length: 501 }, (_, i) => [`k${i}`, 'v'])).error, 'tooMany');
  assert.equal(g.validateRows([['__proto__', 'x']]).ok, true);
  assert.deepEqual(g.rowsFromResponse({ terms: { a: 'b', c: 3 } }), [['a', 'b']]);
  assert.deepEqual(g.rowsFromResponse(null), []);
});

test('Semaphore: limit, priority order, abort, double release', async () => {
  const { Semaphore } = await load('shared/semaphore.js');
  const s = new Semaphore(2);
  const l1 = await s.acquire(5), l2 = await s.acquire(5);
  const order = [];
  const far = s.acquire(100).then((l) => { order.push('far'); return l; });
  const near = s.acquire(1).then((l) => { order.push('near'); return l; });
  const ctrl = new AbortController();
  const aborted = s.acquire(0, ctrl.signal);
  ctrl.abort();
  await assert.rejects(aborted, { name: 'AbortError' });
  assert.equal(s.active, 2);
  assert.equal(s.waiting, 2);
  l1();
  const ln = await near;
  assert.deepEqual(order, ['near']);
  l2();
  const lf = await far;
  ln(); lf(); ln();
  assert.equal(s.active, 0);
});

test('RefererGate: same Referer shares the rule, a different one waits, rule removed at the end', async () => {
  const { RefererGate } = await load('shared/referer-gate.js');
  const log = [];
  const gate = new RefererGate(async (h, r) => { log.push(`set ${h} ${r}`); }, async (h) => { log.push(`del ${h}`); });
  const a1 = await gate.acquire('cdn.com', 'https://a/');
  const a2 = await gate.acquire('cdn.com', 'https://a/');
  let bGot = false;
  const bP = gate.acquire('cdn.com', 'https://b/').then((r) => { bGot = true; return r; });
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(bGot, false);
  await a1();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(bGot, false);
  await a2();
  const b = await bP;
  assert.equal(bGot, true);
  const other = await gate.acquire('other.com', 'https://c/');   // different host: independent
  await other();
  await b();
  assert.deepEqual(log, ['set cdn.com https://a/', 'set cdn.com https://b/', 'set other.com https://c/', 'del other.com', 'del cdn.com']);
});

test('RefererGate: a failed apply releases the slot', async () => {
  const { RefererGate } = await load('shared/referer-gate.js');
  let fail = true;
  const gate = new RefererGate(async () => { if (fail) throw new Error('x'); }, async () => {});
  await assert.rejects(gate.acquire('h', 'r'));
  fail = false;
  const rel = await gate.acquire('h', 'r2');
  await rel();
});

test('engine error classification', async () => {
  const { classify } = await load('background/engine.js');
  assert.equal(classify(401, null).code, 'token');
  assert.equal(classify(503, { error: 'loading' }).wait, true);
  assert.equal(classify(503, { error: 'busy' }).wait, true);
  assert.equal(classify(503, { error: 'engine_error', message: 'x' }).wait, false);
  assert.equal(classify(409, null).code, 'cancelled');
  assert.equal(classify(415, null).code, 'format');
  assert.equal(classify(500, null).code, 'engineFailed');
  assert.equal(classify(413, null).code, 'tooBig');
  assert.equal(classify(418, null).code, 'engine');
});

test('aggregate sums frame statuses', async () => {
  const { aggregate } = await load('shared/status.js');
  const r = aggregate([{ translated: 2, working: 1, missingHosts: ['https://*.a.com/*'] }, { translated: 3, errors: 1, tainted: true, missingHosts: ['https://*.a.com/*'] }]);
  assert.equal(r.translated, 5);
  assert.equal(r.errors, 1);
  assert.equal(r.tainted, true);
  assert.deepEqual(r.missingHosts, ['https://*.a.com/*']);
});

test('isPrivateHost: IPv6 embeddings, reserved ranges, trailing dots', async () => {
  const { isPrivateHost: p, isLoopbackHost: l } = await load('shared/hosts.js');
  for (const h of ['[::7f00:1]', '[64:ff9b::7f00:1]', '[2002:7f00:1::]', '[2002:c0a8:101::]', '[fec0::1]', '[ff02::1]', '[::ffff:a00:1]', '192.0.0.8', '198.18.0.1', '198.19.9.9',
    '224.0.0.1', '255.255.255.255', 'localhost.', 'localhost..', 'nas.home.arpa', 'x.local.', '[2001:0:1::1]', '[2001:db8::1]']) assert.ok(p(h), h);
  for (const h of ['[2606:4700::1111]', '[2002:808:808::]', '[64:ff9b::808:808]', '8.8.8.8', 'example.com.', '1.1.1.1']) assert.ok(!p(h), h);
  assert.ok(l('localhost') && l('a.localhost') && l('127.1.2.3') && l('[::1]'));
  assert.ok(!l('192.168.1.1') && !l('printer.local') && !l('10.0.0.1'));
});

test('public pages: only default ports, no http images on https pages, final URL included', async () => {
  const { checkImageUrl: v } = await load('shared/hosts.js');
  const o = { localPage: false, enginePort: 8777, pageUrl: 'https://reader.com/c/1' };
  assert.ok(v('https://cdn.com/a.jpg', o).ok);
  assert.ok(v('https://cdn.com:443/a.jpg', o).ok);
  assert.equal(v('https://cdn.com:8080/a.jpg', o).ok, false);
  assert.equal(v('http://cdn.com/a.jpg', o).ok, false);
  assert.ok(v('http://cdn.com/a.jpg', { ...o, pageUrl: 'http://reader.com/' }).ok);
  assert.equal(v('http://cdn.com:3000/a.jpg', { ...o, pageUrl: 'http://reader.com/' }).ok, false);
  assert.ok(v('http://reader.com:3000/a.jpg', { ...o, pageUrl: 'http://reader.com:3000/' }).ok);       // the page's own origin
  assert.equal(v('http://cdn.com:3000/a.jpg', { ...o, pageUrl: 'http://reader.com:3000/' }).ok, false, 'another host on that port');
  assert.equal(v('http://lh.reader.com:3000/a.jpg', { ...o, pageUrl: 'http://reader.com:3000/' }).ok, false, 'not even a sub-domain');
  const loc = { localPage: true, enginePort: 8777, pageUrl: 'http://reader.localhost:5000/' };
  assert.ok(v('http://127.0.0.1:5000/a.png', loc).ok);
  assert.equal(v('http://192.168.1.2/a.png', loc).ok, false);       // a loopback page does not unlock the LAN
  assert.equal(v('http://127.0.0.1:8777/v1/health', loc).ok, false);
});

test('download: stall and total timeouts, cancellation, redirect re-validation', async () => {
  const { download } = await load('shared/hosts.js');
  const realFetch = globalThis.fetch;
  const tm = (k) => k;
  try {
    globalThis.fetch = (_u, { signal }) => new Promise((_, rej) => signal.addEventListener('abort', () => rej(new DOMException('a', 'AbortError'))));
    await assert.rejects(download('http://x/a', { validate: () => ({ ok: true }), tm, stallMs: 30, totalMs: 1000 }), { code: 'download', message: 'errTimeout' });
    const slow = new ReadableStream({ start(c) { c.enqueue(new Uint8Array(4)); } });          // one chunk, then silence
    globalThis.fetch = async () => ({ ok: true, url: 'http://x/a', headers: new Headers({ 'content-type': 'image/png' }), body: slow });
    await assert.rejects(download('http://x/a', { validate: () => ({ ok: true }), tm, stallMs: 30, totalMs: 1000 }), { message: 'errTimeout' });
    globalThis.fetch = async () => ({ ok: true, url: 'http://127.0.0.1/s', headers: new Headers(), body: null });
    await assert.rejects(download('http://x/a', { validate: () => ({ ok: false, code: 'privateUrl' }), tm }), { code: 'privateUrl' });
    const ctl = new AbortController();
    globalThis.fetch = (_u, { signal }) => new Promise((_, rej) => signal.addEventListener('abort', () => rej(new DOMException('a', 'AbortError'))));
    const p = download('http://x/a', { signal: ctl.signal, validate: () => ({ ok: true }), tm });
    ctl.abort();
    await assert.rejects(p, { name: 'AbortError' });
  } finally { globalThis.fetch = realFetch; }
});

test('permission patterns: shared hosting stays exact, ccSLD heuristic, max 6, no private hosts on public pages, no bare wildcards', async () => {
  const p = await load('shared/patterns.js');
  assert.equal(p.imagePattern('https://someone.github.io/a.jpg'), 'https://someone.github.io/*');
  assert.equal(p.imagePattern('https://d1.cloudfront.net/a.jpg'), 'https://d1.cloudfront.net/*');
  assert.equal(p.imagePattern('https://x.blob.core.windows.net/a'), 'https://x.blob.core.windows.net/*');
  assert.equal(p.imagePattern('https://i3.cdn.example.co.uk/a'), 'https://*.example.co.uk/*');
  assert.equal(p.imagePattern('http://192.168.1.4/a'), null);
  assert.equal(p.imagePattern('http://192.168.1.4/a', { localPage: true }), 'http://192.168.1.4/*');
  const imgs = [...Array(10).keys()].flatMap((i) => Array(10 - i).fill(`https://h${i}.site${i}.com/x.jpg`));
  const list = p.neededPatterns(['https://reader.com/c'], imgs);
  assert.equal(list.length, 6);
  assert.equal(list[0], 'https://reader.com/*');
  assert.equal(list[1], 'https://*.site0.com/*');                 // most used first
  for (const bad of ['https://*/*', 'https://*.com/*', 'http://*/*', 'https://*.github.io/*', '<all_urls>', 'https://*.co.uk/*']) assert.equal(p.isSafePattern(bad), false, bad);
  for (const ok of ['https://*.cdn.com/*', 'https://reader.site.com/*', 'http://127.0.0.1/*']) assert.ok(p.isSafePattern(ok), ok);
});

test('private block rules: loopback allowance is separate, other ranges stay blocked', async () => {
  const { privateBlockRules } = await load('background/dnr.js').catch(() => ({}));
  if (!privateBlockRules) return;
  const a = privateBlockRules(8777, 'ext', false), b = privateBlockRules(8777, 'ext', true);
  assert.equal(b.length, a.length + 1);
  assert.ok(b.at(-1).condition.regexFilter.includes('localhost'));
});

test('cookies go only to the page\'s own site, unless the user allowed it for that site', async () => {
  const { sendsCookies } = await load('shared/hosts.js');
  assert.equal(sendsCookies('https://img.reader.com/1.jpg', 'https://reader.com/c/1'), true);
  assert.equal(sendsCookies('https://reader.com/1.jpg', 'https://www.reader.com/'), true);
  assert.equal(sendsCookies('https://cdn.other.net/1.jpg', 'https://reader.com/'), false);
  assert.equal(sendsCookies('https://mail.google.com/x.png', 'https://evil.example/'), false);
  assert.equal(sendsCookies('https://a.github.io/1.jpg', 'https://b.github.io/'), false, 'shared hosting suffixes are not one site');
  assert.equal(sendsCookies('http://127.0.0.1:8099/1.png', 'http://127.0.0.1:8099/r'), true);
  assert.equal(sendsCookies('https://cdn.other.net/1.jpg', 'https://reader.com/', { allowed: true }), true);
  assert.equal(sendsCookies('nonsense', 'https://reader.com/'), false);
});

test('download: cookies only on a request that is not redirected; a redirect is followed without them', async () => {
  const { download } = await load('shared/hosts.js');
  const calls = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    calls.push([init.credentials, init.redirect]);
    if (init.redirect === 'error') throw new TypeError('Failed to fetch');           // the server answered with a redirect
    return new Response(new Uint8Array([1, 2, 3]), { status: 200, headers: { 'Content-Type': 'image/png' } });
  };
  try {
    const ok = () => ({ ok: true });
    await download('https://img.reader.com/1.png', { validate: ok, tm: (k) => k, cookies: true });
    assert.deepEqual(calls, [['include', 'error'], ['omit', 'follow']]);
    calls.length = 0;
    await download('https://cdn.other.net/1.png', { validate: ok, tm: (k) => k });
    assert.deepEqual(calls, [['omit', 'follow']]);
  } finally { globalThis.fetch = realFetch; }
});
