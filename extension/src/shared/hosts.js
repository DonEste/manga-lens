// Private-network rules and validation of image URLs that the extension itself downloads.
import { AppError } from './errors.js';
import { registrableDomain } from './patterns.js';

export const MAX_BYTES = 30 * 1024 * 1024;
const LOCAL_SUFFIXES = ['.local', '.localhost', '.internal', '.lan', '.home.arpa'];

function ipv4(h) {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(h);
  if (!m) return null;
  const p = m.slice(1).map(Number);
  return p.every((n) => n <= 255) ? p : null;
}

function privateV4([a, b, c]) {
  return a === 0 || a === 10 || a === 127 || a >= 224 ||
    (a === 169 && b === 254) || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) ||
    (a === 100 && b >= 64 && b <= 127) || (a === 198 && (b === 18 || b === 19)) ||
    (a === 192 && b === 0 && (c === 0 || c === 2)) || (a === 198 && b === 51 && c === 100) || (a === 203 && b === 0 && c === 113);
}

/** Expands an IPv6 literal (no brackets) to 8 numeric groups, or null. */
function groups6(v6) {
  let t = v6;
  const v4tail = /(\d+\.\d+\.\d+\.\d+)$/.exec(t);
  if (v4tail) {
    const p = ipv4(v4tail[1]);
    if (!p) return null;
    t = t.slice(0, -v4tail[1].length) + ((p[0] << 8) | p[1]).toString(16) + ':' + ((p[2] << 8) | p[3]).toString(16);
  }
  const halves = t.split('::');
  if (halves.length > 2) return null;
  const head = halves[0] ? halves[0].split(':') : [];
  const tail = halves.length === 2 && halves[1] ? halves[1].split(':') : [];
  const fill = halves.length === 2 ? 8 - head.length - tail.length : 0;
  if (fill < 0 || (halves.length === 1 && head.length !== 8)) return null;
  const all = [...head, ...Array(fill).fill('0'), ...tail].map((x) => parseInt(x, 16));
  return all.length === 8 && all.every((n) => n >= 0 && n <= 0xffff) ? all : null;
}

const v4of = (hi, lo) => [hi >> 8, hi & 255, lo >> 8, lo & 255];

function privateV6(v6) {
  const g = groups6(v6);
  if (!g) return true;                                                  // unparsable: refuse
  if (g.slice(0, 6).every((x) => x === 0)) return privateV4(v4of(g[6], g[7]));                        // ::, ::1, ::a.b.c.d
  if (g.slice(0, 5).every((x) => x === 0) && g[5] === 0xffff) return privateV4(v4of(g[6], g[7]));   // ::ffff:a.b.c.d
  if (g[0] === 0x64 && g[1] === 0xff9b && g.slice(2, 6).every((x) => x === 0)) return privateV4(v4of(g[6], g[7]));   // NAT64
  if (g[0] === 0x2002) return privateV4(v4of(g[1], g[2]));              // 6to4
  if (g[0] === 0x2001 && g[1] === 0) return true;                       // Teredo
  if (g[0] === 0x2001 && g[1] === 0xdb8) return true;                   // documentation
  return (g[0] & 0xfe00) === 0xfc00 || (g[0] & 0xffc0) === 0xfe80 || (g[0] & 0xffc0) === 0xfec0 || (g[0] & 0xff00) === 0xff00;
}

/** Is `host` (as URL.hostname gives it) a local/private/reserved address or a name that cannot be public? */
export function isPrivateHost(host) {
  const h = String(host).toLowerCase().replace(/\.+$/, '');
  if (h.startsWith('[') && h.endsWith(']')) return privateV6(h.slice(1, -1));
  const v4 = ipv4(h);
  if (v4) return v4[0] === 255 || privateV4(v4);
  if (!h || !h.includes('.')) return true;
  return h === 'localhost' || LOCAL_SUFFIXES.some((x) => h.endsWith(x));
}

/** Loopback only: `localhost`, `*.localhost`, 127/8, ::1. */
export function isLoopbackHost(host) {
  const h = String(host).toLowerCase().replace(/\.+$/, '');
  if (h === '[::1]') return true;
  const v4 = ipv4(h);
  return v4 ? v4[0] === 127 : h === 'localhost' || h.endsWith('.localhost');
}

/**
 * Validates a URL the extension is about to download.
 *  - localPage: the activated page is itself a loopback site, so loopback hosts are allowed (and only those).
 *  - pageUrl:   for public pages, only default ports (other ports only on the page's own host and port) and no http: images on an
 *               https: page (a public name that resolves to a private address would otherwise reach arbitrary local services).
 * @returns {{ok:true,url:URL}|{ok:false,code:string}}
 */
export function checkImageUrl(urlStr, { localPage, enginePort, pageUrl }) {
  let u;
  try { u = new URL(urlStr); } catch { return { ok: false, code: 'badUrl' }; }
  if (u.protocol !== 'http:' && u.protocol !== 'https:') return { ok: false, code: 'badUrl' };
  if (u.username || u.password) return { ok: false, code: 'badUrl' };
  const priv = isPrivateHost(u.hostname);
  const port = u.port || (u.protocol === 'https:' ? '443' : '80');
  if (priv && String(port) === String(enginePort)) return { ok: false, code: 'privateUrl' };
  if (priv) return localPage && isLoopbackHost(u.hostname) ? { ok: true, url: u } : { ok: false, code: 'privateUrl' };
  if (!localPage) {
    const samePageOrigin = pageUrl && new URL(pageUrl).host === u.host;        // the page can already reach its own origin
    if (u.port && u.port !== '80' && u.port !== '443' && !samePageOrigin) return { ok: false, code: 'privateUrl' };
    if (u.protocol === 'http:' && pageUrl && new URL(pageUrl).protocol !== 'http:') return { ok: false, code: 'privateUrl' };
  }
  return { ok: true, url: u };
}

