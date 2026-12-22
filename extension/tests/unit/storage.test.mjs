// The thin layers over chrome.storage and chrome.declarativeNetRequest: state.js, the storage half of settings.js and
// the rule bookkeeping of dnr.js. A fake chrome keeps everything in memory.
import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { SRC } from './helpers.mjs';

function area() {
  const data = {};
  return {
    data,
    get: async (k) => {
      if (k === null) return { ...data };
      const keys = Array.isArray(k) ? k : [k];
      return Object.fromEntries(keys.filter((x) => x in data).map((x) => [x, structuredClone(data[x])]));
    },
    set: async (o) => { for (const [k, v] of Object.entries(o)) data[k] = structuredClone(v); },
    remove: async (k) => { for (const x of [].concat(k)) delete data[x]; },
  };
}
function fakeChrome({ rules = [] } = {}) {
  const c = {
    session: area(), local: area(), rules: [...rules], updates: [],
  };
  globalThis.chrome = {
    runtime: { id: 'abcdefghijklmnopabcdefghijklmnop', getURL: (p) => `chrome-extension://x/${p}` },
    i18n: { getMessage: (k) => k },
    storage: { session: c.session, local: c.local },
    declarativeNetRequest: {
      getSessionRules: async () => c.rules.map((r) => ({ ...r })),
      updateSessionRules: async ({ removeRuleIds = [], addRules = [] }) => {
        c.updates.push({ removeRuleIds, addRules });
        c.rules = c.rules.filter((r) => !removeRuleIds.includes(r.id)).concat(addRules);
      },
    },
  };
  globalThis.fetch = async () => new Response('', { status: 404 });     // no local.json
  return c;
}
let copies = 0;
const fresh = (rel) => import(`${pathToFileURL(path.join(SRC, rel)).href}?copy=${++copies}`);

test('state: activations and frame statuses are kept per tab and removed together', async () => {
  fakeChrome();
  const s = await fresh('background/state.js');
  await s.setActivation(5, { origin: 'https://a.example', original: false });
  await s.setActivation(6, { origin: 'https://b.example', original: true });
  await s.setFrameStatus(5, 0, { done: 1 });
  await s.setFrameStatus(5, 3, { done: 2 });
  await s.setFrameStatus(6, 0, { done: 9 });
  assert.deepEqual(await s.getActivation(5), { origin: 'https://a.example', original: false });
  assert.equal(await s.getActivation(7), undefined);
  assert.deepEqual((await s.listActivations()).map((a) => a.tabId).sort(), [5, 6]);
  assert.deepEqual((await s.getFrameStatuses(5)).map((f) => f.done).sort(), [1, 2]);
  await s.removeActivation(5);
  assert.equal(await s.getActivation(5), undefined);
  assert.deepEqual(await s.getFrameStatuses(5), []);
  assert.deepEqual((await s.getFrameStatuses(6)).map((f) => f.done), [9], 'tab 6 is untouched');
  await s.clearFrameStatuses(42);                                       // nothing to clear: no error
});

test('settings storage: values are cleaned on the way in and out; sites must be origins', async () => {
  const c = fakeChrome();
  const st = await fresh('shared/settings.js');
  const saved = await st.saveGlobal({ prefetch: 999, nonsense: true });
  assert.equal(saved.nonsense, undefined);
  assert.equal(saved.prefetch, 5, 'prefetch is clamped');
  assert.equal(await st.saveSite('https://a.example/path', { auto: true }), null, 'not an origin');
  assert.equal(await st.saveSite('file:///c:/x', { auto: true }), null);
  await st.saveSite('https://a.example', { auto: true });
  c.local.data.sites['javascript:alert(1)'] = { auto: true };       // something odd written by an old version
  const all = await st.loadAll();
  assert.deepEqual(Object.keys(all.sites), ['https://a.example']);
  assert.equal(all.sites['https://a.example'].auto, true);
  await st.removeSite('https://a.example');
  await st.removeSite('https://never.example');
  assert.deepEqual((await st.loadAll()).sites, {});
});

test('dnr: rules left by an earlier worker are removed and the private-address block is put back', async () => {
  const c = fakeChrome({ rules: [{ id: 999, priority: 1, action: { type: 'block' }, condition: {} }] });
  const d = await fresh('background/dnr.js');
  await d.ready;
  assert.ok(!c.rules.some((r) => r.id === 999), 'stale rule removed');
  assert.ok(c.rules.some((r) => r.action.type === 'block'), 'block installed');
  const allowEngine = c.rules.find((r) => r.action.type === 'allow' && r.condition.urlFilter);
  assert.equal(allowEngine.condition.urlFilter, '|http://127.0.0.1:8777/');
  assert.ok(!c.rules.some((r) => r.condition.regexFilter && r.action.type === 'allow'), 'no loopback allowance without a local site');
});

test('dnr: a loopback site being active lets loopback through, and only while it is active', async () => {
  const c = fakeChrome();
  const s = await fresh('background/state.js');
  const d = await fresh('background/dnr.js');
  await d.ready;
  await s.setActivation(1, { origin: 'http://127.0.0.1:8099' });
  await d.reconcilePrivateBlock();
  assert.ok(c.rules.some((r) => r.action.type === 'allow' && r.condition.regexFilter), 'loopback allowed');
  await s.removeActivation(1);
  await d.reconcilePrivateBlock();
  assert.ok(!c.rules.some((r) => r.action.type === 'allow' && r.condition.regexFilter), 'loopback blocked again');
});

test('dnr: one Referer rule per image host, ids reused after the host is released', async () => {
  const c = fakeChrome();
  const d = await fresh('background/dnr.js');
  await d.ready;
  const before = c.rules.length;
  const rule = (host) => c.rules.find((r) => r.action.type === 'modifyHeaders' && r.condition.requestDomains?.includes(host));
  const a = await d.refererGate.acquire('img.a.example', 'https://reader.example/');
  assert.equal(rule('img.a.example').action.requestHeaders[0].value, 'https://reader.example/');
  const firstId = rule('img.a.example').id;
  await a();
  assert.equal(c.rules.length, before, 'rule removed');
  const b = await d.refererGate.acquire('img.b.example', 'https://reader.example/');
  assert.equal(rule('img.b.example').id, firstId, 'the free id is reused');
  await b();
});
