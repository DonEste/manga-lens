// Host-permission patterns for a page and for its image servers (pure logic).
const SECOND_LEVEL = new Set(['co', 'com', 'net', 'org', 'gov', 'edu', 'ac', 'ne', 'or', 'go', 'gob', 'nom', 'ltd', 'plc', 'sch', 'mil',
  'id', 'in', 'gen', 'biz', 'info', 'mod', 'nic', 'lg', 'ed', 'gr', 'web']);
export const MAX_PATTERNS = 6;

// Hosting platforms where subdomains belong to different people: never grant `*.` on them, only the exact host.
const SHARED_SUFFIXES = new Set([
  'github.io', 'githubusercontent.com', 'gitlab.io', 'cloudfront.net', 'blogspot.com', 'herokuapp.com', 'pages.dev', 'workers.dev',
  'amazonaws.com', 'azureedge.net', 'azurewebsites.net', 'b-cdn.net', 'fastly.net', 'akamaized.net', 'akamaihd.net', 'netlify.app',
  'vercel.app', 'web.app', 'firebaseapp.com', 'googleusercontent.com', 'r2.dev', 'wordpress.com', 'wixsite.com', 'weebly.com',
  'tumblr.com', 'ytimg.com', 'imgur.com', 'onrender.com', 'fly.dev', 'glitch.me', 'repl.co', 'surge.sh', 'neocities.org', 'ngrok.io',
  'trycloudflare.com', 'cloudflare.net', 'edgekey.net', 'edgesuite.net', 'stackpathcdn.com', 'cdn77.org', 'digitaloceanspaces.com',
  'backblazeb2.com', 'storage.googleapis.com', 'appspot.com', 'blob.core.windows.net', 'myshopify.com', 'bunnycdn.com', 'kxcdn.com',
]);

export function isIp(host) {
  return /^\d{1,3}(\.\d{1,3}){3}$/.test(host) || (host.startsWith('[') && host.endsWith(']'));
}

/** True for names that are never public (loopback/LAN names, single labels). */
const isLocalName = (h) => !h.includes('.') || /\.(localhost|local|internal|lan|arpa)$/.test(h);

/** The domain a `*.` pattern may be attached to, or null when only the exact host is acceptable. */
export function registrableDomain(host) {
  const h = String(host).toLowerCase().replace(/\.+$/, '');
  if (isIp(h) || isLocalName(h)) return null;
  const p = h.split('.');
  if (p.length === 2 && p[1].length === 2 && SECOND_LEVEL.has(p[0])) return null;      // co.uk itself
  let base = p.slice(-2).join('.');
  if (p.length >= 3 && p[p.length - 1].length === 2 && SECOND_LEVEL.has(p[p.length - 2])) base = p.slice(-3).join('.');
  if (p.some((_, i) => i <= p.length - 2 && SHARED_SUFFIXES.has(p.slice(i).join('.')))) return null;
  return base;
}

function parseHttp(urlStr) {
  try {
    const u = new URL(urlStr);
    return u.protocol === 'http:' || u.protocol === 'https:' ? u : null;
  } catch { return null; }
}

/** Exact host pattern, `https://reader.site.com/*` (also what permissions.contains is asked about). */
export function hostPattern(urlStr) {
  const u = parseHttp(urlStr);
  return u ? `${u.protocol}//${u.hostname}/*` : null;
}

/**
 * Image server pattern, `https://*.cdn.com/*`; IPs, local names and shared hosting suffixes stay exact.
 * On a public page (`localPage` false) private/IP hosts give null: they are never requested.
 * Image CDNs often rotate sub-domains (a., b., aa.), hence `*.`. The popup lists every pattern it asks for, and cookies
 * never go to another site unless the user allows it (shared/hosts.js sendsCookies), so a wide grant does not let a page
 * make logged-in requests elsewhere.
 */
export function imagePattern(urlStr, { localPage = false } = {}) {
  const u = parseHttp(urlStr);
  if (!u) return null;
  const h = u.hostname.toLowerCase().replace(/\.+$/, '');
  const base = registrableDomain(h);
  if (!base) return !localPage && (isIp(h) || isLocalName(h)) ? null : `${u.protocol}//${h}/*`;
  return `${u.protocol}//*.${base}/*`;
}

/** Patterns needed: the frames (exact) and the image servers, most used first. At most MAX_PATTERNS. */
export function neededPatterns(pageUrls, imageUrls, { localPage = false } = {}) {
  const out = [];
  const add = (p) => { if (p && !out.includes(p) && out.length < MAX_PATTERNS) out.push(p); };
  for (const u of pageUrls.slice(0, 3)) add(hostPattern(u));
  const count = new Map();
  for (const u of imageUrls) { const p = imagePattern(u, { localPage }); if (p) count.set(p, (count.get(p) || 0) + 1); }
  for (const [p] of [...count].sort((x, y) => y[1] - x[1])) add(p);
  return out;
}

/** A pattern the popup may ask the user to grant: one host or `*.` + a registrable, non-shared domain. No bare wildcards. */
export function isSafePattern(p) {
  const m = /^(https?):\/\/(\*\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)*|\[[0-9a-f:]+\])\/\*$/.exec(String(p));
  if (!m) return false;
  return m[2] ? registrableDomain(m[3]) === m[3] : true;
}

/** Short label for the UI: `*.cdn.com`. */
export function patternLabel(pattern) {
  return String(pattern).replace(/^[a-z*]+:\/\//, '').replace(/\/\*$/, '');
}

/** Can the extension work on this tab URL? {ok, origin} or {ok:false, reason: i18n key}. */
export function classifyPage(url) {
  if (!url) return { ok: false, reason: 'noAccess' };
  let u;
  try { u = new URL(url); } catch { return { ok: false, reason: 'noAccess' }; }
  if (u.protocol !== 'http:' && u.protocol !== 'https:') return { ok: false, reason: 'unsupportedPage' };
  if (u.hostname === 'chromewebstore.google.com' || (u.hostname === 'chrome.google.com' && u.pathname.startsWith('/webstore'))) {
    return { ok: false, reason: 'webStore' };
  }
  if (/\.pdf$/i.test(u.pathname)) return { ok: false, reason: 'pdf' };
  return { ok: true, origin: u.origin };
}