/**
 * Whether a download of `imageUrl` for a page at `pageUrl` may carry the user's cookies: only for the page's own site
 * (same host, or the same registrable domain), or when the user allowed it for that site. Otherwise a hostile page could
 * make the extension send logged-in requests to any other site it may access, with SameSite cookies attached. (pure)
 */
export function sendsCookies(imageUrl, pageUrl, { allowed = false } = {}) {
  if (allowed) return true;
  try {
    const a = new URL(imageUrl).hostname.toLowerCase(), b = new URL(pageUrl).hostname.toLowerCase();
    if (a === b) return true;
    const base = registrableDomain(a);
    return !!base && base === registrableDomain(b);
  } catch { return false; }
}

const TAIL = '(:[0-9]+)?([/?#]|$)';

/**
 * RE2 expressions matching URLs on local/private hosts (declarativeNetRequest block rules). Several small ones:
 * a single rule exceeds Chrome's 2 KB compiled-regex limit.
 */
export const PRIVATE_URL_REGEXES = [
  `^https?://(localhost|[^/@:]*\\.(localhost|local|internal|lan|arpa))\\.*${TAIL}`,
  `^https?://[a-z0-9_-]+\\.*${TAIL}`,
  `^https?://(0|127|10)\\.[0-9.]+${TAIL}`,
  `^https?://(192\\.168|169\\.254|198\\.1[89]|192\\.0\\.[02])\\.[0-9.]+${TAIL}`,
  `^https?://(172\\.(1[6-9]|2[0-9]|3[01])|100\\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7]))\\.[0-9.]+${TAIL}`,
  `^https?://(22[4-9]|2[3-5][0-9])\\.[0-9.]+${TAIL}`,
  `^https?://\\[(::[0-9a-f:.]*|f[cd][0-9a-f:]*|fe[89abcdef][0-9a-f:]*|ff[0-9a-f:]*|64:ff9b:[0-9a-f:.]*|2002:[0-9a-f:]*|2001:(0)?:[0-9a-f:]*)\\]${TAIL}`,
];

export const STALL_MS = 10_000;
export const TOTAL_MS = 25_000;

/**
 * Downloads with a size cap, a check of the final URL (redirects) and two timeouts: no data for STALL_MS, or more than
 * TOTAL_MS overall. Returns a Blob. With `cookies` the first request carries them but may not be redirected (a redirect
 * could lead to another site, which would get its cookies too); when it is, the redirect is followed without cookies.
 */
export async function download(url, { signal, validate, maxBytes = MAX_BYTES, tm, stallMs = STALL_MS, totalMs = TOTAL_MS, cookies = false }) {
  const ctl = new AbortController();
  let timedOut = false;
  let reader = null;
  const stop = () => { timedOut = true; ctl.abort(); reader?.cancel().catch(() => {}); };
  const total = setTimeout(stop, totalMs);
  let stall = setTimeout(stop, stallMs);
  const poke = () => { clearTimeout(stall); stall = setTimeout(stop, stallMs); };
  const onAbort = () => ctl.abort();
  if (signal?.aborted) ctl.abort(); else signal?.addEventListener('abort', onAbort, { once: true });
  const timeoutError = () => new AppError('download', tm('errTimeout'));
  try {
    let r;
    try {
      if (cookies) {
        try {
          r = await fetch(url, { signal: ctl.signal, credentials: 'include', redirect: 'error' });
        } catch (e) {
          if (e?.name === 'AbortError' || timedOut) throw e;
          r = null;                                      // redirected (or failed): once more, without cookies
        }
      }
      r ??= await fetch(url, { signal: ctl.signal, credentials: 'omit', redirect: 'follow' });
    } catch (e) {
      if (timedOut) throw timeoutError();
      if (e?.name === 'AbortError') throw e;
      throw new AppError('download', tm('errDownload'));
    }
    poke();
    const drop = () => { try { r.body?.cancel(); } catch { /* already closed */ } };
    if (r.url && r.url !== url) {
      const v = validate(r.url);
      if (!v.ok) { drop(); throw new AppError(v.code, tm(v.code === 'privateUrl' ? 'errPrivate' : 'errDownload')); }
    }
    if (!r.ok) { drop(); throw new AppError('download', tm('errDownload')); }
    const type = (r.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
    if (type && !type.startsWith('image/') && !/^(application|binary)\/octet-stream$/.test(type)) {
      drop();
      throw new AppError('download', tm('errNotImage'));
    }
    if (Number(r.headers.get('content-length')) > maxBytes) { drop(); throw new AppError('tooBig', tm('errTooBig')); }
    const parts = [];
    let size = 0;
    reader = r.body.getReader();
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        poke();
        size += value.length;
        if (size > maxBytes) { reader.cancel().catch(() => {}); throw new AppError('tooBig', tm('errTooBig')); }
        parts.push(value);
      }
    } catch (e) {
      if (e instanceof AppError) throw e;
      if (timedOut) throw timeoutError();
      if (e?.name === 'AbortError') throw e;
      throw new AppError('download', tm('errDownload'));
    }
    if (timedOut) throw timeoutError();
    return new Blob(parts, { type: type.startsWith('image/') ? type : 'application/octet-stream' });
  } finally {
    clearTimeout(total); clearTimeout(stall);
    signal?.removeEventListener('abort', onAbort);
  }
}
