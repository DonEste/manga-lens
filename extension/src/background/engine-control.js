// The popup's engine controls: state, start (or restart with another translator) and stop, through the native host.
// Replies to the popup never contain the token.
import { AppError, t } from '../shared/errors.js';
import { rememberHostState } from './engine.js';
import { PROFILES, hostCall, publicState } from './native.js';

// Starting may first stop the running engine (up to 25 s, then a forced stop) and then wait until the new one listens
// (up to 20 s): the host's worst case is about 70 s.
const COMMAND_TIMEOUT_MS = 90_000;

/** What the popup shows: the host state without the token, and the translator the user chose last. */
export async function engineState() {
  try {
    const s = await hostCall({ cmd: 'status' });
    await rememberHostState(s);
    const { engineProfile } = await chrome.storage.local.get('engineProfile');
    return { ok: true, host: true, chosen: PROFILES.includes(engineProfile) ? engineProfile : null, ...publicState(s) };
  } catch (e) {
    return { ok: false, host: e.code !== 'noHost', error: e.message };
  }
}

/**
 * Runs `start` (with a translator) or `stop`. `onRunning` is called when an engine is running afterwards, so pages
 * waiting for it can try again.
 */
export async function engineCommand(cmd, profile, { onRunning = async () => {} } = {}) {
  if (cmd !== 'start' && cmd !== 'stop') throw new AppError('message', t('errMessage'));
  if (cmd === 'start' && !PROFILES.includes(profile)) throw new AppError('message', t('errMessage'));
  try {
    const s = await hostCall(cmd === 'start' ? { cmd, profile } : { cmd }, { timeoutMs: COMMAND_TIMEOUT_MS });
    await rememberHostState(s);
    if (cmd === 'start') await chrome.storage.local.set({ engineProfile: profile });
    if (s.running) await onRunning();
    return { ok: true, host: true, ...publicState(s) };
  } catch (e) {
    return { ok: false, host: e.code !== 'noHost', error: e.message };
  }
}
