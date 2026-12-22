import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';

const TOKEN = 'abcdefghijklmnopqrstuvwxyz0123456789_-ABCD';
const reply = (over = {}) => ({
  ok: true, running: true, status: 'ready', port: 8777, profile: 'quality', token: TOKEN, version: '0.1.0',
  profiles: [{ name: 'fast', model: 'index-translate-2b', installed: true }, { name: 'quality', model: 'gemma-4-e4b', installed: false }],
  ...over,
});

test('parseStatus keeps known fields with valid values only', async () => {
  const { parseStatus } = await load('background/native.js');
  const s = parseStatus(reply({ extra: 'x', profiles: [...reply().profiles, { name: 'evil', installed: true }, null] }));
  assert.deepEqual(s, {
    running: true, status: 'ready', port: 8777, token: TOKEN, profile: 'quality', owner: null, message: null,
    profiles: [{ name: 'fast', installed: true }, { name: 'quality', installed: false }],
  });
  assert.equal(parseStatus(reply({ status: 'weird' })).status, 'off');
  assert.equal(parseStatus(reply({ profile: '../x' })).profile, null);
  assert.equal(parseStatus(reply({ running: 'yes' })).running, false);
  assert.equal(parseStatus(reply({ profiles: 'nope' })).profiles.length, 0);
  assert.equal(parseStatus(reply({ owner: 'host' })).owner, 'host');
  assert.equal(parseStatus(reply({ owner: 'root' })).owner, null);
  assert.equal(parseStatus(reply({ status: 'error', message: 'x'.repeat(900) })).message.length, 300);
  assert.equal(parseStatus(reply({ message: { html: '<b>' } })).message, null);
});

test('parseStatus refuses replies without a usable port or token', async () => {
  const { parseStatus } = await load('background/native.js');
  for (const bad of [null, 'x', { ok: false }, reply({ ok: 'true' }), reply({ port: 0 }), reply({ port: 70000 }), reply({ port: '8777' }),
    reply({ token: 'short' }), reply({ token: 'has spaces in it ok' }), reply({ token: 'x'.repeat(201) }), reply({ token: 5 })]) {
    assert.equal(parseStatus(bad), null, JSON.stringify(bad));
  }
});

test('host errors become stable codes', async () => {
  const { hostError } = await load('background/native.js');
  assert.equal(hostError(new Error('Specified native messaging host not found.')).code, 'noHost');
  assert.equal(hostError(new Error('Access to the specified native messaging host is forbidden.')).code, 'noHost');
  assert.equal(hostError(new Error('Native host has exited.')).code, 'host');
  for (const code of ['missingModel', 'foreign', 'startFailed', 'notOurs', 'badProfile']) {
    assert.equal(hostError({ ok: false, error: code, message: 'm' }).code, code);
  }
  assert.ok(hostError({ ok: false, error: 'internal', message: 'x'.repeat(500) }).message.length < 300);
});

test('hostCall sends to the manga-lens host and parses the reply', async () => {
  const { hostCall, HOST } = await load('background/native.js');
  const sent = [];
  const s = await hostCall({ cmd: 'start', profile: 'fast' }, { send: async (h, m) => { sent.push([h, m]); return reply({ profile: 'fast' }); } });
  assert.deepEqual(sent, [[HOST, { cmd: 'start', profile: 'fast' }]]);
  assert.equal(HOST, 'com.manga_lens.engine');
  assert.equal(s.profile, 'fast');
});

test('hostCall failures: missing host, error reply, bad reply, timeout', async () => {
  const { hostCall } = await load('background/native.js');
  await assert.rejects(hostCall({ cmd: 'status' }, { send: async () => { throw new Error('Specified native messaging host not found.'); } }),
    (e) => e.code === 'noHost');
  await assert.rejects(hostCall({ cmd: 'start', profile: 'quality' }, { send: async () => ({ ok: false, error: 'missingModel', message: 'm' }) }),
    (e) => e.code === 'missingModel');
  await assert.rejects(hostCall({ cmd: 'status' }, { send: async () => reply({ token: '' }) }), (e) => e.code === 'host');
  await assert.rejects(hostCall({ cmd: 'status' }, { send: () => new Promise(() => {}), timeoutMs: 20 }), (e) => e.code === 'host');
});

test('publicState drops the token', async () => {
  const { publicState, parseStatus } = await load('background/native.js');
  const p = publicState(parseStatus(reply()));
  assert.equal(p.token, undefined);
  assert.equal(p.port, 8777);
});

