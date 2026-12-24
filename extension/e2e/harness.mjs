// End-to-end harness: headless Chrome with a throw-away profile, CDP over a pipe, the extension loaded with
// Extensions.loadUnpacked, a mock (Node) or fake (Python) engine, and the test sites. Everything is cleaned up, always.
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import net from 'node:net';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { startSite, HOSTS, RESOLVER_RULES } from './site.mjs';
import { MockEngine } from './mock-engine.mjs';
import { decodePNG, pixel, pageColor } from './png.mjs';
import { isMain } from './util.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const SRC = path.resolve(HERE, '..', 'src');
export const ENGINE_DIR = path.resolve(HERE, '..', '..', 'engine');
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export { HOSTS, pageColor };

/** Polls fn until it returns something truthy (errors count as "not yet"). */
export async function waitFor(fn, { timeout = 10000, step = 100, msg = 'condition' } = {}) {
  const end = Date.now() + timeout; let last;
  while (Date.now() < end) { try { last = await fn(); if (last) return last; } catch (e) { last = e; } await sleep(step); }
  throw new Error(`Timed out waiting for: ${msg}` + (last instanceof Error ? ` (${last.message})` : ''));
}

export function findChrome() {
  if (process.env.CHROME_PATH) return process.env.CHROME_PATH;
  const win = ['PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'].map((v) => process.env[v] && path.join(process.env[v], 'Google', 'Chrome', 'Application', 'chrome.exe'));
  const posix = ['/usr/bin/google-chrome', '/usr/bin/google-chrome-stable', '/opt/google/chrome/chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'];
  const found = [...(process.platform === 'win32' ? win : posix)].find((p) => p && fs.existsSync(p));
  if (!found) throw new Error('Chrome not found: set CHROME_PATH');
  return found;
}

function freePort() {
  return new Promise((ok, bad) => { const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => ok(p)); }); s.on('error', bad); });
}
function killTree(pid) {
  if (!pid) return;
  try {
    if (process.platform === 'win32') spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], { stdio: 'ignore' });
    else { try { process.kill(-pid, 'SIGKILL'); } catch { process.kill(pid, 'SIGKILL'); } }
  } catch { /* already gone */ }
}

// ---------------------------------------------------------------- CDP over a pipe (fd 3 -> Chrome, fd 4 <- Chrome, messages end in \0)
class CDP {
  constructor(proc) {
    this.proc = proc; this.id = 0; this.pending = new Map(); this.listeners = []; this.buf = '';
    proc.stdio[4].setEncoding('utf8');
    proc.stdio[4].on('data', (d) => {
      this.buf += d; let i;
      while ((i = this.buf.indexOf('\0')) >= 0) { const m = this.buf.slice(0, i); this.buf = this.buf.slice(i + 1); if (m) this.#receive(JSON.parse(m)); }
    });
  }
  #receive(m) {
    if (m.id) { const p = this.pending.get(m.id); if (p) { this.pending.delete(m.id); m.error ? p.bad(new Error(`${p.method}: ${m.error.message}`)) : p.ok(m.result); } }
    else for (const l of this.listeners) l(m);
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    return new Promise((ok, bad) => {
      this.pending.set(id, { ok, bad, method });
      const msg = { id, method, params }; if (sessionId) msg.sessionId = sessionId;
      try { this.proc.stdio[3].write(JSON.stringify(msg) + '\0'); } catch (e) { this.pending.delete(id); bad(e); }
    });
  }
  onEvent(f) { this.listeners.push(f); }
}

const elExpr = (sel) => {            // "host>>img" pierces one open shadow root per ">>"
  const [first, ...rest] = sel.split('>>').map((s) => s.trim());
  return rest.reduce((e, s) => `${e}?.shadowRoot?.querySelector(${JSON.stringify(s)})`, `document.querySelector(${JSON.stringify(first)})`);
};
const close = (a, b, tol = 0.6) => ['x', 'y', 'w', 'h'].every((k) => Math.abs(a[k] - b[k]) <= tol);

