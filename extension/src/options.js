// Options page. Every value goes through textContent / value (no HTML is ever built from data).
import { MAX_SOURCE, MAX_TARGET, rowsFromResponse } from './shared/glossary.js';
import { loadMessages, localizePage, msg, setText } from './shared/i18n-dom.js';
import { fillTargets } from './shared/language-select.js';
import { patternLabel } from './shared/patterns.js';
import { LIMITS, clampedFields, loadAll, removeSite, saveGlobal } from './shared/settings.js';

const $ = (id) => document.getElementById(id);
const send = (m) => chrome.runtime.sendMessage(m);

function make(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  Object.assign(node, props);
  node.append(...children);
  return node;
}

// ---------------------------------------------------------------- engine
async function refreshEngine() {
  let h;
  try { h = await send({ type: 'engine' }); } catch { h = { status: 'off' }; }
  const status = ['off', 'loading', 'ready', 'error'].includes(h?.status) ? h.status : 'error';
  $('engine-status').dataset.status = status;
  setText($('engine-status'), {
    off: h?.message || msg('engineOff'), loading: msg('engineLoading'), ready: msg('engineReady'),
    error: h?.message ? msg('engineError', h.message) : msg('engineErrorGeneric'),
  }[status]);
  setText($('engine-port'), h?.port ? msg('optEnginePort', h.port) : '');
  setText($('engine-version'), h?.version ? msg('optEngineVersion', h.version) : msg('optEngineNoVersion'));
}

// ---------------------------------------------------------------- global settings
async function loadSettings() {
  const { global } = await loadAll();
  $('prefetch').value = global.prefetch;
  $('min-size').value = global.minSize;
  fillTargets($('target'), global.target);
}

$('target').addEventListener('change', () => saveGlobal({ target: $('target').value }));

const GLOBAL_FIELDS = [['prefetch', 'prefetch', 'optPrefetch'], ['minSize', 'min-size', 'optMinSize']];

$('save-settings').addEventListener('click', async () => {
  const typed = { prefetch: $('prefetch').value, minSize: $('min-size').value };
  const saved = await saveGlobal(typed);
  $('prefetch').value = saved.prefetch;
  $('min-size').value = saved.minSize;
  // A value outside the allowed range is saved clamped: say which one and what applies now.
  const clamped = clampedFields(typed, saved);
  const ranges = GLOBAL_FIELDS.filter(([key]) => clamped.includes(key)).map(([key, , label]) => `${msg(label).replace(/\s*\(.*\)\s*$/, '')} ${LIMITS[key].join('–')}`);
  setText($('settings-msg'), ranges.length ? msg('settingClamped', ranges.join(', ')) : msg('optSaved'));
});

// ---------------------------------------------------------------- shortcuts
async function loadShortcuts() {
  const list = $('shortcuts');
  list.replaceChildren();
  for (const c of await chrome.commands.getAll()) {
    if (c.name.startsWith('_')) continue;
    list.append(make('li', {}, make('span', { textContent: c.description }), make('kbd', { textContent: c.shortcut || msg('optNoShortcut') })));
  }
}

// ---------------------------------------------------------------- glossary
const rowsBody = $('glossary-rows');

function addRow(source = '', target = '') {
  const a = make('input', { type: 'text', value: source, maxLength: MAX_SOURCE });
  const b = make('input', { type: 'text', value: target, maxLength: MAX_TARGET });
  a.setAttribute('aria-label', msg('glossarySource'));
  b.setAttribute('aria-label', msg('glossaryTarget'));
  const remove = make('button', { type: 'button', textContent: msg('glossaryRemove') });
  const tr = make('tr', {}, make('td', {}, a), make('td', {}, b), make('td', {}, remove));
  remove.addEventListener('click', () => { tr.remove(); nameRemoveButtons(); });
  a.addEventListener('input', nameRemoveButtons);
  rowsBody.append(tr);
  nameRemoveButtons();
  return a;
}

/** Every Remove button gets its own accessible name: the term it removes (or the row number while the term is empty). */
function nameRemoveButtons() {
  rowsBody.querySelectorAll('tr').forEach((tr, i) => {
    const term = tr.querySelector('input').value.trim() || String(i + 1);
    tr.querySelector('button').setAttribute('aria-label', msg('glossaryRemoveTerm', term));
  });
}

const readRows = () => [...rowsBody.querySelectorAll('tr')].map((tr) => [...tr.querySelectorAll('input')].map((i) => i.value));

async function loadGlossary() {
  const r = await send({ type: 'glossaryGet' });
  rowsBody.replaceChildren();
  if (!r?.ok) { $('glossary-msg').textContent = msg('glossaryLoadFailed', r?.error || ''); return; }
  for (const [s, t] of rowsFromResponse(r.glossary)) addRow(s, t);
  $('glossary-msg').textContent = '';
}

$('glossary-add').addEventListener('click', () => addRow().focus());

$('glossary-save').addEventListener('click', async () => {
  const r = await send({ type: 'glossaryPut', rows: readRows() });
  if (r?.ok) { $('glossary-msg').textContent = msg('glossarySaved'); return; }
  if (r?.reason) {
    $('glossary-msg').textContent = msg(`glossaryErr${r.reason}`, r.row + 1);
    rowsBody.querySelectorAll('tr')[r.row]?.querySelector('input')?.focus();
  } else {
    $('glossary-msg').textContent = msg('glossarySaveFailed', r?.error || '');
  }
});

// ---------------------------------------------------------------- sites
async function loadSites() {
  const list = $('sites');
  list.replaceChildren();
  const { sites } = await loadAll();
  const { origins = [] } = await chrome.permissions.getAll();
  const patterns = origins.filter((o) => o !== 'http://127.0.0.1/*');
  const known = new Set(patterns);
  for (const o of Object.keys(sites)) if (!known.has(`${o}/*`)) patterns.push(`${o}/*`);
  if (!patterns.length) { list.append(make('li', { textContent: msg('sitesEmpty') })); return; }
  for (const p of patterns.sort()) {
    const site = sites[p.replace(/\/\*$/, '')];
    const label = patternLabel(p);
    const info = make('span', {}, make('strong', { textContent: label }), ' ', make('span', { className: 'muted', textContent: site?.auto ? msg('siteAutoOn') : msg('siteManual') }));
    const button = make('button', { type: 'button', textContent: msg('glossaryRemove') });
    button.setAttribute('aria-label', msg('siteRemove', label));
    button.addEventListener('click', async () => {
      await removeSite(p.replace(/\/\*$/, ''));
      try { await chrome.permissions.remove({ origins: [p] }); } catch { /* not a granted pattern */ }
      await loadSites();
    });
    list.append(make('li', {}, info, button));
  }
}

// ---------------------------------------------------------------- memory
$('clear-cache').addEventListener('click', async () => {
  await send({ type: 'clearCache' });
  $('cache-msg').textContent = msg('cacheCleared');
});

await loadMessages();
localizePage();
refreshEngine();
setInterval(refreshEngine, 4000);
loadSettings();
loadShortcuts();
loadGlossary();
loadSites();
