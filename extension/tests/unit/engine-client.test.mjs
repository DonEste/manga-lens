// background/engine.js: where the engine is (local.json, else the native host), health, the token retry and the requests.
// Each test imports a fresh copy of the module (its cache lives in module variables) with a fake chrome and fetch.
import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { createHmac } from 'node:crypto';
import { SRC } from './helpers.mjs';

let copies = 0;
const fresh = () => import(`${pathToFileURL(path.join(SRC, 'background/engine.js')).href}?copy=${++copies}`);
const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const TOKEN = 'tok-0123456789';

/**
 * A fake browser: `local` is what local.json holds (null = absent), `host` answers the native host (a function of the
 * message, or null when the host is not installed), `engine` answers requests to 127.0.0.1.
 */
function browser({ local = null, host = null, engine = () => json(200, { status: 'ready', version: '1' }) } = {}) {
  const b = { session: {}, hostCalls: 0, requests: [] };
  globalThis.chrome = {
    i18n: { getMessage: (k) => k },
    runtime: {
      getURL: (p) => `chrome-extension://id/${p}`,
      sendNativeMessage: async (name, msg) => {
        b.hostCalls++;
        if (!host) throw new Error('Specified native messaging host not found.');
        return host(msg);
      },
    },
    storage: { session: { get: async (k) => ({ [k]: b.session[k] }), set: async (o) => Object.assign(b.session, o) } },
  };
  globalThis.fetch = async (url, init = {}) => {
    url = String(url);
    if (url.endsWith('/local.json')) return local ? json(200, local) : new Response('', { status: 404 });
    const proving = /\/v1\/health\?nonce=([0-9a-f]+)$/.exec(url);
    if (proving) {                                     // the real engine proves it knows the token (b.key)
      b.proofs = (b.proofs ?? 0) + 1;
      const port = new URL(url).port;
      return json(200, { status: 'ready', proof: createHmac('sha256', b.key ?? TOKEN).update(`manga-lens-proof:${proving[1]}:${port}`).digest('hex') });
    }
    b.requests.push({ url, auth: init.headers?.Authorization ?? null, method: init.method ?? 'GET' });
    return engine(url, init);
  };
  return b;
}
const hostReply = (over = {}) => () => ({ ok: true, running: true, status: 'ready', port: 8790, profile: 'fast', token: TOKEN, profiles: [], ...over });

test('readConfig: local.json wins, with the default port when it has none or a bad one', async () => {
  browser({ local: { token: TOKEN } });
  const e = await fresh();
  assert.deepEqual(await e.readConfig(), { port: 8777, token: TOKEN });
  browser({ local: { token: TOKEN, port: 70000 } });
  assert.deepEqual(await (await fresh()).readConfig(), { port: 8777, token: TOKEN });
  browser({ local: { token: TOKEN, port: 9001 } });
  assert.deepEqual(await (await fresh()).readConfig(), { port: 9001, token: TOKEN });
});

test('readConfig: without local.json the native host is asked once and its answer kept in session storage', async () => {
  const b = browser({ local: { token: 'short' }, host: hostReply() });     // a short token in local.json is ignored
  const e = await fresh();
  assert.deepEqual(await e.readConfig(), { port: 8790, token: TOKEN });
  assert.deepEqual(b.session.engineCfg, { port: 8790, token: TOKEN });
  await e.readConfig();
  assert.equal(b.hostCalls, 1, 'the second call uses the cache');
  const again = await fresh();                                               // a restarted worker reads session storage
  assert.deepEqual(await again.readConfig(), { port: 8790, token: TOKEN });
  assert.equal(b.hostCalls, 1);
});

test('readConfig: no local.json and no host means "engine off", and the host is not asked again for 30 s', async () => {
  const b = browser();
  const e = await fresh();
  await assert.rejects(e.readConfig(), (err) => err.code === 'noConfig' && err.wait === true);
  await assert.rejects(e.readConfig(true));
  assert.equal(b.hostCalls, 1, 'a missing host is not asked on every request');
  assert.equal(await e.enginePort(), 8777, 'the default port while nothing is known');
});

test('rememberHostState: a reply from Start engine is used at once and clears the 30 s back-off', async () => {
  const b = browser();
  const e = await fresh();
  await assert.rejects(e.readConfig());
  await e.rememberHostState({ port: 8791, token: TOKEN });
  assert.deepEqual(await e.readConfig(), { port: 8791, token: TOKEN });
  assert.deepEqual(b.session.engineCfg, { port: 8791, token: TOKEN });
});

test('health: ready, loading, failed to load, unreachable, no configuration', async () => {
  let reply = () => json(200, { status: 'ready', version: '1.0.0', profile: 'quality' });
  browser({ local: { token: TOKEN }, engine: (...a) => reply(...a) });
  const e = await fresh();
  assert.deepEqual(await e.health(), { status: 'ready', version: '1.0.0', port: 8777, profile: 'quality' });
  reply = () => json(200, { status: 'loading', version: '1.0.0' });
  assert.equal((await e.health()).status, 'loading');
  reply = () => json(200, { status: 'error', message: 'x'.repeat(500) });
  const failed = await e.health();
  assert.equal(failed.status, 'error');
  assert.equal(failed.message.length, 200, 'long messages are cut');
  reply = () => { throw new TypeError('Failed to fetch'); };
  assert.equal((await e.health()).status, 'off');
  browser();
  assert.deepEqual(await (await fresh()).health(), { status: 'off', message: 'engineOff', noConfig: true });
});