// ---------------------------------------------------------------- one tab / frame
export class Page {
  constructor(h, targetId, sessionId, { parent = null, type = 'page', url = '' } = {}) {
    Object.assign(this, { h, targetId, sessionId, parent, type, url0: url, popup: null, children: [], tabId: null });
  }
  get root() { return this.parent || this; }
  cdp(m, p) { return this.h.cdp.send(m, p, this.sessionId); }
  async eval(expr) {
    const r = await this.cdp('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error('eval: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
    return r.result.value;
  }
  /** Progress badges (not errors) currently shown by the extension, also inside closed shadow roots (CDP pierces them). */
  async badges() {
    const { root } = await this.cdp('DOM.getDocument', { depth: -1, pierce: true });
    let n = 0;
    const walk = (x) => {
      const at = x.attributes || [];
      for (let i = 0; i < at.length; i += 2) if (at[i] === 'class' && at[i + 1] === 'badge') n++;
      for (const c of [...(x.children || []), ...(x.shadowRoots || [])]) walk(c);
      if (x.contentDocument) walk(x.contentDocument);
    };
    walk(root);
    return n;
  }
  async goto(url) { await this.cdp('Page.navigate', { url }); await waitFor(async () => (await this.eval('document.readyState')) !== 'loading', { msg: 'load ' + url }); }
  async reload() { await this.cdp('Page.reload', {}); await sleep(300); await waitFor(async () => (await this.eval('document.readyState')) === 'complete', { msg: 'reload' }); }
  async frame(part) { return waitFor(() => this.children.find((c) => c.url0.includes(part) || c.currentUrl?.includes(part)), { msg: 'iframe ' + part }); }
  async offset() {
    if (!this.parent) return { x: 0, y: 0 };
    return this.parent.eval(`(()=>{const f=document.querySelector('iframe');const b=f.getBoundingClientRect();return {x:b.x+f.clientLeft,y:b.y+f.clientTop}})()`);
  }
  async rect(sel) {
    const r = await this.eval(`(()=>{const e=${elExpr(sel)};if(!e)return null;const b=e.getBoundingClientRect();return {x:b.x,y:b.y,w:b.width,h:b.height}})()`);
    if (!r) return null; const o = await this.offset(); return { x: r.x + o.x, y: r.y + o.y, w: r.w, h: r.h };
  }
  async screenshot() { return decodePNG(Buffer.from((await this.root.cdp('Page.captureScreenshot', { format: 'png' })).data, 'base64')); }
  async loaded(sel) {
    await waitFor(() => this.eval(`(()=>{const e=${elExpr(sel)};return !!e&&(e.localName!=='img'||(e.complete&&e.naturalWidth>0))})()`), { msg: 'loaded ' + sel });
    return this.rect(sel);
  }
  /** Pixel analysis of an element: red frame (= translated by the mock), centre colour, and whether rect/src stayed stable while capturing. */
  async analyze(sel) {
    const info = () => this.eval(`(()=>{const e=${elExpr(sel)};if(!e)return null;const b=e.getBoundingClientRect();return {x:b.x,y:b.y,w:b.width,h:b.height,src:e.src||'',cur:e.currentSrc||'',srcset:e.srcset||''}})()`);
    const i1 = await info(); if (!i1) return null;
    const shot = await this.screenshot();
    const i2 = await info(); if (!i2) return null;
    const o = await this.offset();
    const rc = { x: i1.x + o.x, y: i1.y + o.y, w: i1.w, h: i1.h };
    const stable = ['x', 'y', 'w', 'h'].every((k) => Math.abs(i1[k] - i2[k]) < 0.5) && i1.src === i2.src && i1.cur === i2.cur && i1.srcset === i2.srcset;
    const red = (p) => p && p[0] > 200 && p[1] < 60 && p[2] < 60;
    const cx = Math.round(rc.x + rc.w / 2), cy = Math.round(rc.y + rc.h / 2), x0 = Math.floor(rc.x), y0 = Math.floor(rc.y), x1 = Math.ceil(rc.x + rc.w) - 1, y1 = Math.ceil(rc.y + rc.h) - 1;
    let reds = 0;
    for (const d of [1, 2]) reds = Math.max(reds, [pixel(shot, x0 + d, cy), pixel(shot, x1 - d, cy), pixel(shot, cx, y0 + d), pixel(shot, cx, y1 - d)].filter(red).length);
    return { rect: rc, translated: reds >= 3 && rc.w >= 20 && rc.h >= 20, center: pixel(shot, cx, cy), stable, src: i1.src, shot };
  }
  async waitTranslated(sel, { timeout = 15000, msg } = {}) {
    let a; await waitFor(async () => (a = await this.analyze(sel)) && a.translated && a.stable, { timeout, step: 150, msg: msg || `translation visible in ${sel}` }); return a;
  }
  async waitOriginal(sel, { timeout = 8000 } = {}) {
    let a; await waitFor(async () => (a = await this.analyze(sel)) && !a.translated && a.stable, { timeout, step: 150, msg: `original image in ${sel}` }); return a;
  }
  /** Stays untranslated for `ms`? */
  async neverTranslated(sel, ms = 3000) {
    const end = Date.now() + ms;
    while (Date.now() < end) { const a = await this.analyze(sel); if (a?.translated) return false; await sleep(200); }
    return true;
  }
  async click(sel) {
    if (!sel.includes('>>')) await this.eval('document.querySelector(' + JSON.stringify(sel) + ')?.scrollIntoView({block:"center"})').catch(() => {});
    const r = await this.rect(sel); if (!r) throw new Error('no element ' + sel);
    const x = r.x + r.w / 2, y = r.y + r.h / 2, p = { x, y, button: 'left', clickCount: 1 };
    await this.root.cdp('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
    await this.root.cdp('Input.dispatchMouseEvent', { ...p, type: 'mousePressed' });
    await this.root.cdp('Input.dispatchMouseEvent', { ...p, type: 'mouseReleased' });
  }
  async key(key, code, vk, modifiers = 0) {
    const base = { key, code, windowsVirtualKeyCode: vk, modifiers };
    await this.cdp('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base });
    await this.cdp('Input.dispatchKeyEvent', { type: 'keyUp', ...base });
  }
  async close() {
    if (this.popup) { await this.popup.close().catch(() => {}); this.popup = null; }
    await this.h.cdp.send('Target.closeTarget', { targetId: this.targetId }).catch(() => {});
    this.h.pages.delete(this.targetId);
  }
  /** What the popup shows for this tab. */
  async popupState() {
    return this.popup.eval(`(()=>{const q=(s)=>document.querySelector(s);const vis=(e)=>!!e&&!e.hidden&&e.offsetParent!==null;return {
      toggle:q('#toggle')?.dataset.active,toggleDisabled:!!q('#toggle')?.disabled,original:q('#original')?.dataset.active,
      engine:q('#engine-status')?.dataset.status,engineText:q('#engine-status')?.textContent,counter:q('#counter')?.textContent,
      grant:vis(q('#grant')),retry:vis(q('#retry')),capture:vis(q('#capture')),message:vis(q('#message'))?q('#message').textContent.trim():''}})()`);
  }
}

// ---------------------------------------------------------------- harness
class Harness {
  constructor(o) {
    this.o = o; this.cdp = null; this.pages = new Map(); this.errors = []; this.sessions = new Map(); this.sw = null; this.swTarget = null;
    this.tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'ml-e2e-')); this.closed = false; this.engineLog = '';
  }
  path(n) { return path.join(this.tmp, n); }
  url(host, route = '/') { return this.site.url(host, route); }

  // ---- engine: Node mock (default), Python fake engine (ENGINE=python) or the real one (real)
  async startEngine() {
    if (this.o.python) {
      const py = process.env.ENGINE_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
      this.py = spawn(py, ['-m', 'manga_lens.cli', 'serve', '--fake-engine', '--delay', '0.4', '--port', String(this.enginePort), '--token-file', this.path('token'), '--cache-dir', this.path('cache')],
        { cwd: ENGINE_DIR, env: { ...process.env, PYTHONPATH: path.join(ENGINE_DIR, 'src') }, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true, detached: process.platform !== 'win32' });
      for (const s of [this.py.stdout, this.py.stderr]) s.on('data', (d) => { this.engineLog = (this.engineLog + d).slice(-3000); });
      await waitFor(async () => (await this.health()) === 'ready', { timeout: 40000, step: 200, msg: `Python engine ready\n${this.engineLog}` });
    } else {
      this.engine = new MockEngine({ port: this.enginePort, token: this.token, delay: this.o.delay ?? 0.15 });
      await this.engine.start();
    }
  }
  async stopEngine() {
    if (this.py) { killTree(this.py.pid); this.py = null; }
    if (this.engine) { await this.engine.stop(); this.engine = null; }
    await waitFor(async () => !(await this.health()), { timeout: 8000, msg: 'engine stopped' });
  }
  /** Starts the Node mock on the same port, keeping its previous settings if given. */
  async restartMock(settings = {}) {
    await this.stopEngine();
    this.engine = new MockEngine({ port: this.enginePort, token: settings.token ?? this.token, delay: settings.delay ?? this.o.delay ?? 0.15, concurrency: settings.concurrency ?? 2 });
    Object.assign(this.engine, { status: settings.status ?? 'ready' });
    await this.engine.start();
    return this.engine;
  }
  async health() {
    try { const r = await fetch(`http://127.0.0.1:${this.enginePort}/v1/health`, { signal: AbortSignal.timeout(1500) }); return (await r.json()).status; } catch { return null; }
  }

  // ---- tabs
  async newPage(url = 'about:blank', { width = 1000, height = 900 } = {}) {
    const { targetId } = await this.cdp.send('Target.createTarget', { url: 'about:blank', newWindow: true });
    const { sessionId, info } = await this.#attach(targetId);
    const p = new Page(this, targetId, sessionId, { url: info.url }); this.pages.set(targetId, p);
    await p.cdp('Page.enable');
    await p.cdp('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false });
    await p.cdp('Target.setAutoAttach', { autoAttach: true, waitForDebuggerOnStart: false, flatten: true });
    if (url !== 'about:blank') await p.goto(url);
    return p;
  }
  async #attach(targetId) {
    const { sessionId } = await this.cdp.send('Target.attachToTarget', { targetId, flatten: true });
    const info = (await this.cdp.send('Target.getTargetInfo', { targetId })).targetInfo; this.sessions.set(sessionId, info);
    await this.cdp.send('Runtime.enable', {}, sessionId).catch(() => {});
    await this.cdp.send('Log.enable', {}, sessionId).catch(() => {});
    return { sessionId, info };
  }
  async findSW() {
    const { targetInfos } = await this.cdp.send('Target.getTargets');
    const t = targetInfos.find((x) => x.type === 'service_worker' && x.url.startsWith(`chrome-extension://${this.extId}/`));
    if (!t) return false;
    if (this.swTarget === t.targetId && this.sw) return true;
    this.sw = (await this.#attach(t.targetId)).sessionId; this.swTarget = t.targetId; return true;
  }
  async evalSW(expr) {
    if (!(await this.findSW())) throw new Error('service worker is not running');
    const r = await this.cdp.send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }, this.sw);
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result.value;
  }
  /** Stops the service worker (Target.closeTarget, else ServiceWorker.stopAllWorkers). Returns how, or null. */
  async stopSW() {
    if (!(await this.findSW())) return 'already stopped';
    const id = this.swTarget;
    const gone = () => waitFor(async () => !(await this.cdp.send('Target.getTargets')).targetInfos.some((t) => t.targetId === id), { timeout: 4000, msg: 'sw stopped' }).then(() => true, () => false);
    this.sw = null; this.swTarget = null;
    await this.cdp.send('Target.closeTarget', { targetId: id }).catch(() => {});
    if (await gone()) return 'Target.closeTarget';
    await this.cdp.send('ServiceWorker.enable', {}, this.aux.sessionId).catch(() => {});
    await this.cdp.send('ServiceWorker.stopAllWorkers', {}, this.aux.sessionId).catch(() => {});
    return (await gone()) ? 'ServiceWorker.stopAllWorkers' : null;
  }

