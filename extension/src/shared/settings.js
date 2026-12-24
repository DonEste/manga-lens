// User settings (storage.local): global defaults plus per-site overrides. Sanitising is pure.
export const DEFAULTS = Object.freeze({ prefetch: 2, minSize: 300, target: 'es' });
/** Languages the engine can translate into (engine/src/manga_lens/languages); the page's own language is detected. */
export const TARGETS = Object.freeze(['de', 'en', 'es', 'fr', 'it', 'pt']);
export const LIMITS = Object.freeze({ prefetch: [0, 5], minSize: [150, 1000] });

const clampInt = (v, [lo, hi], fallback) => {
  const n = Number(v);
  return Number.isFinite(n) ? Math.min(hi, Math.max(lo, Math.round(n))) : fallback;
};

/** Valid global settings from untrusted input. */
export function sanitizeGlobal(raw) {
  return {
    prefetch: clampInt(raw?.prefetch, LIMITS.prefetch, DEFAULTS.prefetch),
    minSize: clampInt(raw?.minSize, LIMITS.minSize, DEFAULTS.minSize),
    target: TARGETS.includes(raw?.target) ? raw.target : DEFAULTS.target,
  };
}

/** Valid per-site entry; only the fields that are present are kept. */
export function sanitizeSite(raw) {
  const out = { auto: !!raw?.auto };
  if (raw?.cookies) out.cookies = true;         // send cookies to this site's image servers on other domains
  if (raw?.prefetch != null) out.prefetch = clampInt(raw.prefetch, LIMITS.prefetch, DEFAULTS.prefetch);
  if (raw?.minSize != null) out.minSize = clampInt(raw.minSize, LIMITS.minSize, DEFAULTS.minSize);
  return out;
}

/** Names of the settings in `raw` (what the user typed) whose valid value is different (they were clamped or are not numbers). */
export function clampedFields(raw, clean) {
  return Object.keys(LIMITS).filter((key) => raw?.[key] != null && raw[key] !== '' && Number(raw[key]) !== clean[key]);
}

/** Effective settings for a page: site overrides on top of the global ones. */
export function effective(global, site) {
  const g = sanitizeGlobal(global);
  return { prefetch: site?.prefetch ?? g.prefetch, minSize: site?.minSize ?? g.minSize, target: g.target };
}

export const isOrigin = (s) => {
  try { return new URL(s).origin === s && /^https?:/.test(s); } catch { return false; }
};

export async function loadAll() {
  const { settings, sites } = await chrome.storage.local.get(['settings', 'sites']);
  const clean = {};
  for (const [origin, v] of Object.entries(sites || {})) if (isOrigin(origin)) clean[origin] = sanitizeSite(v);
  return { global: sanitizeGlobal(settings), sites: clean };
}

/** Saves the settings given in `patch`; the others keep their value. */
export async function saveGlobal(patch) {
  const settings = sanitizeGlobal({ ...(await loadAll()).global, ...patch });
  await chrome.storage.local.set({ settings });
  return settings;
}

export async function saveSite(origin, raw) {
  if (!isOrigin(origin)) return null;
  const { sites } = await chrome.storage.local.get('sites');
  const all = { ...(sites || {}), [origin]: sanitizeSite(raw) };
  await chrome.storage.local.set({ sites: all });
  return all[origin];
}

export async function removeSite(origin) {
  const { sites } = await chrome.storage.local.get('sites');
  if (!sites || !(origin in sites)) return;
  delete sites[origin];
  await chrome.storage.local.set({ sites });
}
