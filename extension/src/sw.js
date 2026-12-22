// Service worker (ES module). It is ephemeral: state lives in storage.session and every listener is registered
// synchronously at top level.
import { AppError, t } from './shared/errors.js';
import { hostPattern, isSafePattern } from './shared/patterns.js';
import { validateRows } from './shared/glossary.js';
import { loadAll } from './shared/settings.js';
import { cleanBatch } from './shared/status.js';
import {
  activate, cleanupTab, deactivate, notify, reconcilePrivateBlock, settingsFor, syncContentScripts, toggleOriginal,
  updateBadge,
} from './background/activation.js';
import { getGlossary, health, putGlossary, rememberHostState } from './background/engine.js';
import { PROFILES, hostCall, publicState } from './background/native.js';
import { grantCapture, handleJob, validateSender } from './background/job.js';
import { clearFrameStatuses, getActivation, listActivations, setFrameStatus } from './background/state.js';

const EXTENSION_PAGES = chrome.runtime.getURL('');

chrome.runtime.onInstalled.addListener(() => { syncContentScripts().catch(() => {}); reconcilePrivateBlock().catch(() => {}); });
chrome.runtime.onStartup.addListener(() => { syncContentScripts().catch(() => {}); reconcilePrivateBlock().catch(() => {}); });
chrome.runtime.onConnect.addListener((port) => { if (port.name === 'job') handleJob(port); });
chrome.runtime.onMessage.addListener((msg, sender, respond) => {
  onMessage(msg, sender).then(respond, (e) => respond({ ok: false, error: e?.message || t('errInternal') }));
  return true;
});
chrome.tabs.onUpdated.addListener((tabId, info, tab) => { onTabUpdated(tabId, info, tab).catch(() => {}); });
chrome.tabs.onRemoved.addListener((tabId) => { cleanupTab(tabId).catch(() => {}); });
chrome.commands.onCommand.addListener((cmd, tab) => { onCommand(cmd, tab).catch(() => {}); });
chrome.permissions.onAdded.addListener(() => { onPermissions(true).catch(() => {}); });
chrome.permissions.onRemoved.addListener(() => { onPermissions(false).catch(() => {}); });
chrome.storage.onChanged.addListener((_c, area) => { if (area === 'local') broadcastSettings().catch(() => {}); });

// ---------------------------------------------------------------- messages
const fromExtensionPage = (s) => s.id === chrome.runtime.id && typeof s.url === 'string' && s.url.startsWith(EXTENSION_PAGES);

async function onMessage(msg, sender) {
  if (sender.id !== chrome.runtime.id || !msg || typeof msg.type !== 'string') throw new AppError('sender', t('errSender'));
  return fromExtensionPage(sender) ? fromPage(msg) : fromContent(msg, sender);
}

async function fromPage(msg) {
  const tabId = msg.tabId;
  switch (msg.type) {
    case 'engine': return health();
    case 'engineState': return engineState();
    case 'engineStart': return engineCommand('start', msg.profile);
    case 'engineStop': return engineCommand('stop');
    case 'activate': return activate(tabId);
    case 'deactivate': await deactivate(tabId); return { ok: true };
    case 'toggleOriginal': return toggleOriginal(tabId);
    case 'retry': await notify(tabId, { action: 'retry' }); return { ok: true };
    case 'offscreen:ready': return { ok: true };
    case 'batchStart': await notify(tabId, { action: 'batch', run: true }, { frameId: 0 }); return { ok: true };
    case 'batchStop': await notify(tabId, { action: 'batch', run: false }, { frameId: 0 }); return { ok: true };
    case 'capture': await grantCapture(tabId); await notify(tabId, { action: 'capture' }, { frameId: 0 }); return { ok: true };
    case 'clearCache': await broadcast({ action: 'clearCache' }); return { ok: true };
    case 'glossaryGet': return { ok: true, glossary: await getGlossary() };
    case 'glossaryPut': {
      const v = validateRows(Array.isArray(msg.rows) ? msg.rows : []);
      if (!v.ok) return { ok: false, row: v.row, reason: v.error };
      await putGlossary(v.terms);
      return { ok: true };
    }
    default: throw new AppError('message', t('errMessage'));
  }
}

// ---------------------------------------------------------------- engine control (native host)
async function engineState() {
  try {
    const s = await hostCall({ cmd: 'status' });
    await rememberHostState(s);
    const { engineProfile } = await chrome.storage.local.get('engineProfile');
    return { ok: true, host: true, chosen: PROFILES.includes(engineProfile) ? engineProfile : null, ...publicState(s) };
  } catch (e) {
    return { ok: false, host: e.code !== 'noHost', error: e.message };
  }
}

async function engineCommand(cmd, profile) {
  if (cmd === 'start' && !PROFILES.includes(profile)) throw new AppError('message', t('errMessage'));
  try {
    const s = await hostCall(cmd === 'start' ? { cmd, profile } : { cmd });
    await rememberHostState(s);
    if (cmd === 'start') await chrome.storage.local.set({ engineProfile: profile });
    if (s.running) await broadcast({ action: 'retry' });
    return { ok: true, host: true, ...publicState(s) };
  } catch (e) {
    return { ok: false, host: e.code !== 'noHost', error: e.message };
  }
}

