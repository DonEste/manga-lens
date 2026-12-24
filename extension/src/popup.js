// Popup. Text is only ever set through textContent. Test hook: popup.html?tab=<id> acts on that tab instead of the active one.
import { aggregate } from './shared/status.js';
import { classifyPage, hostPattern, isSafePattern, neededPatterns, patternLabel } from './shared/patterns.js';
import { LIMITS, clampedFields, effective, loadAll, saveGlobal, saveSite } from './shared/settings.js';
import { isLoopbackHost } from './shared/hosts.js';
import { loadMessages, localizePage, msg, setText } from './shared/i18n-dom.js';
import { fillTargets } from './shared/language-select.js';
import { batchView, engineButtons, preferredProfile } from './shared/engine-ui.js';

const $ = (id) => document.getElementById(id);
const el = {
  engine: $('engine-status'), message: $('message'), toggle: $('toggle'), original: $('original'), counter: $('counter'),
  grant: $('grant'), retry: $('retry'), capture: $('capture'), captureBox: $('capture-box'), siteBox: $('site-box'),
  auto: $('site-auto'), cookies: $('site-cookies'), prefetch: $('site-prefetch'), minSize: $('site-min'), siteMsg: $('site-msg'),
  batch: $('batch'), batchStatus: $('batch-status'),
  controls: $('engine-controls'), profile: $('engine-profile'), start: $('engine-start'), stop: $('engine-stop'),
  target: $('target'), updateBox: $('update-box'), update: $('update'),
};

let tabId = null;
let origin = null;
let supported = false;
let needed = [];          // permissions missing to turn on (computed on open: permissions.request needs the click gesture)
let active = false;
let showingOriginal = false;
let missingHosts = [];    // image hosts without permission, found while active
let siteGranted = false;
let ready = false;       // permissions to request are known

const send = (m) => chrome.runtime.sendMessage({ ...m, tabId });

function note(text) {
  setText(el.message, text || '');
  el.message.hidden = !text;
}

// ---------------------------------------------------------------- engine
let hostState = null;     // last reply of the native host (no token), null when it is not installed
let engineBusy = false;
let hostChecked = false;
let lastHealth = null;    // engine status shown last, to notice it changing

function renderEngineControls() {
  const b = engineButtons(hostState, el.profile.value);
  el.controls.hidden = !b.controls;
  if (!b.controls) return;
  for (const opt of el.profile.options) {
    const p = hostState.profiles.find((x) => x.name === opt.value);
    const label = msg(opt.value === 'fast' ? 'profileFast' : 'profileQuality');
    opt.disabled = !p?.installed;
    setText(opt, p?.installed ? label : msg('profileMissing', label));
  }
  el.start.hidden = !b.start;
  if (b.start) setText(el.start, msg(b.start));
  el.stop.hidden = !b.stop;
  el.start.disabled = engineBusy || !!el.profile.selectedOptions[0]?.disabled;
  el.stop.disabled = engineBusy;
}

async function refreshHost() {
  let r;
  try { r = await chrome.runtime.sendMessage({ type: 'engineState' }); } catch { r = null; }
  hostState = r?.host && r.ok ? r : null;
  hostChecked = true;
  if (hostState) {
    const preferred = preferredProfile(hostState);
    if (preferred && !el.profile.dataset.touched) el.profile.value = preferred;
  } else if (r?.host && r.error) {
    note(r.error);
  }
  renderEngineControls();
  refreshEngine();
}

async function engineAction(type) {
  engineBusy = true;
  renderEngineControls();
  if (type === 'engineStart') { el.engine.dataset.status = 'loading'; setText(el.engine, msg('engineStarting')); }
  try {
    const r = await chrome.runtime.sendMessage({ type, profile: el.profile.value });
    if (r?.ok) { hostState = { ...hostState, ...r }; note(''); } else note(r?.error || msg('activateFailed'));
  } catch {
    note(msg('activateFailed'));
  } finally {
    engineBusy = false;
    renderEngineControls();
    refreshEngine();
  }
}

el.profile.addEventListener('change', () => { el.profile.dataset.touched = '1'; renderEngineControls(); });
el.start.addEventListener('click', () => engineAction('engineStart'));
el.stop.addEventListener('click', () => engineAction('engineStop'));

