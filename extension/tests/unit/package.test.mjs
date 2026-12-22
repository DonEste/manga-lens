import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { SRC, load, loadContent } from './helpers.mjs';

const walk = (dir) => fs.readdirSync(dir, { withFileTypes: true }).flatMap((d) => (d.isDirectory() ? walk(path.join(dir, d.name)) : [path.join(dir, d.name)]));
const read = (f) => fs.readFileSync(f, 'utf8');
const manifest = JSON.parse(read(path.join(SRC, 'manifest.json')));

test('manifest cites only files that exist', () => {
  const cited = new Set([manifest.background.service_worker, manifest.action.default_popup, manifest.options_ui.page,
    ...Object.values(manifest.icons), ...Object.values(manifest.action.default_icon)]);
  for (const f of cited) assert.ok(fs.existsSync(path.join(SRC, f)), `missing ${f}`);
});

test('permissions are exactly the documented ones', () => {
  assert.deepEqual([...manifest.permissions].sort(), ['activeTab', 'declarativeNetRequestWithHostAccess', 'nativeMessaging', 'offscreen', 'scripting', 'storage']);
  assert.deepEqual(manifest.host_permissions, ['http://127.0.0.1/*']);
  assert.deepEqual(manifest.optional_host_permissions, ['http://*/*', 'https://*/*']);
  assert.equal(manifest.web_accessible_resources, undefined);
  assert.equal(manifest.content_scripts, undefined);
  assert.equal(manifest.commands['toggle-translation'].suggested_key.default, 'Alt+T');
  assert.equal(manifest.commands['toggle-original'].suggested_key.default, 'Alt+O');
});

test('the content files injected by the service worker: listed once, all exist, none forgotten, load order works', async () => {
  const { CONTENT_FILES } = await load('background/content-files.js');
  assert.equal(CONTENT_FILES[0], 'content/wiring.js');
  assert.equal(CONTENT_FILES.at(-1), 'content/main.js');
  assert.equal(new Set(CONTENT_FILES).size, CONTENT_FILES.length, 'a file is listed twice');
  for (const f of CONTENT_FILES) assert.ok(fs.existsSync(path.join(SRC, f)), `missing ${f}`);
  const onDisk = walk(path.join(SRC, 'content')).map((f) => path.relative(SRC, f).split(path.sep).join('/'));
  assert.deepEqual(onDisk.filter((f) => !CONTENT_FILES.includes(f)), [], 'content files that are not in CONTENT_FILES');
  assert.ok(await loadContent(), 'every file finds what it needs in the order listed');
});

test('relative imports resolve', () => {
  for (const f of walk(SRC).filter((x) => x.endsWith('.js'))) {
    for (const [, rel] of read(f).matchAll(/from '(\.[^']+)'/g)) assert.ok(fs.existsSync(path.resolve(path.dirname(f), rel)), `${f} -> ${rel}`);
  }
});

test('no innerHTML / eval / remote code anywhere in the extension', () => {
  for (const f of walk(SRC).filter((x) => /\.(js|html)$/.test(x))) {
    const s = read(f);
    assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function/.test(s), `${f} uses unsafe API`);
    assert.ok(!/<script[^>]+src=["']https?:/.test(s), `${f} loads remote script`);
  }
});

test('locales: same keys in en and es, every key used in code exists, no key is unused', () => {
  const en = JSON.parse(read(path.join(SRC, '_locales/en/messages.json')));
  const es = JSON.parse(read(path.join(SRC, '_locales/es/messages.json')));
  assert.deepEqual(Object.keys(en).sort(), Object.keys(es).sort());
  const used = new Set();
  let corpus = '';
  for (const f of walk(SRC).filter((x) => /\.(js|html|json)$/.test(x) && !x.includes('_locales'))) {
    const s = read(f);
    corpus += s;
    for (const m of s.matchAll(/\b(?:t|tm|msg|getMessage)\(\s*'([A-Za-z0-9_]+)'/g)) used.add(m[1]);
    for (const m of s.matchAll(/data-i18n(?:-attr)?="(?:[a-z-]+:)?([A-Za-z0-9_]+)"/g)) used.add(m[1]);
    for (const m of s.matchAll(/__MSG_([A-Za-z0-9_]+)__/g)) used.add(m[1]);
    for (const m of s.matchAll(/\bt\('([A-Za-z0-9_]+)'/g)) used.add(m[1]);
  }
  used.add('glossaryErrempty'); used.add('glossaryErrlong'); used.add('glossaryErrduplicate'); used.add('glossaryErrtooMany');
  for (const k of used) assert.ok(k in en, `missing locale key ${k}`);
  // a key that is only named as a string (chosen with a ternary, kept in a table) is used too
  for (const k of Object.keys(en)) assert.ok(used.has(k) || new RegExp(`['"\`]${k}['"\`]`).test(corpus), `unused locale key ${k}`);
});
