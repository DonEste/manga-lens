// Output language (settings, menu, request to the engine) and messages of an extension whose files were just updated.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { SRC } from './helpers.mjs';

let copies = 0;
const fresh = (rel) => import(`${pathToFileURL(path.join(SRC, rel)).href}?language=${++copies}`);
const read = async (rel) => JSON.parse(fs.readFileSync(path.join(SRC, rel), 'utf8'));

function fakeChrome({ ui = 'es-419', known = () => '', version = '0.0.1' } = {}) {
  globalThis.chrome = { i18n: { getUILanguage: () => ui, getMessage: known }, runtime: { getManifest: () => ({ version }), getURL: (p) => p } };
}

test('messages: a key that Chrome does not know yet is read from the files, never shown raw', async () => {
  fakeChrome();
  const { loadMessages, msg } = await fresh('shared/i18n-dom.js');
  assert.equal(await loadMessages(read), true, 'the files are newer than the loaded extension');
  assert.equal(msg('btnEngineRestart'), 'Reiniciar con este traductor');
  assert.match(msg('profileMissing', 'Rápido'), /Rápido/);
  assert.doesNotMatch(msg('counterErrors', 3), /\$/);
});

test('messages: nothing to reload when Chrome has every message and the same version', async () => {
  const en = await read('_locales/en/messages.json');
  const { version } = await read('manifest.json');
  fakeChrome({ ui: 'de', version, known: (k) => en[k]?.message ?? '' });
  const { loadMessages, msg } = await fresh('shared/i18n-dom.js');
  assert.equal(await loadMessages(read), false);
  assert.equal(msg('btnEngineRestart'), 'Restart with this translator');
  assert.equal(await loadMessages(async () => { throw new Error('unreadable'); }), false, 'an unreadable file is not an update');
});

test('messages: the locale folder follows the browser language, English otherwise', async () => {
  fakeChrome();
  const { localeOf } = await fresh('shared/i18n-dom.js');
  assert.deepEqual(['es', 'es-419', 'es_MX', 'en-US', 'pt-BR', undefined].map((l) => localeOf(l)), ['es', 'es', 'es', 'en', 'en', 'en']);
});

test('messages: every key used by the code and the pages exists in both locales', async () => {
  const en = await read('_locales/en/messages.json'), es = await read('_locales/es/messages.json');
  assert.deepEqual(Object.keys(en).sort(), Object.keys(es).sort());
  const used = new Set();
  for (const file of fs.readdirSync(SRC, { recursive: true }).map(String).filter((f) => /\.(js|html)$/.test(f))) {
    const text = fs.readFileSync(path.join(SRC, file), 'utf8');
    for (const m of text.matchAll(/(?:\bmsg|\bt)\('([a-zA-Z]+)'/g)) used.add(m[1]);
    for (const m of text.matchAll(/data-i18n="([a-zA-Z]+)"/g)) used.add(m[1]);
    for (const m of text.matchAll(/'(btn[A-Z][a-zA-Z]+)'/g)) used.add(m[1]);         // names returned by engine-ui.js
  }
  assert.ok(used.has('btnEngineRestart') && used.size > 60, `${used.size} keys found`);
  assert.deepEqual([...used].filter((k) => !en[k]), []);
});

test('output languages: the extension offers exactly those the engine has, named in the browser language', async () => {
  const { TARGETS } = await fresh('shared/settings.js');
  const { targetNames } = await fresh('shared/language-select.js');
  const engine = fs.readFileSync(path.join(SRC, '../../engine/src/manga_lens/languages/__init__.py'), 'utf8');
  const builtin = [...engine.slice(engine.indexOf('BUILTIN:')).matchAll(/^ {4}"([a-z]{2})": "/gm)].map((m) => m[1]);
  assert.deepEqual([...TARGETS].sort(), builtin.sort());
  assert.deepEqual(targetNames('es').map((x) => x[1]), ['Alemán', 'Español', 'Francés', 'Inglés', 'Italiano', 'Portugués']);
  assert.deepEqual(targetNames('en')[0], ['en', 'English']);
});

test('saving one setting keeps the others', async () => {
  const data = { settings: { prefetch: 4, minSize: 500, target: 'de' } };
  globalThis.chrome = { storage: { local: { get: async () => structuredClone(data), set: async (o) => Object.assign(data, o) } } };
  const s = await fresh('shared/settings.js');
  await s.saveGlobal({ target: 'en' });
  assert.deepEqual(data.settings, { prefetch: 4, minSize: 500, target: 'en' });
  await s.saveGlobal({ prefetch: 1 });
  assert.deepEqual(data.settings, { prefetch: 1, minSize: 500, target: 'en' });
});
