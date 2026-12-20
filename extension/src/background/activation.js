// Per-tab activation: record, content-script injection/registration, badge, private-address rule.
import { AppError, t } from '../shared/errors.js';
import { classifyPage } from '../shared/patterns.js';
import { effective, loadAll } from '../shared/settings.js';
import { CONTENT_FILES } from './content-files.js';
import { reconcilePrivateBlock } from './dnr.js';
import { aggregate } from '../shared/status.js';
import {
  getActivation, getFrameStatuses, listActivations, removeActivation, setActivation,
} from './state.js';

const SCRIPT_ID = 'ml-content';

export async function settingsFor(origin) {
  const { global, sites } = await loadAll();
  return effective(global, sites[origin]);
}

export async function notify(tabId, cmd, options) {
  try { await chrome.tabs.sendMessage(tabId, { type: 'command', ...cmd }, options); } catch { /* no content script there */ }
}

async function inject(tabId) {
  for (const target of [{ tabId, allFrames: true }, { tabId }]) {
    try {
      await chrome.scripting.executeScript({ target, files: CONTENT_FILES });
      return true;
    } catch { /* try the top frame only */ }
  }
  return false;
}

export async function activate(tabId) {
  if (!Number.isInteger(tabId)) throw new AppError('message', t('errMessage'));
  const tab = await chrome.tabs.get(tabId);
  const c = classifyPage(tab.url);
  if (!c.ok) return { ok: false, error: t(c.reason) };
  const previous = await getActivation(tabId);
  const act = previous && previous.origin === c.origin
    ? previous
    : { origin: c.origin, original: false, session: `s${crypto.randomUUID().replaceAll('-', '').slice(0, 24)}`, since: Date.now() };
  await setActivation(tabId, act);
  await syncContentScripts();
  if (!(await inject(tabId))) {
    await removeActivation(tabId);
    return { ok: false, error: t('errNoAccess') };
  }
  await notify(tabId, { action: 'activate', original: !!act.original, settings: await settingsFor(act.origin) });
  await updateBadge(tabId);
  await reconcilePrivateBlock();
  return { ok: true };
}

export async function deactivate(tabId) {
  if (!Number.isInteger(tabId)) return;
  await notify(tabId, { action: 'deactivate' });
  await cleanupTab(tabId);
}

export async function cleanupTab(tabId) {
  await removeActivation(tabId);
  try { await chrome.action.setBadgeText({ tabId, text: '' }); } catch { /* tab is gone */ }
  await reconcilePrivateBlock();
}

export async function toggleOriginal(tabId) {
  const act = await getActivation(tabId);
  if (!act) return { ok: false, error: t('errInactive') };
  act.original = !act.original;
  await setActivation(tabId, act);
  await notify(tabId, { action: 'original', value: act.original });
  return { ok: true, original: act.original };
}

export async function updateBadge(tabId) {
  const act = await getActivation(tabId);
  if (!act) return;
  const r = aggregate(await getFrameStatuses(tabId));
  const warn = r.missingHosts.length > 0 || r.errors > 0;
  const text = warn ? '!' : r.translated > 0 ? String(r.translated) : '•';
  try {
    await chrome.action.setBadgeBackgroundColor({ tabId, color: warn ? '#b3261e' : '#2b5fd9' });
    await chrome.action.setBadgeTextColor?.({ tabId, color: '#ffffff' });
    await chrome.action.setBadgeText({ tabId, text });
  } catch { /* tab closed */ }
}

/** Block private URLs for extension downloads unless an activated tab is itself a local site. */
export { reconcilePrivateBlock };

// A registered content script covers reloads and iframes without the `webNavigation` permission. When the tab
// is not activated it only asks once whether it should start, then stays idle.
let chain = Promise.resolve();
export function syncContentScripts() {
  const p = chain.then(async () => {
    const { origins = [] } = await chrome.permissions.getAll();
    const existing = await chrome.scripting.getRegisteredContentScripts({ ids: [SCRIPT_ID] });
    if (!origins.length) {
      if (existing.length) await chrome.scripting.unregisterContentScripts({ ids: [SCRIPT_ID] });
      return;
    }
    const def = { id: SCRIPT_ID, js: CONTENT_FILES, matches: origins, allFrames: true, runAt: 'document_idle', persistAcrossSessions: true };
    const sameMatches = existing.length && JSON.stringify([...existing[0].matches].sort()) === JSON.stringify([...origins].sort());
    const sameFiles = existing.length && JSON.stringify(existing[0].js) === JSON.stringify(CONTENT_FILES);
    if (!existing.length) await chrome.scripting.registerContentScripts([def]);
    else if (!sameMatches || !sameFiles) await chrome.scripting.updateContentScripts([def]);
  });
  chain = p.catch(() => {});
  return p;
}