  // ---- extension
  async tabIdOf(page) {
    const href = await page.eval('location.href');
    const tabs = await this.aux.eval(`chrome.tabs.query({}).then((ts) => ts.map((t) => ({ id: t.id, url: t.url || '', pending: t.pendingUrl || '' })))`);
    const t = tabs.find((x) => x.url === href || x.pending === href);
    if (t) return t.id;
    // without host permissions tab URLs are hidden: fall back to the window (every page here has its own window)
    const { windowId } = await this.cdp.send('Browser.getWindowForTarget', { targetId: page.targetId });
    const inWin = await this.aux.eval(`chrome.tabs.query({ windowId: ${windowId} }).then((ts) => ts.map((x) => x.id))`);
    if (inWin.length === 1) return inWin[0];
    throw new Error('tabId not found for ' + href);
  }
  /** Per-site settings, as the popup saves them (`cookies: true` = send cookies to that site's image servers). */
  async setSite(host, values) {
    const origin = this.url(host, '/').replace(/\/$/, '');
    await this.aux.eval(`chrome.storage.local.get('sites').then(({ sites }) => chrome.storage.local.set({ sites: { ...(sites || {}), ${JSON.stringify(origin)}: ${JSON.stringify(values)} } }))`);
  }
  /** Opens popup.html?tab=<id> in its own window (the documented test hook). */
  async openPopup(page) {
    page.tabId = await this.tabIdOf(page);
    page.popup = await this.newPage(`chrome-extension://${this.extId}/popup.html?tab=${page.tabId}`);
    await waitFor(() => page.popup.eval(`(()=>{const b=document.querySelector('#toggle');return !!b&&!b.disabled})()`), { timeout: 10000, msg: '#toggle enabled' });
    return page.popup;
  }
  /** Opens the popup and presses #toggle with a real mouse click (a user gesture). */
  async enable(page, { wait = true } = {}) {
    const pop = page.popup || await this.openPopup(page);
    if ((await pop.eval(`document.querySelector('#toggle').dataset.active`)) !== 'true') await pop.click('#toggle');
    if (wait) await waitFor(() => pop.eval(`document.querySelector('#toggle').dataset.active==='true'`), { timeout: 10000, msg: 'data-active=true after Turn on' });
    return pop;
  }
  async disable(page) {
    await page.popup.click('#toggle');
    await waitFor(() => page.popup.eval(`document.querySelector('#toggle').dataset.active==='false'`), { timeout: 10000, msg: 'data-active=false after Turn off' });
  }
  toggleOriginal(page) { return page.popup.click('#original'); }
  /** Presses #retry if it is visible. */
  async retry(page) {
    const v = await page.popup.eval(`(()=>{const b=document.querySelector('#retry');return !!b&&!b.hidden&&b.offsetParent!==null&&!b.disabled})()`);
    if (v) await page.popup.click('#retry'); return v;
  }
  /** Blobs alive in the browser (chrome://blob-internals) after forcing GC in every live context. */
  async countBlobs() {
    await this.findSW().catch(() => {});
    const sessions = [...this.pages.values()].flatMap((p) => [p, ...p.children]).map((p) => p.sessionId); if (this.sw) sessions.push(this.sw);
    for (const s of sessions) { await this.cdp.send('HeapProfiler.enable', {}, s).catch(() => {}); await this.cdp.send('HeapProfiler.collectGarbage', {}, s).catch(() => {}); }
    await sleep(700);
    const b = await this.newPage('chrome://blob-internals/');
    try { return ((await b.eval('document.body.innerText')).match(/^Refcount:/gm) || []).length; } finally { await b.close(); }
  }
  /** Unloads and loads the extension again from the same folder (what a reload does: pages keep orphaned content scripts, the worker starts fresh). chrome.runtime.reload() cannot be used: it leaves a CDP-loaded extension disabled. */
  async reloadExtension() {
    await this.aux.close().catch(() => {}); this.sw = null; this.swTarget = null;
    await this.cdp.send('Extensions.uninstall', { id: this.extId });
const id = (await this.cdp.send('Extensions.loadUnpacked', { path: this.extPath })).id;
    if (id !== this.extId) throw new Error('the extension id changed after reloading');
    this.aux = await waitFor(async () => { const a = await this.newPage(`chrome-extension://${this.extId}/harness-aux.html`); if (await a.eval("!!(chrome.storage && chrome.tabs)").catch(() => false)) return a; await a.close().catch(() => {}); return null; }, { timeout: 15000, step: 500, msg: "extension pages after reload" });
    await waitFor(() => this.findSW(), { timeout: 8000, msg: 'service worker after reload' }).catch(() => {});
  }
  errorsSince(mark = 0) { return this.errors.slice(mark); }
  siteLog() { return this.site.log; }