async function refreshEngine() {
  let h;
  try { h = await chrome.runtime.sendMessage({ type: 'engine' }); } catch { h = { status: 'off' }; }
  const status = ['off', 'loading', 'ready', 'error'].includes(h?.status) ? h.status : 'error';
  el.engine.dataset.status = status;
  if (lastHealth !== null && lastHealth !== status && !engineBusy && hostState) refreshHost();   // the engine started or died
  lastHealth = status;
  const failed = status === 'off' && hostState?.status === 'error' && hostState.message;
  setText(el.engine, {
    off: failed ? msg('engineError', hostState.message)
      : hostChecked && !hostState ? `${msg('engineOff')} ${msg('hostMissing')}` : msg('engineOff'),
    loading: msg('engineLoading'),
    ready: msg('engineReady'),
    error: h?.message ? msg('engineError', h.message) : msg('engineErrorGeneric'),
  }[status]);
}

// ---------------------------------------------------------------- what permissions are needed
// Runs inside the page, so it must be self-contained: image hosts and the URL of each frame.
function scanPage() {
  const urls = [];
  for (const img of document.images) {
    const u = img.currentSrc || img.src;
    if (/^https?:/i.test(u) && (img.naturalWidth === 0 || Math.max(img.naturalWidth, img.naturalHeight) >= 300)) urls.push(u);
  }
  return { frame: location.href, images: urls.slice(0, 300) };
}

async function computeNeeded(tabUrl) {
  let frames = [];
  try {
    const rs = await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: scanPage });
    frames = rs.map((r) => r.result).filter(Boolean);
  } catch { /* no access yet: only the page is requested */ }
  const patterns = neededPatterns([tabUrl, ...frames.filter((f) => f.images.length).map((f) => f.frame)], frames.flatMap((f) => f.images), { localPage: isLoopbackHost(new URL(tabUrl).hostname) });
  const missing = [];
  for (const p of patterns) {
    try { if (!(await chrome.permissions.contains({ origins: [p] }))) missing.push(p); } catch { /* invalid pattern */ }
  }
  return missing;
}

// ---------------------------------------------------------------- state from storage.session
async function readState() {
  const all = await chrome.storage.session.get(null);
  const act = all[`tab:${tabId}`];
  active = !!act;
  showingOriginal = !!act?.original;
  const frames = Object.entries(all).filter(([k]) => k.startsWith(`frame:${tabId}:`)).map(([, v]) => v);
  render(aggregate(frames));
}

function counterText(r) {
  const parts = [r.translated === 1 ? msg('counterOne') : msg('counterMany', r.translated)];
  if (r.working) parts.push(r.waiting ? msg('counterWaiting', r.waiting) : msg('counterWorking', r.working));
  if (r.errors) parts.push(msg('counterErrors', r.errors));
  return parts.join(' · ');
}

function render(r = aggregate([])) {
  missingHosts = r.missingHosts.filter(isSafePattern);
  el.toggle.disabled = !supported || !ready;
  // The label already says what the button does, so it is not also a toggle button (aria-pressed); data-active is for tests.
  el.toggle.dataset.active = String(active);
  setText(el.toggle, active ? msg('btnDeactivate') : msg('btnActivate'));
  el.original.disabled = !active;
  el.original.dataset.active = String(showingOriginal);
  setText(el.original, showingOriginal ? msg('btnTranslation') : msg('btnOriginal'));
  setText(el.counter, counterText(r));
  el.grant.hidden = !active || missingHosts.length === 0;
  if (!el.grant.hidden) setText(el.grant, msg('btnGrant', missingHosts.map(patternLabel).join(', ')));
  el.retry.hidden = !active || (r.errors === 0 && r.waiting === 0);
  el.captureBox.hidden = !active || !r.tainted;
  const b = batchView(active, r.batch);
  el.batch.hidden = !b.button;
  if (b.button) setText(el.batch, msg(b.button));
  el.batch.dataset.running = String(!!r.batch?.running);
  el.batchStatus.hidden = !b.text;
  if (b.text) setText(el.batchStatus, msg(b.text, ...b.args));
  if (active && r.errors && r.message) note(r.message);
  else if (supported && !el.message.dataset.sticky) note('');
}

// ---------------------------------------------------------------- site settings
async function loadSite() {
  if (!supported) return;
  el.siteBox.hidden = false;
  siteGranted = await chrome.permissions.contains({ origins: [hostPattern(origin)] });
  const { global, sites } = await loadAll();
  const e = effective(global, sites[origin]);
  storedSite = sites[origin] || {};
  el.auto.checked = !!sites[origin]?.auto;
  el.auto.disabled = !siteGranted;
  el.cookies.checked = !!sites[origin]?.cookies;
  el.prefetch.value = e.prefetch;
  el.minSize.value = e.minSize;
}

// Only what the user touched becomes a per-site override: the prefilled global values must keep following the global setting.
const touched = new Set();
let storedSite = {};

