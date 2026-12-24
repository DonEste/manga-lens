// Mock of the engine HTTP API (docs/ARCHITECTURE.md) written in Node, so CI needs no Python.
// Besides the happy path it can be "loading", failing, slow or have a different token, and it records every request.
import http from 'node:http';
import crypto from 'node:crypto';
import { decodePNG, encodePNG } from './png.mjs';

/** Red 'frame' = translated (like the Python fake engine); 'tint' sets blue to 255 and keeps every other pixel (for seam checks). */
export function transform(png, mode = 'frame') {
  const im = decodePNG(png), c = im.channels, g = Math.max(1, Math.min(6, Math.floor(Math.min(im.w, im.h) / 10)));
  const rgb = Buffer.alloc(im.w * im.h * 3);
  for (let y = 0; y < im.h; y++) for (let x = 0; x < im.w; x++) {
    const o = (y * im.w + x) * c, d = (y * im.w + x) * 3;
    rgb[d] = im.data[o]; rgb[d + 1] = im.data[c >= 3 ? o + 1 : o]; rgb[d + 2] = im.data[c >= 3 ? o + 2 : o];
    if (mode === 'tint') rgb[d + 2] = 255;
    else if (x < g || y < g || x >= im.w - g || y >= im.h - g) { rgb[d] = 255; rgb[d + 1] = 0; rgb[d + 2] = 0; }
  }
  return encodePNG(im.w, im.h, rgb);
}

/**
 * Identity of an image by its pixels (RGB), not its bytes: the extension re-encodes every image as PNG in Chrome, so the
 * bytes the engine gets differ from the file the site served, but the pixels are the same.
 */
export function pixelHash(png) {
  const im = decodePNG(png), c = im.channels, rgb = Buffer.alloc(im.w * im.h * 3);
  for (let i = 0, o = 0; i < im.w * im.h; i++, o += c) {
    rgb[i * 3] = im.data[o]; rgb[i * 3 + 1] = im.data[c >= 3 ? o + 1 : o]; rgb[i * 3 + 2] = im.data[c >= 3 ? o + 2 : o];
  }
  return crypto.createHash('sha1').update(`${im.w}x${im.h}:`).update(rgb).digest('hex').slice(0, 12);
}