test('requests carry the token; a 401 re-reads the configuration once, then reports a token error', async () => {
  let token = TOKEN;
  const b = browser({ host: () => hostReply({ token })(), engine: (url, init) => (init.headers.Authorization === `Bearer ${token}` ? json(200, { terms: { a: 'b' } }) : json(401, { error: 'unauthorized' })) });
  const e = await fresh();
  assert.deepEqual(await e.getGlossary(), { terms: { a: 'b' } });
  token = 'tok-rotated-987654';                                             // the engine was restarted with a new token
  b.key = token;
  assert.deepEqual(await e.getGlossary(), { terms: { a: 'b' } });
  assert.equal(b.requests.at(-1).auth, `Bearer ${token}`);
  const stuck = browser({ local: { token: TOKEN }, engine: () => json(401, { error: 'unauthorized' }) });
  await assert.rejects((await fresh()).getGlossary(), (err) => err.code === 'token');
  assert.equal(stuck.requests.length, 2, 'asked once more, not in a loop');
});

test('translate: query string, content type, errors and aborts', async () => {
  let reply = () => new Response(new Blob(['webp']), { status: 200 });
  const b = browser({ local: { token: TOKEN }, engine: (...a) => reply(...a) });
  const e = await fresh();
  const out = await e.translate(new Blob(['png'], { type: 'image/png' }), { session: 's1', page: 3, priority: 1, id: 'job-1' });
  assert.equal(await out.text(), 'webp');
  const u = new URL(b.requests[0].url);
  assert.equal(u.pathname, '/v1/translate');
  assert.deepEqual(Object.fromEntries(u.searchParams), { priority: '1', id: 'job-1', session: 's1', page: '3' });
  await e.translate(new Blob(['x']), { page: -1, id: 'j2' });
  assert.equal(new URL(b.requests[1].url).searchParams.has('page'), false, 'no negative page numbers');
  reply = () => json(503, { error: 'busy' });
  await assert.rejects(e.translate(new Blob(['x']), { id: 'j3' }), (err) => err.code === 'busy' && err.wait);
  reply = () => { throw new TypeError('Failed to fetch'); };
  await assert.rejects(e.translate(new Blob(['x']), { id: 'j4' }), (err) => err.code === 'off');
  reply = () => { throw new DOMException('aborted', 'AbortError'); };
  await assert.rejects(e.translate(new Blob(['x']), { id: 'j5' }), (err) => err.name === 'AbortError');
});

test('cancel never throws; putGlossary sends JSON', async () => {
  const b = browser({ local: { token: TOKEN }, engine: (url) => (url.includes('cancel') ? json(500, {}) : json(200, { ok: true })) });
  const e = await fresh();
  await e.cancel('a b');
  assert.ok(b.requests[0].url.endsWith('/v1/cancel?id=a%20b'));
  await e.putGlossary({ x: 'y' });
  assert.equal(b.requests[1].method, 'PUT');
});

test('toPng: every image becomes a PNG drawn by the browser; undecodable or huge ones are refused', async () => {
  globalThis.chrome = { i18n: { getMessage: (k) => k } };
  const { toPng, MAX_PIXELS } = await import(`${pathToFileURL(path.join(SRC, 'background/reencode.js')).href}`);
  const drawn = [];
  let closed = 0;
  const canvas = (w, h) => ({ getContext: () => ({ drawImage: (b) => drawn.push([b.tag, w, h]) }), convertToBlob: async (o) => new Blob(['png'], { type: o.type }) });
  const bitmap = (w, h) => ({ tag: 'bmp', width: w, height: h, close: () => { closed++; } });
  const out = await toPng(new Blob(['jpeg']), { decode: async () => bitmap(600, 840), canvas });
  assert.equal(out.type, 'image/png');
  assert.deepEqual(drawn, [['bmp', 600, 840]]);
  await assert.rejects(toPng(new Blob(['x']), { decode: async () => { throw new DOMException('bad', 'InvalidStateError'); }, canvas }), (e) => e.code === 'format');
  await assert.rejects(toPng(new Blob(['x']), { decode: async () => bitmap(10_000, MAX_PIXELS / 10_000 + 1), canvas }), (e) => e.code === 'tooBig');
  await assert.rejects(toPng(new Blob(['x']), { decode: async () => bitmap(0, 0), canvas }), (e) => e.code === 'format');
  assert.equal(closed, 3, 'every decoded bitmap is released');
});

test('the engine must prove it knows the token before the token or an image is sent to it', async () => {
  const b = browser({ local: { token: TOKEN }, engine: () => json(200, { terms: {} }) });
  b.key = 'a-different-token-0000';                                         // a program that took the port
  const e = await fresh();
  await assert.rejects(e.getGlossary(), (err) => err.code === 'impostor');
  assert.equal(b.requests.filter((r) => r.auth).length, 0, 'the token was never sent');
  b.key = TOKEN;                                                            // the real engine is back
  await e.getGlossary();
  await e.getGlossary();
  assert.equal(b.requests.filter((r) => r.auth).length, 2);
  const proofs = b.proofs;
  await e.verifyEngine({ port: 8777, token: TOKEN });
  assert.equal(b.proofs, proofs, 'checked once per engine, not on every request');
});
