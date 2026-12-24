// One Port per job. The content script asks for a translation (by URL, by bytes, or of the visible tab) or for the
// original bytes of a URL ("source"), and receives the result in base64 chunks. When the Port closes, everything
// is aborted (download, engine request) and the engine is told to drop the job.
import { AppError, isAbort, t } from '../shared/errors.js';
import { MAX_BYTES, checkImageUrl, download, isLoopbackHost, sendsCookies } from '../shared/hosts.js';
import { loadAll } from '../shared/settings.js';
import { toPng } from './reencode.js';
import { fromBase64, blobChunks } from '../shared/base64.js';
import { hostPattern, imagePattern } from '../shared/patterns.js';
import { Semaphore } from '../shared/semaphore.js';
import { cancel, enginePort, translate } from './engine.js';
import { refererGate } from './dnr.js';
import { getActivation } from './state.js';

const semaphore = new Semaphore(2);   // engine requests in flight, across all tabs
const perHost = new Map();            // downloads in flight per image host (a slow server cannot starve the rest)
const PER_HOST = 3;
const CAPTURE_PERMIT_MS = 15_000;

// The service worker stays alive while any job is running (the content-side ping alone is not enough).
let activeJobs = 0;
let keepAlive = 0;
function jobStarted() {
  if (activeJobs++ === 0) keepAlive = setInterval(() => { chrome.runtime.getPlatformInfo(); }, 20_000);
}
function jobEnded() {
  if (--activeJobs === 0) clearInterval(keepAlive);
}

/** Called for a capture the user asked for in the popup: one short-lived, single-use permit per tab. */
export const grantCapture = (tabId) => chrome.storage.session.set({ [`capture:${tabId}`]: Date.now() + CAPTURE_PERMIT_MS });
async function takeCapture(tabId) {
  const key = `capture:${tabId}`;
  const got = (await chrome.storage.session.get(key))[key];
  await chrome.storage.session.remove(key);
  return Number.isFinite(got) && got > Date.now();
}

/** The sender must be a frame of an activated tab of this extension. Returns {tabId, activation, frameUrl}. */
export async function validateSender(sender, { requireActive = true } = {}) {
  if (sender?.id !== chrome.runtime.id || sender.tab?.id == null) throw new AppError('sender', t('errSender'));
  const activation = await getActivation(sender.tab.id);
  if (!activation && requireActive) throw new AppError('inactive', t('errInactive'));
  if (activation && sender.frameId === 0 && new URL(sender.url).origin !== activation.origin) {
    throw new AppError('inactive', t('errInactive'));
  }
  if (activation && sender.frameId !== 0) {
    let origin;
    try { origin = new URL(sender.url).origin; } catch { throw new AppError('sender', t('errSender')); }
    if (origin !== activation.origin && !(await chrome.permissions.contains({ origins: [`${origin}/*`] }))) {
      throw new AppError('noPermission', t('errNoPermission'), { pattern: `${origin}/*` });
    }
  }
  return { tabId: sender.tab.id, activation, frameUrl: sender.url };
}