test('engine buttons: start, restart with another translator, stop', async () => {
  const { engineButtons } = await load('shared/engine-ui.js');
  assert.deepEqual(engineButtons(null, 'fast'), { controls: false });
  assert.deepEqual(engineButtons({ running: false, status: 'off', profile: null }, 'fast'), { controls: true, start: 'btnEngineStart', stop: false });
  assert.deepEqual(engineButtons({ running: true, status: 'ready', profile: 'fast' }, 'fast'), { controls: true, start: null, stop: true });
  assert.deepEqual(engineButtons({ running: true, status: 'loading', profile: 'fast' }, 'quality'), { controls: true, start: 'btnEngineRestart', stop: true });
  assert.deepEqual(engineButtons({ running: false, status: 'starting', profile: 'quality' }, 'quality'), { controls: true, start: null, stop: true });
});

test('preferred translator: running, last chosen, better, fast; only if downloaded', async () => {
  const { preferredProfile } = await load('shared/engine-ui.js');
  const both = [{ name: 'fast', installed: true }, { name: 'quality', installed: true }];
  assert.equal(preferredProfile({ running: true, profile: 'fast', chosen: 'quality', profiles: both }), 'fast');
  assert.equal(preferredProfile({ running: false, profile: 'fast', chosen: 'fast', profiles: both }), 'fast');
  assert.equal(preferredProfile({ running: false, profile: null, chosen: null, profiles: both }), 'quality');
  assert.equal(preferredProfile({ running: false, chosen: 'quality', profiles: [{ name: 'fast', installed: true }, { name: 'quality', installed: false }] }), 'fast');
  assert.equal(preferredProfile({ running: false, chosen: null, profiles: [] }), null);
});

test('engine commands: start needs a known translator, waits long enough, remembers the choice; stop needs none', async () => {
  const session = {}, local = {}, sent = [];
  globalThis.chrome = {
    i18n: { getMessage: (k) => k },
    runtime: { sendNativeMessage: async (h, m) => { sent.push(m); return reply({ profile: m.profile ?? 'quality' }); } },
    storage: { session: { get: async (k) => ({ [k]: session[k] }), set: async (o) => Object.assign(session, o) },
      local: { get: async (k) => ({ [k]: local[k] }), set: async (o) => Object.assign(local, o) } },
  };
  const { engineCommand, engineState } = await load('background/engine-control.js');
  await assert.rejects(engineCommand('start', 'turbo'));
  await assert.rejects(engineCommand('format-disk'));
  let ran = 0;
  const r = await engineCommand('start', 'fast', { onRunning: async () => { ran++; } });
  assert.equal(r.ok, true);
  assert.equal(r.token, undefined, 'the popup never sees the token');
  assert.equal(local.engineProfile, 'fast');
  assert.equal(ran, 1, 'waiting pages are told to retry');
  assert.equal(session.engineCfg.token, TOKEN);
  await engineCommand('stop');
  assert.deepEqual(sent, [{ cmd: 'start', profile: 'fast' }, { cmd: 'stop' }]);
  const st = await engineState();
  assert.equal(st.chosen, 'fast');
  chrome.runtime.sendNativeMessage = async () => { throw new Error('Specified native messaging host not found.'); };
  assert.deepEqual(await engineState(), { ok: false, host: false, error: 'hostMissing' });
});

test('sound: plays are serialised and the offscreen document is created once', async () => {
  let exists = false, created = 0;
  const played = [];
  const listeners = [];
  globalThis.chrome = {
    runtime: {
      id: 'me',
      onMessage: { addListener: (f) => listeners.push(f), removeListener: (f) => listeners.splice(listeners.indexOf(f), 1) },
      sendMessage: async (m) => { played.push(m.type); },
    },
    offscreen: {
      hasDocument: async () => exists,
      createDocument: async () => {
        if (exists) throw new Error('Only a single offscreen document may be created.');
        created++; exists = true;
        setTimeout(() => listeners.forEach((f) => f({ type: 'offscreen:ready' }, { id: 'me' })), 5);
      },
    },
  };
  const { playDone } = await load('background/sound.js');
  await Promise.all([playDone(), playDone()]);
  assert.equal(created, 1);
  assert.deepEqual(played, ['offscreen:play', 'offscreen:play']);
});