  async cleanup() {
    if (this.closed) return; this.closed = true;
    try { await Promise.race([this.cdp?.send('Browser.close'), sleep(1500)]); } catch { /* ignore */ }
    await sleep(200);
    killTree(this.chrome?.pid); killTree(this.py?.pid);
    await this.engine?.stop().catch(() => {}); await this.site?.close().catch(() => {});
    await sleep(400);
    for (let i = 0; i < 15; i++) { try { fs.rmSync(this.tmp, { recursive: true, force: true }); break; } catch { await sleep(400); } }
  }
  close() { return this.cleanup(); }
}

function onEvent(h, m) {
  const info = h.sessions.get(m.sessionId);
  const where = () => ({ where: info ? `${info.type}:${info.url}`.slice(0, 140) : '?', t: Date.now() });
  switch (m.method) {
    case 'Target.attachedToTarget': {
      const { sessionId, targetInfo } = m.params;
      if (targetInfo.type === 'iframe') {
        const parent = [...h.pages.values()].find((p) => p.sessionId === m.sessionId);
        if (parent) {
          h.sessions.set(sessionId, targetInfo); parent.children.push(new Page(h, targetInfo.targetId, sessionId, { parent, type: 'iframe', url: targetInfo.url }));
          h.cdp.send('Runtime.enable', {}, sessionId).catch(() => {}); h.cdp.send('Log.enable', {}, sessionId).catch(() => {});
        }
      }
      break;
    }
    case 'Target.targetInfoChanged': {
      const ti = m.params.targetInfo;
      for (const [k, v] of h.sessions) if (v.targetId === ti.targetId) h.sessions.set(k, ti);
      for (const p of h.pages.values()) { if (p.targetId === ti.targetId) p.currentUrl = ti.url; for (const c of p.children) if (c.targetId === ti.targetId) c.currentUrl = ti.url; }
      break;
    }
    case 'Target.targetDestroyed': if (m.params.targetId === h.swTarget) { h.sw = null; h.swTarget = null; } break;
    case 'Target.targetCreated': if (m.params.targetInfo.type === 'service_worker' && m.params.targetInfo.url.startsWith(`chrome-extension://${h.extId}/`)) h.findSW().catch(() => {}); break;
    case 'Runtime.exceptionThrown': h.errors.push({ kind: 'exception', text: m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text, ...where() }); break;
    case 'Runtime.consoleAPICalled': if (m.params.type === 'error') h.errors.push({ kind: 'console.error', text: m.params.args.map((a) => a.value ?? a.description ?? '').join(' ').slice(0, 300), ...where() }); break;
    case 'Log.entryAdded': if (m.params.entry.level === 'error') h.errors.push({ kind: 'log:' + m.params.entry.source, text: `${m.params.entry.text} ${m.params.entry.url || ''}`.slice(0, 300), ...where() }); break;
  }
}