const SITE_FIELDS = [['prefetch', el.prefetch, 'sitePrefetch'], ['minSize', el.minSize, 'siteMinSize']];

async function saveSiteForm() {
  const s = { auto: el.auto.checked, cookies: el.cookies.checked };
  for (const [key, input] of SITE_FIELDS) {
    if (touched.has(key) && input.value !== '') s[key] = Number(input.value);
    else if (storedSite[key] != null) s[key] = storedSite[key];
  }
  const saved = await saveSite(origin, s);
  storedSite = (await loadAll()).sites[origin] || {};
  // A value outside the allowed range is saved clamped: show the field with the value that applies, and say so.
  const clamped = saved ? clampedFields(s, saved) : [];
  for (const [key, input] of SITE_FIELDS) if (clamped.includes(key)) input.value = saved[key];
  const ranges = SITE_FIELDS.filter(([key]) => clamped.includes(key)).map(([key, , label]) => `${msg(label)} ${LIMITS[key].join('–')}`);
  setText(el.siteMsg, ranges.length ? msg('settingClamped', ranges.join(', ')) : '');
}

el.prefetch.addEventListener('change', () => touched.add('prefetch'));      // registered before the saving listener below
el.minSize.addEventListener('change', () => touched.add('minSize'));
for (const input of [el.auto, el.cookies, el.prefetch, el.minSize]) input.addEventListener('change', () => saveSiteForm().catch(() => {}));

// ---------------------------------------------------------------- output language, updated files
el.target.addEventListener('change', () => { saveGlobal({ target: el.target.value }).catch(() => note(msg('activateFailed'))); });
el.update.addEventListener('click', () => chrome.runtime.reload());

// ---------------------------------------------------------------- actions
el.toggle.addEventListener('click', () => {
  if (active) { send({ type: 'deactivate' }).then(readState); return; }
  // permissions.request must be the first call in the click: it needs the user gesture.
  const missing = needed;
  const request = missing.length ? chrome.permissions.request({ origins: missing }) : Promise.resolve(true);
  // If Chrome closes this window to show its dialog, the service worker finishes the activation (onAdded).
  if (missing.length) chrome.storage.session.set({ [`want:${tabId}`]: true });
  activate(request);
});

async function activate(request) {
  el.toggle.disabled = true;
  try {
    const granted = await request;
    await chrome.storage.session.remove(`want:${tabId}`);
    if (!granted) { note(msg('permissionDenied')); return; }
    const r = await send({ type: 'activate' });
    note(r?.ok ? '' : r?.error || msg('activateFailed'));
  } catch {
    note(msg('activateFailed'));
  } finally {
    el.toggle.disabled = !supported || !ready;
    await readState();
    await loadSite();
  }
}

el.original.addEventListener('click', async () => {
  const r = await send({ type: 'toggleOriginal' });
  if (r && r.ok === false) note(r.error);
  await readState();
});

el.batch.addEventListener('click', async () => {
  await send({ type: el.batch.dataset.running === 'true' ? 'batchStop' : 'batchStart' });
  await readState();
});

el.retry.addEventListener('click', async () => { await send({ type: 'retry' }); await readState(); });

el.capture.addEventListener('click', async () => { await send({ type: 'capture' }); });

el.grant.addEventListener('click', () => {
  const list = missingHosts.filter(isSafePattern);
  if (!list.length) return;
  chrome.permissions.request({ origins: list }).then((ok) => {
    if (ok) send({ type: 'retry' }); else note(msg('grantDenied'));
  }).catch(() => note(msg('permissionError')));
});

// ---------------------------------------------------------------- start
async function init() {
  el.updateBox.hidden = !(await loadMessages());
  localizePage();
  fillTargets(el.target, (await loadAll()).global.target);
  const param = new URLSearchParams(location.search).get('tab');
  tabId = param ? Number(param) : (await chrome.tabs.query({ active: true, currentWindow: true }))[0]?.id;
  refreshEngine();
  refreshHost();
  setInterval(refreshEngine, 3000);
  chrome.storage.onChanged.addListener((_c, area) => { if (area === 'session') readState(); });
  if (!Number.isInteger(tabId)) { note(msg('noTab')); render(); return; }
  let tab;
  try { tab = await chrome.tabs.get(tabId); } catch { note(msg('tabNotFound')); render(); return; }
  const c = classifyPage(tab.url);
  supported = c.ok;
  if (!c.ok) { note(msg(c.reason)); el.message.dataset.sticky = '1'; await readState(); return; }
  origin = c.origin;
  await readState();
  await loadSite();
  if (!active) needed = await computeNeeded(tab.url);
  ready = true;
  render();
}

init();