// ---------------------------------------------------------------- "translate everything" finished: a short sound
const OFFSCREEN = 'offscreen.html';

async function playDone() {
  if (!(await chrome.offscreen.hasDocument?.())) {
    const ready = new Promise((ok) => {
      const on = (m, s) => { if (s.id === chrome.runtime.id && m?.type === 'offscreen:ready') { chrome.runtime.onMessage.removeListener(on); ok(); } };
      chrome.runtime.onMessage.addListener(on);
      setTimeout(ok, 2000);
    });
    await chrome.offscreen.createDocument({ url: OFFSCREEN, reasons: ['AUDIO_PLAYBACK'], justification: 'Sound when every page is translated' });
    await ready;
  }
  await chrome.runtime.sendMessage({ type: 'offscreen:play' }).catch(() => {});
}

async function fromContent(msg, sender) {
  if (msg.type === 'hello') return hello(sender);
  const { tabId } = await validateSender(sender);
  if (msg.type === 'health') return health();
  if (msg.type === 'batchDone') { await playDone().catch(() => {}); return { ok: true }; }
  if (msg.type === 'status') {
    const n = (v) => (Number.isInteger(v) && v >= 0 ? Math.min(v, 100000) : 0);
    await setFrameStatus(tabId, sender.frameId, {
      translated: n(msg.translated), working: n(msg.working), errors: n(msg.errors), waiting: n(msg.waiting),
      tainted: !!msg.tainted,
      batch: cleanBatch(msg.batch),
      message: typeof msg.message === 'string' ? msg.message.slice(0, 160) : '',
      missingHosts: (Array.isArray(msg.missingHosts) ? msg.missingHosts : [])
        .filter((h) => typeof h === 'string' && isSafePattern(h)).slice(0, 6),
    });
    await updateBadge(tabId);
    return { ok: true };
  }
  throw new AppError('message', t('errMessage'));
}

async function hello(sender) {
  let v;
  try {
    v = await validateSender(sender, { requireActive: false });
  } catch (e) {
    if (e.code === 'inactive' && sender.tab?.id != null) await deactivate(sender.tab.id);
    return { active: false };
  }
  let act = v.activation;
  if (!act && sender.frameId === 0) {
    const origin = new URL(sender.url).origin;
    const { sites } = await loadAll();
    if (sites[origin]?.auto && await chrome.permissions.contains({ origins: [hostPattern(sender.url)] })) {
      await activate(v.tabId);
      act = await getActivation(v.tabId);
    }
  }
  if (!act) return { active: false };
  if (sender.frameId === 0) await clearFrameStatuses(v.tabId);   // new document: counters back to zero
  return { active: true, original: !!act.original, settings: await settingsFor(act.origin) };
}

// ---------------------------------------------------------------- tabs, commands, permissions, settings
async function broadcast(cmd) {
  for (const a of await listActivations()) await notify(a.tabId, cmd);
}

async function broadcastSettings() {
  for (const a of await listActivations()) await notify(a.tabId, { action: 'settings', settings: await settingsFor(a.origin) });
}

// Deactivates when the tab goes to another origin; if the new URL is not visible to us, it is another origin.
async function onTabUpdated(tabId, info, tab) {
  if (info.status !== 'loading' && !info.url) return;
  const act = await getActivation(tabId);
  if (!act) return;
  let origin = null;
  try { origin = new URL(info.url ?? tab.url).origin; } catch { /* URL not visible */ }
  if (origin !== act.origin) await cleanupTab(tabId);
  else if (info.status === 'loading') await clearFrameStatuses(tabId);
}

async function onCommand(cmd, tab) {
  tab ??= (await chrome.tabs.query({ active: true, currentWindow: true }))[0];
  if (!tab?.id) return;
  const act = await getActivation(tab.id);
  if (cmd === 'toggle-translation') {
    if (act) return deactivate(tab.id);
    const r = await activate(tab.id);
    if (!r.ok) {
      await chrome.action.setBadgeBackgroundColor({ tabId: tab.id, color: '#b3261e' });
      await chrome.action.setBadgeText({ tabId: tab.id, text: '!' });
      await chrome.action.setTitle({ tabId: tab.id, title: r.error });
    }
  } else if (cmd === 'toggle-original' && act) {
    await toggleOriginal(tab.id);
  }
}

async function onPermissions(added) {
  await syncContentScripts();
  if (!added) return;
  // The popup may have closed when Chrome showed the permission dialog: finish the activation from here.
  const all = await chrome.storage.session.get(null);
  for (const k of Object.keys(all).filter((x) => x.startsWith('want:'))) {
    await chrome.storage.session.remove(k);
    await activate(Number(k.slice(5))).catch(() => {});
  }
  await broadcast({ action: 'retry' });
}
