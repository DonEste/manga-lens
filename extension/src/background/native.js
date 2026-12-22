// Native messaging host (engine/src/manga_lens/host.py): starts, stops and restarts the engine and hands over its
// port and token. Only the service worker uses it. Replies are untrusted input and are checked field by field.
import { AppError, t } from '../shared/errors.js';

export const HOST = 'com.manga_lens.engine';
export const PROFILES = Object.freeze(['fast', 'quality']);
const STATUSES = new Set(['off', 'starting', 'loading', 'ready', 'error']);

/** The host's reply reduced to known fields with valid values; null if it is not a usable reply. (pure) */
export function parseStatus(reply) {
  if (!reply || typeof reply !== 'object' || reply.ok !== true) return null;
  const port = Number.isInteger(reply.port) && reply.port > 0 && reply.port < 65536 ? reply.port : null;
  const token = typeof reply.token === 'string' && /^[\w-]{8,200}$/.test(reply.token) ? reply.token : null;
  if (!port || !token) return null;
  const profiles = (Array.isArray(reply.profiles) ? reply.profiles : [])
    .filter((p) => p && PROFILES.includes(p.name))
    .map((p) => ({ name: p.name, installed: p.installed === true }));
  return {
    running: reply.running === true,
    status: STATUSES.has(reply.status) ? reply.status : 'off',
    port,
    token,
    profile: PROFILES.includes(reply.profile) ? reply.profile : null,
    owner: reply.owner === 'host' || reply.owner === 'terminal' ? reply.owner : null,
    message: typeof reply.message === 'string' ? reply.message.slice(0, 300) : null,     // why the last start failed
    profiles,
  };
}

/** Maps a failed call or an error reply to an AppError. (pure apart from i18n) */
export function hostError(errOrReply) {
  const text = String(errOrReply?.message || '');
  if (errOrReply?.ok === false) {
    const code = String(errOrReply.error || '');
    const known = { missingModel: 'hostMissingModel', foreign: 'hostForeign', startFailed: 'hostStartFailed', notOurs: 'hostNotOurs', busy: 'hostBusy' };
    return new AppError(code || 'host', known[code] ? t(known[code]) : t('hostFailed', [text.slice(0, 160)]));
  }
  if (/not found|forbidden/i.test(text)) return new AppError('noHost', t('hostMissing'));
  return new AppError('host', t('hostFailed', [text.slice(0, 160)]));
}

/**
 * Sends one request to the host. Resolves to the parsed engine state or throws an AppError.
 * @param {object} msg  {cmd, profile?}
 * @param {object} [o]
 * @param {(host:string, msg:object)=>Promise<object>} [o.send]
 * @param {number} [o.timeoutMs]  status is quick; start and stop pass a longer one (background/engine-control.js)
 */
export async function hostCall(msg, { send = (h, m) => chrome.runtime.sendNativeMessage(h, m), timeoutMs = 15_000 } = {}) {
  let timer;
  const timeout = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('timeout')), timeoutMs); });
  let reply;
  try {
    reply = await Promise.race([send(HOST, msg), timeout]);
  } catch (e) {
    throw hostError(e);
  } finally {
    clearTimeout(timer);
  }
  if (reply?.ok !== true) throw hostError(reply);
  const state = parseStatus(reply);
  if (!state) throw new AppError('host', t('hostFailed', ['bad reply']));
  return state;
}

/** The engine state as the popup may see it: everything except the token. (pure) */
export const publicState = ({ token: _token, ...rest }) => rest;