/**
 * @param {{real?:boolean, python?:boolean, delay?:number, extensionDir?:string, grantHosts?:boolean, recordPermissions?:boolean, tokenInLocal?:string}} opt
 *   grantHosts (default true): host_permissions in the test copy become <all_urls> so no permission dialog is needed; an array grants only those patterns.
 *   recordPermissions: in the TEST COPY ONLY, wrap chrome.permissions.request in popup.js to record its arguments.
 */
export async function launch(opt = {}) {
  const o = { real: false, python: process.env.ENGINE === 'python', grantHosts: true, recordPermissions: false, ...opt };
  o.extensionDir ||= process.env.MM_EXT ? path.resolve(process.env.MM_EXT) : SRC;
  const h = new Harness(o);
  const onExit = () => { if (!h.closed) { killTree(h.chrome?.pid); killTree(h.py?.pid); try { fs.rmSync(h.tmp, { recursive: true, force: true }); } catch { /* ignore */ } } };
  process.once('exit', onExit);
  for (const s of ['SIGINT', 'SIGTERM']) process.once(s, () => { h.cleanup().finally(() => process.exit(130)); });
  try {
    h.enginePort = o.real ? 8777 : await freePort();
    h.site = await startSite({ engine: h.enginePort });
    if (o.real) h.token = fs.readFileSync(path.join(os.homedir(), '.manga-lens', 'token'), 'utf8').trim();   // never printed
    else { h.token = crypto.randomBytes(24).toString('base64url'); fs.writeFileSync(h.path('token'), h.token); }
    if (!o.real) await h.startEngine();
    const ext = h.extPath = h.path('ext'); fs.cpSync(o.extensionDir, ext, { recursive: true });
    const mp = path.join(ext, 'manifest.json'), man = JSON.parse(fs.readFileSync(mp, 'utf8'));
    if (Array.isArray(o.grantHosts)) man.host_permissions = [...new Set([...(man.host_permissions || []), ...o.grantHosts])];
    else if (o.grantHosts) man.host_permissions = [...new Set([...(man.host_permissions || []), '<all_urls>'])];   // <all_urls>: captureVisibleTab needs it (no activeTab gesture in tests)
    fs.writeFileSync(mp, JSON.stringify(man, null, 2));
    fs.writeFileSync(path.join(ext, 'local.json'), JSON.stringify({ port: h.enginePort, token: o.tokenInLocal ?? h.token }));
    fs.writeFileSync(path.join(ext, 'harness-aux.html'), '<!doctype html><title>harness</title>');      // extension-origin page for chrome.tabs / storage
    if (o.recordPermissions) {
      const pj = path.join(ext, 'popup.js');
      fs.writeFileSync(pj, `globalThis.__permRequests = []; { const r = chrome.permissions.request.bind(chrome.permissions); chrome.permissions.request = (p) => { globalThis.__permRequests.push(JSON.parse(JSON.stringify(p))); return r(p); }; }\n` + fs.readFileSync(pj, 'utf8'));
    }
    if (!o.real) {
      // The copy under test has the id of the installed extension, so on a PC with manga-lens installed Chrome would let it
      // talk to the user's own native host: it would follow the real engine's port, and could even start or stop it.
      const reply = o.fakeHost       // a host that answers with this state (start switches the profile)
        ? `{ globalThis.__hostCalls = [...(globalThis.__hostCalls || []), m]; if (m.cmd === 'start') Object.assign(state, { running: true, status: 'ready', profile: m.profile, target: m.target ?? state.target }); return { ok: true, port: ${h.enginePort}, token: ${JSON.stringify(h.token)}, ...state }; }`
        : `{ throw new Error('Specified native messaging host not found.'); }`;
      const sw = path.join(ext, 'sw.js');
      fs.writeFileSync(sw, fs.readFileSync(sw, 'utf8') + `\n{ const state = ${JSON.stringify(o.fakeHost || {})}; chrome.runtime.sendNativeMessage = async (_, m) => ${reply}; }\n`);
    }
    const ci = !!process.env.CI;
    const args = [...(o.lang ? [`--lang=${o.lang}`] : []), `--user-data-dir=${h.path('profile')}`, '--headless=new', '--remote-debugging-pipe', '--enable-unsafe-extension-debugging',
      `--host-resolver-rules=${RESOLVER_RULES}`, '--no-first-run', '--no-default-browser-check', '--disable-sync', '--disable-background-networking',
      '--disable-default-apps', '--disable-component-update', '--password-store=basic', '--window-size=1100,950',
      ...(ci ? ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu'] : []), 'about:blank'];
    h.chrome = spawn(findChrome(), args, { stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe'], windowsHide: true, detached: process.platform !== 'win32' });
    h.chrome.on('error', (e) => h.errors.push({ kind: 'process', text: 'chrome: ' + e.message, where: 'harness' }));
    h.cdp = new CDP(h.chrome); h.cdp.onEvent((m) => onEvent(h, m));
    await h.cdp.send('Target.setDiscoverTargets', { discover: true });
    h.extId = (await h.cdp.send('Extensions.loadUnpacked', { path: ext })).id;
    h.aux = await h.newPage(`chrome-extension://${h.extId}/harness-aux.html`);
    await waitFor(() => h.findSW(), { timeout: 8000, msg: 'extension service worker' }).catch(() => {});
  } catch (e) { await h.cleanup(); throw e; }
  return h;
}

// ---- demo: node harness.mjs [--real]
if (isMain(import.meta.url)) {
  const h = await launch({ real: process.argv.includes('--real') });
  try {
    const p = await h.newPage(h.url('reader', '/a?f=gen#3'));
    await h.enable(p);
    const r = await p.waitTranslated('#page');
    console.log('translated:', r.translated, 'centre', r.center, '· console errors:', h.errors.length);
  } finally { await h.close(); }
}