export function handleJob(port) {
  const ctrl = new AbortController();
  const id = `j${crypto.randomUUID().replaceAll('-', '')}`;
  let closed = false;
  let head = null;
  let started = false;
  let engineStarted = false;
  let bytes = 0;
  const parts = [];

  const send = (m) => { if (!closed) try { port.postMessage(m); } catch { closed = true; } };
  const fail = (e) => {
    if (isAbort(e) || closed) return;
    const err = e instanceof AppError ? e : new AppError('internal', t('errInternal'));
    send({ type: 'error', code: err.code, message: err.message, wait: err.wait, pattern: err.pattern });
  };
  const start = () => {
    if (started) return;
    started = true;
    jobStarted();
    run().catch(fail).finally(jobEnded);
  };

  port.onDisconnect.addListener(() => {
    closed = true;
    ctrl.abort();
    if (engineStarted) cancel(id);
    void chrome.runtime.lastError;
  });

  port.onMessage.addListener((m) => {
    if (!m || typeof m.type !== 'string') return;
    if (m.type === 'job' && !head) {
      head = m;
      if (m.mode !== 'bytes') start();
    } else if (m.type === 'chunk' && head?.mode === 'bytes' && typeof m.b64 === 'string') {
      const u8 = fromBase64(m.b64);
      bytes += u8.length;
      if (bytes > MAX_BYTES) { fail(new AppError('tooBig', t('errTooBig'))); ctrl.abort(); return; }
      parts.push(u8);
    } else if (m.type === 'end' && head?.mode === 'bytes') {
      start();
    }
    // 'ping' only keeps the service worker alive during a long job
  });

  async function run() {
    const { activation, frameUrl } = await validateSender(port.sender);
    const priority = head.priority === 1 ? 1 : 0;
    const order = Number.isFinite(head.order) ? head.order : 0;

    if (head.mode === 'source') {          // original bytes, no engine (used to cut very tall images)
      await sendBlob(await fetchSource(String(head.url), activation, frameUrl, ctrl.signal));
      return;
    }

    // Download / capture first, outside the engine slot: a slow image server must not hold engine capacity.
    let input;
    if (head.mode === 'url') input = await fetchSource(String(head.url), activation, frameUrl, ctrl.signal);
    else if (head.mode === 'capture') input = await captureTab(port.sender);
    else {
      input = new Blob(parts, { type: typeof head.mime === 'string' ? head.mime : 'application/octet-stream' });
      parts.length = 0;
    }
    input = await toPng(input);               // decoded by Chrome: the engine only ever parses PNG written by the browser
    const release = await semaphore.acquire(priority * 1e9 + order, ctrl.signal);
    try {
      const page = Number.isInteger(head.page) && head.page >= 0 ? head.page : undefined;
      const { target } = (await loadAll()).global;
      if (closed) return;
      engineStarted = true;
      const out = await translate(input, { session: activation.session, page, priority, id, target, signal: ctrl.signal });
      await sendBlob(out);
    } finally {
      release();
    }
  }

  async function sendBlob(blob) {
    send({ type: 'head', mime: blob.type || 'image/webp', bytes: blob.size });
    for await (const b64 of blobChunks(blob)) {
      if (closed) return;
      send({ type: 'chunk', b64 });
    }
    send({ type: 'done' });
  }
}

async function captureTab(sender) {
  if (sender.frameId !== 0 || !sender.tab?.active || !(await takeCapture(sender.tab.id))) throw new AppError('capture', t('errCapture'));
  try {
    const dataUrl = await chrome.tabs.captureVisibleTab(sender.tab.windowId, { format: 'png' });
    return await (await fetch(dataUrl)).blob();
  } catch {
    throw new AppError('capture', t('errCapture'));
  }
}

/** Validates and downloads an image URL on behalf of a frame. */
async function fetchSource(urlStr, activation, frameUrl, signal) {
  let frame;
  try { frame = new URL(frameUrl); } catch { throw new AppError('sender', t('errSender')); }
  const localPage = isLoopbackHost(new URL(activation.origin).hostname) && isLoopbackHost(frame.hostname);
  const port = await enginePort();
  const validate = (u) => checkImageUrl(u, { localPage, enginePort: port, pageUrl: frameUrl });
  const v = validate(urlStr);
  if (!v.ok) throw new AppError(v.code, t(v.code === 'privateUrl' ? 'errPrivate' : 'errBadUrl'));
  if (!(await chrome.permissions.contains({ origins: [hostPattern(urlStr)] }))) {
    throw new AppError('noPermission', t('errNoPermission'), { pattern: imagePattern(urlStr, { localPage }) });
  }
  const host = v.url.hostname;
  if (!perHost.has(host)) perHost.set(host, new Semaphore(PER_HOST));
  const slots = perHost.get(host);
  const slot = await slots.acquire(0, signal);
  try {
    const release = await refererGate.acquire(host, frame.origin + '/', signal);
    try {
      const { sites } = await loadAll();
      const cookies = sendsCookies(v.url.href, frameUrl, { allowed: !!sites[activation.origin]?.cookies });
      return await download(v.url.href, { signal, validate, tm: t, cookies });
    } finally {
      await release();
    }
  } finally {
    slot();
    if (slots.active === 0 && slots.waiting === 0) perHost.delete(host);
  }
}
