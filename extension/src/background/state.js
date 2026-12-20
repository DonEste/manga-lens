// State in storage.session. The service worker can die at any moment: nothing important lives only in memory.
const S = () => chrome.storage.session;

export const tabKey = (id) => `tab:${id}`;
export const frameKey = (tab, frame) => `frame:${tab}:${frame}`;

/** Activation record of a tab: {origin, original, session, since} or undefined. */
export async function getActivation(tabId) {
  const k = tabKey(tabId);
  return (await S().get(k))[k];
}
export const setActivation = (tabId, v) => S().set({ [tabKey(tabId)]: v });

export async function listActivations() {
  const all = await S().get(null);
  return Object.entries(all).filter(([k]) => k.startsWith('tab:')).map(([k, v]) => ({ tabId: Number(k.slice(4)), ...v }));
}

/** Per-frame status reported by the content scripts (counters, missing hosts…). */
export const setFrameStatus = (tabId, frame, v) => S().set({ [frameKey(tabId, frame)]: v });

export async function getFrameStatuses(tabId) {
  const all = await S().get(null);
  const prefix = `frame:${tabId}:`;
  return Object.entries(all).filter(([k]) => k.startsWith(prefix)).map(([, v]) => v);
}

export async function clearFrameStatuses(tabId) {
  const all = await S().get(null);
  const prefix = `frame:${tabId}:`;
  const keys = Object.keys(all).filter((k) => k.startsWith(prefix));
  if (keys.length) await S().remove(keys);
}

export async function removeActivation(tabId) {
  await S().remove(tabKey(tabId));
  await clearFrameStatuses(tabId);
}
