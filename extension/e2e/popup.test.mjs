// The popup with the native host installed, files updated on disk and another output language. Its own Chrome, so it can
// run next to e2e.test.mjs.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { launch, waitFor } from './harness.mjs';

const T = { timeout: 60000 };
const HOST = {
  running: true, status: 'ready', profile: 'quality', owner: 'host',
  profiles: [{ name: 'fast', installed: true }, { name: 'quality', installed: true }],
};
let h;
before(async () => { h = await launch({ fakeHost: HOST }); });
after(async () => { await h?.close(); });

const text = (p, sel) => p.eval(`document.querySelector('${sel}')?.textContent.trim()`);
const choose = (p, sel, value) => p.eval(`(()=>{const s=document.querySelector('${sel}');s.value='${value}';s.dispatchEvent(new Event('change',{bubbles:true}))})()`);

test('changing the translator offers to restart the engine, in words', T, async () => {
  const p = await h.newPage(h.url('reader', '/a?f=gen#3'));
  try {
    const pop = await h.openPopup(p);
    await waitFor(() => pop.eval(`document.querySelector('#engine-profile').value==='quality'&&!document.querySelector('#engine-controls').hidden`), { msg: 'the host answers' });
    await choose(pop, '#engine-profile', 'fast');
    await waitFor(() => pop.eval(`!document.querySelector('#engine-start').hidden`), { msg: 'the restart button' });
    assert.equal(await text(pop, '#engine-start'), 'Restart with this translator');
    assert.equal(await pop.eval(`document.querySelector('#update-box').hidden`), true, 'nothing to update');
  } finally { await p.close(); }
});

test('another output language translates the page again, and the engine is told which one', T, async (t) => {
  if (!h.engine) { t.skip('needs the Node mock engine'); return; }
  h.engine.reset();
  const p = await h.newPage(h.url('reader', '/a?f=gen#3'));
  try {
    await h.enable(p);
    await p.waitTranslated('#page');
    const targets = () => h.engine.requests.map((r) => r.target);
    assert.ok(targets().length > 0 && targets().every((x) => x === 'es'), `Spanish by default: ${targets()}`);
    const before = targets().length;
    assert.equal(await p.popup.eval(`document.querySelector('#target').options.length`), 6);
    await choose(p.popup, '#target', 'de');
    await waitFor(() => targets().slice(before).includes('de'), { msg: 'a request in German' });
    await p.waitTranslated('#page');
    assert.ok(targets().slice(before).every((x) => x === 'de'), `only German afterwards: ${targets().slice(before)}`);
    await p.popup.reload();
    await waitFor(() => p.popup.eval(`document.querySelector('#target').value==='de'`), { msg: 'the choice is remembered' });
    await choose(p.popup, '#target', 'es');
  } finally { await p.close(); }
});

test('files updated on disk: no raw message key is shown and the popup offers to reload', T, async () => {
  const file = path.join(h.extPath, '_locales/en/messages.json');
  const messages = JSON.parse(fs.readFileSync(file, 'utf8'));
  const p = await h.newPage(h.url('reader', '/a?f=gen#3'));
  try {
    const pop = await h.openPopup(p);
    await pop.eval(`chrome.i18n.getMessage('extName')`);                   // Chrome now holds the messages of this version
    fs.writeFileSync(file, JSON.stringify({ ...messages, brandNew: { message: 'A new text' } }));
    const popup = path.join(h.extPath, 'popup.html');
    fs.writeFileSync(popup, fs.readFileSync(popup, 'utf8').replace('</main>', '<p id="fresh" data-i18n="brandNew"></p></main>'));
    await pop.reload();
    await waitFor(() => pop.eval(`document.querySelector('#update-box')?.hidden===false`), { msg: 'the offer to reload' });
    assert.equal(await text(pop, '#fresh'), 'A new text');
    assert.equal(await text(pop, '#update'), 'Reload the extension');
  } finally { await p.close(); }
});

test('no console errors', () => assert.deepEqual(h.errors.filter((e) => e.kind !== 'log:network'), []));
