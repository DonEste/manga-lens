// Client for the local engine (docs/ARCHITECTURE.md). Only the service worker talks to it; the token never leaves here.
import { AppError, t } from '../shared/errors.js';
import { hostCall } from './native.js';

const DEFAULT_PORT = 8777;

/** Maps an engine error response to an AppError with a short message. (pure apart from i18n) */
export function classify(status, body) {
  const code = body && typeof body.error === 'string' ? body.error : '';
  switch (status) {
    case 400: return new AppError('badRequest', String(body?.message || t('errUnexpected', ['400'])).slice(0, 200));
    case 401: return new AppError('token', t('errToken'));
    case 403: return new AppError('rejected', t('errRejected'));
    case 409: return new AppError('cancelled', t('errCancelled'));
    case 413: return new AppError('tooBig', t('errTooBig'));
    case 415: return new AppError('format', t('errFormat'));
    case 500: return new AppError('engineFailed', t('errEngineFailed'));
    case 503:
      if (/busy|queue/.test(code)) return new AppError('busy', t('errBusy'), { wait: true });
      if (/error|failed/.test(code)) return new AppError('engineError', String(body?.message || t('errEngineLoadFailed')).slice(0, 200));
      return new AppError('loading', t('errLoading'), { wait: true });
    default: return new AppError('engine', t('errUnexpected', [String(status)]));
  }
}

let cfg = null;
let cfgAt = 0;
let hostDownUntil = 0;
const HOST_RETRY_MS = 30_000;

/** `local.json` ({"port","token"}), written into the extension folder by `start.ps1`; null if absent or invalid. */
async function fromLocalJson() {
  try {
    const r = await fetch(chrome.runtime.getURL('local.json'), { cache: 'no-store' });
    if (!r.ok) return null;
    const j = await r.json();
    if (typeof j?.token !== 'string' || j.token.length < 8) return null;
    return { port: Number.isInteger(j.port) && j.port > 0 && j.port < 65536 ? j.port : DEFAULT_PORT, token: j.token };
  } catch { return null; }
}

/** Port and token from the native host (kept in storage.session, which content scripts cannot read). */
async function fromHost(force) {
  if (!force) {
    const { engineCfg } = await chrome.storage.session.get('engineCfg');
    if (engineCfg?.token) return engineCfg;
  }
  if (Date.now() < hostDownUntil) return null;
  try {
    const s = await hostCall({ cmd: 'status' });
    return rememberHostState(s);
  } catch {
    hostDownUntil = Date.now() + HOST_RETRY_MS;
    return null;
  }
}

/** Keeps the port and token of a host reply for the next requests. */
export async function rememberHostState(state) {
  const c = { port: state.port, token: state.token };
  await chrome.storage.session.set({ engineCfg: c });
  cfg = c;
  cfgAt = Date.now();
  hostDownUntil = 0;
  return c;
}

/** Where the engine listens and its token: local.json (start script), else the native host. */
export async function readConfig(force = false) {
  if (!force && cfg && Date.now() - cfgAt < 10_000) return cfg;
  const c = (await fromLocalJson()) ?? (await fromHost(force));
  if (!c) {
    cfg = null;
    throw new AppError('noConfig', t('engineOff'), { wait: true });
  }
  cfg = c;
  cfgAt = Date.now();
  return cfg;
}

export async function enginePort() {
  try { return (await readConfig()).port; } catch { return DEFAULT_PORT; }
}

/** {status: off|loading|ready|error, message?, version?, port?} */
export async function health() {
  let c;
  try { c = await readConfig(); } catch (e) { return { status: 'off', message: e.message, noConfig: true }; }
  try {
    const r = await fetch(`http://127.0.0.1:${c.port}/v1/health`, { cache: 'no-store', signal: AbortSignal.timeout(4000) });
    const j = await r.json();
    if (j.status === 'ready' || j.status === 'loading') return { status: j.status, version: j.version, port: c.port, profile: j.profile ?? null };
    return { status: 'error', message: String(j.message || t('errEngineLoadFailed')).slice(0, 200), port: c.port };
  } catch {
    return { status: 'off', message: t('engineOff'), port: c.port };
  }
}

async function call(path, init = {}, { retryToken = true } = {}) {
  for (let attempt = 0; ; attempt++) {
    const c = await readConfig(attempt > 0);
    let r;
    try {
      r = await fetch(`http://127.0.0.1:${c.port}${path}`, {
        ...init,
        headers: { ...(init.headers || {}), Authorization: `Bearer ${c.token}` },
        cache: 'no-store',
      });
    } catch (e) {
      if (e?.name === 'AbortError') throw e;
      throw new AppError('off', t('engineOff'), { wait: true });
    }
    if (r.ok) return r;
    let body = null;
    try { body = await r.clone().json(); } catch { /* no JSON body */ }
    if (r.status === 401 && attempt === 0 && retryToken) continue;   // start script may have rewritten the token
    throw classify(r.status, body);
  }
}

/** Sends the bytes to the engine and returns the translated image as a Blob. Throws AppError or AbortError. */
export async function translate(blob, { session, page, priority = 0, id, signal }) {
  const qs = new URLSearchParams({ priority: String(priority), id });
  if (session) qs.set('session', session);
  if (Number.isInteger(page) && page >= 0) qs.set('page', String(page));
  const r = await call(`/v1/translate?${qs}`, {
    method: 'POST', body: blob, signal, headers: { 'Content-Type': blob.type || 'application/octet-stream' },
  });
  return r.blob();
}

/** Best effort: tells the engine to drop a job (the disconnect already does, this covers queued jobs). */
export async function cancel(id) {
  try { await call(`/v1/cancel?id=${encodeURIComponent(id)}`, { method: 'POST' }, { retryToken: false }); } catch { /* gone already */ }
}

export async function getGlossary() {
  return (await call('/v1/glossary')).json();
}

export async function putGlossary(terms) {
  await call('/v1/glossary', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ terms }),
  });
}