export class MockEngine {
  /** @param {{port:number, token:string, delay?:number, concurrency?:number}} o  delay in seconds */
  constructor({ port, token, delay = 0.15, concurrency = 2 }) {
    Object.assign(this, { port, token, delay, concurrency });
    this.status = 'ready';        // ready | loading | error
    this.mode = 'frame';          // frame | tint
    this.failTranslate = false;   // 500 on every translation
    this.requests = [];           // one entry per /v1/translate
    this.cancels = [];            // ids received by /v1/cancel
    this.glossary = { terms: {} };
    this.glossaryPuts = []; this.glossaryGets = 0;
    this.queue = []; this.running = 0; this.seq = 0;
    this.server = http.createServer((q, s) => this.#handle(q, s));
  }
  start() { return new Promise((ok, bad) => { this.server.once('error', bad); this.server.listen(this.port, '127.0.0.1', ok); }); }
  stop() { return new Promise((ok) => { this.server.closeAllConnections?.(); this.server.close(() => ok()); }); }
  reset() { this.requests.length = 0; this.cancels.length = 0; this.glossaryPuts.length = 0; }
  /** Requests that were not aborted or cancelled. */
  get served() { return this.requests.filter((r) => r.state === 'done'); }

  #json(res, code, body, cors) { res.writeHead(code, { 'Content-Type': 'application/json', ...cors }); res.end(JSON.stringify(body)); }

  #handle(req, res) {
    const url = new URL(req.url, 'http://x'), origin = req.headers.origin;
    const cors = origin && origin.startsWith('chrome-extension://')
      ? { 'Access-Control-Allow-Origin': origin, 'Access-Control-Allow-Headers': 'Authorization, Content-Type, X-Cache-Key', 'Access-Control-Allow-Methods': 'GET, POST, PUT', Vary: 'Origin' } : {};
    if (origin && !origin.startsWith('chrome-extension://')) return this.#json(res, 403, { error: 'origin_not_allowed', message: 'Origin not allowed' }, cors);
    if (!/^(127\.0\.0\.1|localhost)(:\d+)?$/.test(req.headers.host || '')) return this.#json(res, 403, { error: 'host_not_allowed', message: 'Host not allowed' }, cors);
    if (req.method === 'OPTIONS') { res.writeHead(204, cors); return res.end(); }
    if (url.pathname === '/v1/health') {
      const nonce = url.searchParams.get('nonce');
      const proof = nonce && /^[0-9a-f]{32,128}$/.test(nonce)
        ? crypto.createHmac('sha256', this.token).update(`manga-lens-proof:${nonce}:${this.port}`).digest('hex') : undefined;
      return this.#json(res, 200, { status: this.status, version: 'mock-1', ...(proof && { proof }) }, cors);
    }
    if (req.headers.authorization !== `Bearer ${this.token}`) return this.#json(res, 401, { error: 'unauthorized', message: 'Wrong token' }, cors);
    if (url.pathname === '/v1/cancel') { const id = url.searchParams.get('id'); this.cancels.push(id); this.#cancel(id); return this.#json(res, 200, { ok: true }, cors); }
    if (url.pathname === '/v1/glossary') {
      if (req.method === 'GET') { this.glossaryGets++; return this.#json(res, 200, this.glossary, cors); }
      return this.#body(req, (buf) => { try { this.glossary = JSON.parse(buf.toString()); this.glossaryPuts.push(this.glossary); this.#json(res, 200, { ok: true }, cors); } catch { this.#json(res, 400, { error: 'bad_request', message: 'JSON' }, cors); } });
    }
    if (url.pathname === '/v1/texts') return this.#json(res, 200, [], cors);
    if (url.pathname === '/v1/translate' && req.method === 'POST') return this.#translate(req, res, url, cors);
    this.#json(res, 404, { error: 'not_found', message: 'route' }, cors);
  }

  #body(req, done) { const parts = []; req.on('data', (d) => parts.push(d)); req.on('end', () => done(Buffer.concat(parts))); }

  #translate(req, res, url, cors) {
    this.#body(req, (buf) => {
      const r = {
        seq: ++this.seq, id: url.searchParams.get('id'), session: url.searchParams.get('session'), page: url.searchParams.get('page'), target: url.searchParams.get('target'),
        priority: Number(url.searchParams.get('priority') ?? 0), hash: (() => { try { return pixelHash(buf); } catch { return 'not-png'; } })(),
        bytes: buf.length, state: 'queued', tQueued: Date.now(), tStart: 0, tEnd: 0, buf, res, cors, timer: null,
      };
      this.requests.push(r);
      if (this.status === 'loading') { r.state = 'error'; return this.#json(res, 503, { error: 'loading', message: 'Engine is loading' }, cors); }
      if (this.failTranslate || this.status === 'error') { r.state = 'error'; return this.#json(res, 500, { error: 'internal', message: 'Simulated engine failure' }, cors); }
      res.on('close', () => { if (r.state === 'queued' || r.state === 'running') { r.state = 'aborted'; r.tEnd = Date.now(); clearTimeout(r.timer); if (r.wasRunning) this.running--; this.#pump(); } });
      this.queue.push(r);
      this.#pump();
    });
  }

  #cancel(id) {
    const r = this.requests.find((x) => x.id === id && (x.state === 'queued' || x.state === 'running'));
    if (!r) return;
    clearTimeout(r.timer);
    if (r.state === 'running') { this.running--; r.wasRunning = false; }
    r.state = 'cancelled'; r.tEnd = Date.now();
    this.queue = this.queue.filter((x) => x !== r);
    this.#json(r.res, 409, { error: 'cancelled', message: 'Cancelled' }, r.cors);
    this.#pump();
  }

  #pump() {
    while (this.running < this.concurrency && this.queue.length) {
      this.queue.sort((a, b) => a.priority - b.priority || a.seq - b.seq);    // visible (0) before prefetch (1)
      const r = this.queue.shift();
      r.state = 'running'; r.wasRunning = true; r.tStart = Date.now(); this.running++;
      r.timer = setTimeout(() => {
        this.running--; r.wasRunning = false;
        try {
          const out = transform(r.buf, this.mode);
          r.state = 'done'; r.tEnd = Date.now();
          r.res.writeHead(200, { 'Content-Type': 'image/png', 'X-Cache-Key': r.hash, 'X-Cache': 'miss', ...r.cors }); r.res.end(out);
        } catch (e) { r.state = 'error'; this.#json(r.res, 415, { error: 'unsupported_media', message: String(e.message) }, r.cors); }
        if (r.buf?.length > 24) r.size = [r.buf.readUInt32BE(16), r.buf.readUInt32BE(20)];   // PNG IHDR: width, height
        r.buf = null;
        this.#pump();
      }, this.delay * 1000);
    }
  }
}
