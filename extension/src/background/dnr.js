// declarativeNetRequest session rules:
//  - Referer (page origin + "/") for downloads made by this extension, one rule per host, held through RefererGate.
//  - A block rule so that downloads started on behalf of a PUBLIC page cannot reach private addresses, even through
//    a redirect. It is only installed while no activated tab is a local site (rules are global, not per tab).
import { PRIVATE_URL_REGEXES, isLoopbackHost } from '../shared/hosts.js';
import { RefererGate } from '../shared/referer-gate.js';
import { enginePort } from './engine.js';
import { listActivations } from './state.js';

const BLOCK_IDS = PRIVATE_URL_REGEXES.map((_, i) => i + 1);   // 1..n
const ALLOW_ID = 5000;
const ALLOW_LOOPBACK_ID = 5001;
const LOOPBACK_REGEX = '^https?://(localhost|[^/@:]*\\.localhost|127\\.[0-9.]+|\\[::1\\])\\.*(:[0-9]+)?([/?#]|$)';
const FIRST_HOST_ID = 10;
const TYPES = ['xmlhttprequest', 'other'];
const ids = new Map();
let nextId = FIRST_HOST_ID;
const freeIds = [];

/** Rule that sets the Referer and removes Origin for requests started by this extension only. (pure) */
export function refererRule(id, host, referer, extensionId) {
  return {
    id,
    priority: 3,                       // above the allow rules (2), which would otherwise stop it from applying
    action: {
      type: 'modifyHeaders',
      requestHeaders: [
        { header: 'referer', operation: 'set', value: referer },
        { header: 'origin', operation: 'remove' },
      ],
    },
    condition: { requestDomains: [host], initiatorDomains: [extensionId], resourceTypes: TYPES },
  };
}

/** Rules that block private URLs for this extension, except the engine itself. (pure) */
export function privateBlockRules(enginePort, extensionId, allowLoopback = false) {
  return [
    ...PRIVATE_URL_REGEXES.map((regexFilter, i) => ({
      id: BLOCK_IDS[i], priority: 1, action: { type: 'block' },
      condition: { regexFilter, isUrlFilterCaseSensitive: false, initiatorDomains: [extensionId], resourceTypes: TYPES },
    })),
    {
      id: ALLOW_ID, priority: 2, action: { type: 'allow' },
      condition: { urlFilter: `|http://127.0.0.1:${enginePort}/`, initiatorDomains: [extensionId], resourceTypes: TYPES },
    },
    // A loopback test/local site is activated: only loopback is let through, other private ranges stay blocked.
    ...(allowLoopback ? [{
      id: ALLOW_LOOPBACK_ID, priority: 2, action: { type: 'allow' },
      condition: { regexFilter: LOOPBACK_REGEX, isUrlFilterCaseSensitive: false, initiatorDomains: [extensionId], resourceTypes: TYPES },
    }] : []),
  ];
}

const idFor = (host) => {
  if (!ids.has(host)) ids.set(host, freeIds.pop() ?? nextId++);
  return ids.get(host);
};
const dropId = (host) => { const id = ids.get(host); if (id !== undefined) { ids.delete(host); freeIds.push(id); } };

/** Removes every session rule left by a previous service-worker life; resolves when done. */
export const ready = (async () => {
  try {
    const rules = await chrome.declarativeNetRequest.getSessionRules();
    if (rules.length) await chrome.declarativeNetRequest.updateSessionRules({ removeRuleIds: rules.map((r) => r.id) });
    await installBlock();            // session rules do not survive a worker restart that cleared them: put the block back
  } catch { /* nothing to clean */ }
})();

async function installBlock() {
  const local = (await listActivations()).some((a) => isLoopbackHost(new URL(a.origin).hostname));
  await chrome.declarativeNetRequest.updateSessionRules({
    removeRuleIds: [...BLOCK_IDS, ALLOW_ID, ALLOW_LOOPBACK_ID],
    addRules: privateBlockRules(await enginePort(), chrome.runtime.id, local),
  });
}

export const refererGate = new RefererGate(
  async (host, referer) => {
    await ready;
    const id = idFor(host);
    await chrome.declarativeNetRequest.updateSessionRules({
      removeRuleIds: [id], addRules: [refererRule(id, host, referer, chrome.runtime.id)],
    });
  },
  async (host) => {
    await ready;
    await chrome.declarativeNetRequest.updateSessionRules({ removeRuleIds: [idFor(host)] });
    dropId(host);
  },
);

/** Re-evaluates the private-address block (call when the set of activated tabs changes). */
export async function reconcilePrivateBlock() {
  await ready;
  await installBlock();
}
