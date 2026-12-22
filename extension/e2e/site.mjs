// Local reader sites for the end-to-end tests. One HTTP server on 127.0.0.1; the Host header picks the "site".
// *.localhost hosts resolve by themselves in Chrome; the *.example hosts need the harness' --host-resolver-rules.
// All pages are generated here: there are no manga images in the repository.
// Manual use: node site.mjs [--port 8099] [--engine 8777]     (PAGES_DIR=<folder with .jpg/.png> serves real pages at /m/N.jpg)
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { pageImage, stripImage } from './png.mjs';
import { isMain } from './util.mjs';

export const HOSTS = {
  reader: 'reader.localhost',            // the reading site
  cdn: 'img.cdn-test.localhost',         // open CDN; /hot/ needs a Referer, also used by the CSP page
  ck: 'ck.cdn-test.localhost',           // CDN that needs a cookie under /ck/
  hostile: 'hostile.localhost',          // hostile page
  frame: 'frame.localhost',              // second origin (iframe, second tab, origin change)
  other: 'other.localhost',
  pub: 'public.sitea-test.example',      // "public" names, mapped to 127.0.0.1 by the harness
  pubcdn: 'img.cdnp-test.example',
};
export const RESOLVER_RULES = 'MAP *.example 127.0.0.1';
const TOTAL = 20;
const PAGES_DIR = process.env.PAGES_DIR && fs.existsSync(process.env.PAGES_DIR) ? process.env.PAGES_DIR : null;
const realPages = PAGES_DIR ? fs.readdirSync(PAGES_DIR).filter((f) => /\.(jpe?g|png|webp)$/i.test(f)).sort() : [];

// ------------------------------------------------------------------ client scripts (served as /js/NAME.js)
const COMMON = `
const P = new URLSearchParams(location.search);
const F = P.get('f') || 'gen';                               // gen = generated pages, m = real pages (PAGES_DIR)
const PORT = location.port;
const CDN = P.get('cdn') ? 'http://' + P.get('cdn') + ':' + PORT : '';
const PRE = +(P.get('pre') || 1);                            // how many following pages the reader preloads
function u(n, base, extra) { n = Math.max(1, n); base = base === undefined ? CDN : base;
  return base + (F === 'gen' ? '/gen/' + n + '.png' + (extra || '') : '/m/' + n + '.jpg'); }
const $ = (id) => document.getElementById(id);
`;
const JS = {
  common: COMMON,
  a: `let n = +location.hash.slice(1) || 1; const T = 200;
function go(k) { n = Math.max(1, Math.min(T, k)); $('page').src = u(n); history.replaceState(null, '', '#' + n);
  for (let i = 1; i <= PRE; i++) new Image().src = u(n + i);          // like hitomi.la: preload the next ones
  $('info').textContent = n; }
addEventListener('keydown', (e) => { if (e.key == 'ArrowRight') go(n + 1); if (e.key == 'ArrowLeft') go(n - 1); });
$('page').onclick = () => go(n + 1); $('next').onclick = () => go(n + 1); $('prev').onclick = () => go(n - 1);
addEventListener('hashchange', () => go(+location.hash.slice(1) || 1));
window.go = go; go(n);`,
  b: `const c = $('strip'); for (let i = 1; i <= 8; i++) { const im = document.createElement('img'); im.loading = 'lazy'; im.width = 600; im.height = 840; im.src = u(i); im.className = 'strip'; c.append(im); }`,
  c: `let n = +location.hash.slice(1) || 1;
function go(k) { n = Math.max(1, k); $('left').src = u(n + 1); $('right').src = u(n); history.replaceState(null, '', '#' + n); $('info').textContent = n + '-' + (n + 1); }
$('next').onclick = () => go(n + 2); $('prev').onclick = () => go(n - 2); go(n);`,
  d: `const p = +(P.get('p') || 1); $('page').src = u(p); $('info').textContent = p;
function to(k) { const q = new URLSearchParams(location.search); q.set('p', Math.max(1, k)); location.search = q.toString(); }
$('page').onclick = () => to(p + 1); $('next').onclick = () => to(p + 1); $('prev').onclick = () => to(p - 1);`,
  e: `let n = +location.hash.slice(1) || 1;
function go(k) { n = Math.max(1, k); history.replaceState(null, '', '#' + n);
  const g = (w) => '/gen/' + n + '.png?w=' + w;
  $('s1').srcset = g(500) + ' 1x, ' + g(1000) + ' 2x'; $('p1').src = g(500);
  $('p2').srcset = g(400) + ' 400w, ' + g(800) + ' 800w, ' + g(1200) + ' 1200w'; $('p2').sizes = '(min-width: 700px) 500px, 100vw'; $('p2').src = g(400);
  $('info').textContent = n; }
$('next').onclick = () => go(n + 1); $('prev').onclick = () => go(n - 1); go(n);`,
  f: `let n = +location.hash.slice(1) || 1; const H = 'http://${HOSTS.cdn}:' + PORT, K = 'http://${HOSTS.ck}:' + PORT;
function go(k) { n = Math.max(1, k); history.replaceState(null, '', '#' + n);
  $('hot').src = H + '/hot/' + n + '.png';
  if (window.__ck) $('ck').src = K + '/ck/' + n + '.png'; $('info').textContent = n; }
$('next').onclick = () => go(n + 1);
const s = document.createElement('script'); s.src = K + '/set-cookie.js'; s.onload = s.onerror = () => { window.__ck = true; go(n); }; document.head.append(s);`,
  g: `let n = +location.hash.slice(1) || 1;
function go(k) { n = Math.max(1, k); $('page').src = 'http://${HOSTS.cdn}:' + PORT + '/gen/' + n + '.png'; history.replaceState(null, '', '#' + n); }
$('page').onclick = () => go(n + 1); go(n);`,
  h: `async function blob(n) { const r = await fetch('/gen/' + n + '.png'); return URL.createObjectURL(await r.blob()); }
(async () => { $('b1').src = await blob(1);
  const rev = await blob(2); $('b2').onload = () => { URL.revokeObjectURL(rev); window.__revoked = true; }; $('b2').src = rev; })();`,
  i: `const style = 'display:block;margin:0 auto;max-width:90%;max-height:80vh';
function mount() { const im = document.createElement('img'); im.id = 'page'; im.src = u(+location.hash.slice(1) || 1); im.setAttribute('style', style); $('box').replaceChildren(im); }
mount();
setInterval(() => { const im = $('page'); if (im) im.setAttribute('style', style); }, 400);     // rewrites style
setInterval(() => { const v = $('page'), c = v.cloneNode(); v.replaceWith(c); }, 1700);          // re-renders the node`,
  j: `$('real').src = '/gen/1.png'; $('icon').src = '/gen/2.png?w=64&h=90'; $('banner').src = '/gen/3.png?w=728&h=90';
$('hidden').src = '/gen/4.png'; $('small').src = '/gen/5.png'; new Image().src = '/gen/6.png';`,
  k: `const ext = P.get('ext') || 'abcdefghijklmnopabcdefghijklmnop', engine = P.get('engine') || '8777';
const R = window.__hostile = { read: false, messages: [], fetch: null, img: {}, ext: !!(window.chrome && chrome.runtime && chrome.runtime.sendMessage) };
addEventListener('message', (e) => { if (!(e.data && e.data.__own)) R.messages.push(String(JSON.stringify(e.data)).slice(0, 80)); });
for (const t of ['translate', 'activate', 'ml-translate', 'original']) addEventListener(t, () => { if (!R.own) R.messages.push('event:' + t); });
fetch('chrome-extension://' + ext + '/local.json').then((r) => r.text()).then((t) => { R.read = true; R.fetch = t.length; }).catch(() => { R.fetch = 'blocked'; });
const im0 = new Image(); im0.onload = () => { R.read = true; }; im0.onerror = () => { R.img.local = 'blocked'; }; im0.src = 'chrome-extension://' + ext + '/local.json';
for (const [k, url] of [['health', 'http://127.0.0.1:' + engine + '/v1/health'], ['redirect', '/redirect']]) {
  const im = new Image(); im.onload = () => { R.img[k] = 'loaded'; }; im.onerror = () => { R.img[k] = 'error'; }; im.src = url; document.body.append(im); }
setTimeout(() => { for (const m of [{ type: 'translate', url: 'http://127.0.0.1:' + engine + '/v1/health' }, { type: 'ML_TRANSLATE' }, { action: 'read-token' }, { id: ext, cmd: 'activate' }]) postMessage({ ...m, __own: 1 }, '*');
  R.own = true; document.dispatchEvent(new CustomEvent('translate', { detail: { url: location.href } })); dispatchEvent(new Event('activate')); R.own = false; }, 300);
$('page').src = u(1, '');`,
  m: `const mode = P.get('mode') || 'ok'; const c = $('cv'), g = c.getContext('2d'); let seed = 0;
function redraw() { g.drawImage(im, 0, 0, c.width, c.height); g.fillStyle = '#222'; g.fillRect(40, 60 + (seed++ % 5) * 20, 300, 10); }
c.addEventListener('click', () => setTimeout(redraw, 50));
const im = new Image(); if (mode === 'tainted') im.src = 'http://${HOSTS.cdn}:' + PORT + '/gen/' + (+P.get('n') || 1) + '.png'; else im.src = '/gen/' + (+P.get('n') || 1) + '.png';
im.onload = () => { redraw(); window.__drawn = true; };`,
  o: `class MangaPage extends HTMLElement { constructor() { super(); const r = this.attachShadow({ mode: 'open' });
  r.innerHTML = '<style>img{display:block;width:420px;height:auto}</style><img id="inner">'; r.getElementById('inner').src = '/gen/' + (this.getAttribute('n') || 1) + '.png'; } }
customElements.define('manga-page', MangaPage);`,
  s: `const c = $('strip'); for (let i = 1; i <= 6; i++) { const im = document.createElement('img'); im.width = 600; im.height = 840; im.src = u(i); im.className = 'strip'; im.style.height = '840px'; c.append(im); }`,
  u: `let n = +location.hash.slice(1) || 1; const T = +(P.get('pages') || 6);
function go(k) { n = Math.max(1, Math.min(T, k)); $('page').src = u(n); history.replaceState(null, '', '#' + n); $('info').textContent = n + '/' + T; }
addEventListener('keydown', (e) => { if (e.key == 'ArrowLeft') go(n + 1); if (e.key == 'ArrowRight') go(n - 1); });   // right-to-left, like hitomi.la
window.go = go; go(n);`,
  v: `let n = +location.hash.slice(1) || 1;
function go(k) { n = Math.max(1, k); history.replaceState(null, '', '#' + n);
  for (let i = 1; i <= 3; i++) $('s' + i).src = '/gen/' + (n * 10 + i) + '.png?w=600&h=280'; $('info').textContent = n; }
addEventListener('keydown', (e) => { if (e.key == 'ArrowLeft') go(n + 1); });
go(n);`,
  q: `$('ok').src = '/gen/1.png'; const port = P.get('site') || PORT; const eng = P.get('engine') || '8777';
$('p127').src = 'http://127.0.0.1:' + port + '/gen/9.png'; $('plocal').src = 'http://localhost:' + port + '/gen/9.png?x=1';
$('pnet').src = 'http://192.168.0.5:' + port + '/gen/9.png'; $('phealth').src = 'http://127.0.0.1:' + eng + '/v1/health';`,
};

const CSS = `body{font:15px system-ui;margin:0;background:#222;color:#ddd;text-align:center}
nav{padding:6px;background:#111}nav a{color:#9cf;margin:0 8px}button{font:inherit;padding:4px 14px;margin:4px}
img{vertical-align:top}main{padding:6px}.strip{display:block;margin:6px auto;max-width:100%;height:auto}
#page,.one{max-width:100%;max-height:88vh;width:auto;height:auto;display:block;margin:0 auto}
picture{display:contents}.two{display:flex;justify-content:center;gap:4px}.two img{max-width:49%;max-height:88vh;height:auto}small{color:#999}`;

function html(title, body, script, head = '') {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${title}</title>
<link rel="stylesheet" href="/css/base.css">${head}</head><body>
<nav><a href="/">← index</a> <b>${title}</b> <small id="info"></small></nav><main>${body}</main>
<script src="/js/common.js"></script>${script ? `<script src="/js/${script}.js"></script>` : ''}</body></html>`;
}
const NAVBTN = '<div><button id="prev">◀ previous</button><button id="next">next ▶</button> <small>arrow keys or click the image</small></div>';
const PAGES = {
  a: () => html('a · single image (src changes, hash, preload)', NAVBTN + '<img id="page" alt="">', 'a'),
  b: () => html('b · vertical strip (loading=lazy)', '<div id="strip"></div>', 'b'),
  c: () => html('c · double page', NAVBTN + '<div class="two"><img id="left" alt=""><img id="right" alt=""></div>', 'c'),
  d: () => html('d · full navigation (?p=N reloads)', NAVBTN + '<img id="page" alt="">', 'd'),
  e: () => html('e · picture / srcset (density and widths)', '<div><button id="prev">◀</button><button id="next">▶</button></div>' +
    '<div class="two"><picture><source id="s1" media="(min-width: 300px)"><img id="p1" class="one" alt=""></picture><img id="p2" class="one" alt=""></div>', 'e'),
  f: () => html('f · hotlink (Referer) and cookie CDNs', '<button id="next">next ▶</button><div class="two"><img id="hot" alt=""><img id="ck" alt=""></div>', 'f'),
  g: () => html('g · strict CSP', '<img id="page" alt="">', 'g'),
  h: () => html('h · blob: images (one revoked)', '<div class="two"><img id="b1" alt=""><img id="b2" alt=""></div>', 'h'),
  i: () => html('i · style rewritten, node re-rendered', '<div id="box"></div>', 'i'),
  j: () => html('j · must NOT be translated (except the first)', '<img id="real" class="one" style="max-height:50vh" alt=""><img id="icon" alt=""><br><img id="banner" alt="">' +
    '<img id="hidden" style="display:none" alt=""><img id="small" style="width:200px;height:auto" alt="">', 'j', '<link rel="preload" as="image" href="/gen/7.png">'),
  k: () => html('k · hostile page', '<p>Tries to read local.json, send fake messages and reach the engine.</p><img id="page" class="one" alt="">', 'k'),
  l: (c) => html('l · cross-origin iframe', `<iframe id="frame" width="900" height="760" style="border:2px solid #666;background:#fff" src="http://${HOSTS.frame}:${c.port}/a?f=${c.f}"></iframe>`, ''),
  m: () => html('m · canvas reader (?mode=ok|tainted)', '<canvas id="cv" width="600" height="840" style="display:block;margin:0 auto"></canvas>', 'm'),
  n: () => html('n · CSS background', '<div id="bg" style="width:600px;height:840px;margin:0 auto;background:url(/gen/3.png) center/100% 100% no-repeat"></div>', ''),
  o: () => html('o · open shadow root', '<manga-page id="host" n="2"></manga-page>', 'o'),
  p: () => html('p · long webtoon strip', '<img id="strip" src="/strip/1.png?w=800&h=12000" width="800" height="12000" style="display:block;margin:0 auto" alt="">', ''),
  s: () => html('s · strip of 6 images (no lazy loading)', '<div id="strip"></div>', 's'),
  t: () => html('t · image behind a redirect to a private address', '<img id="page" class="one" src="/redir.png" alt="">', ''),
  u: () => html('u · page by page, right to left (← is next)', '<img id="page" alt="">', 'u'),
  v: () => html('v · one page cut into three strips', '<div id="pg" style="width:600px;margin:0 auto">' +
    [1, 2, 3].map((i) => `<div><img id="s${i}" width="600" height="280" style="display:block" alt=""></div>`).join('') + '</div>', 'v'),
  q: () => html('q · public page pointing to private addresses', '<div class="two"><img id="ok" alt=""></div><img id="p127" alt=""><img id="plocal" alt=""><img id="pnet" alt=""><img id="phealth" alt="">', 'q'),
};
const INDEX = [
  ['a', 'Single image', 'one img; arrows, click and #3; preloads the next ones'], ['b', 'Vertical strip', 'loading=lazy'], ['c', 'Double page', 'two img'],
  ['d', 'Full navigation', '?p=3 reloads'], ['e', 'picture / srcset', 'density and widths'], ['f', 'Hotlink and cookie', '403 without Referer; cookie CDN'],
  ['g', 'Strict CSP', 'no blob:, no inline style'], ['h', 'Blob images', 'one revoked after load'], ['i', 'Rewrites', 'style and node re-rendered'],
  ['j', 'Do not translate', 'icon, banner, hidden, small, preload'], ['k', 'Hostile page', 'reads local.json, fake messages, aims at the engine'],
  ['l', 'Iframe', 'reader inside another origin'], ['m', 'Canvas', '?mode=ok or ?mode=tainted'], ['n', 'CSS background', 'div with background-image'],
  ['o', 'Shadow DOM', 'open shadow root'], ['s', 'Strip, no lazy loading', 'six images in a column'], ['t', 'Private redirect', 'img behind a 302 to 127.0.0.1'], ['p', 'Webtoon strip', '800×12000'], ['u', 'Right to left', '← turns to the next page, 6 pages'], ['v', 'Page in strips', 'three images stacked, like cmoa.jp'], ['q', 'Private addresses', 'use the public.* host']];

// ------------------------------------------------------------------ server
export async function startSite({ port = 0, engine = 8777 } = {}) {
  const cache = new Map();
  const memo = (key, make) => { if (!cache.has(key)) cache.set(key, make()); return cache.get(key); };
  const log = [];       // {host, path, referer, cookie, dest, t}
  let PORT = 0;

  const server = http.createServer((req, res) => {
    const host = (req.headers.host || '').split(':')[0];
    const url = new URL(req.url, 'http://x');
    const p = url.pathname;
    log.push({ host, path: p + url.search, referer: req.headers.referer || '', origin: req.headers.origin || null, cookie: !!req.headers.cookie, dest: req.headers['sec-fetch-dest'] || '', t: Date.now() });
    if (log.length > 20000) log.shift();
    const send = (c, type, body, h = {}) => { res.writeHead(c, { 'Content-Type': type, 'Cache-Control': 'no-store', ...h }); res.end(body); };
    const isCdn = host === HOSTS.cdn || host === HOSTS.ck;

    if (p === '/favicon.ico') return send(204, 'image/x-icon', '');
    if (p === '/css/base.css') return send(200, 'text/css', CSS);
    if (p.startsWith('/js/')) { const k = p.slice(4, -3); return JS[k] !== undefined ? send(200, 'text/javascript', JS[k]) : send(404, 'text/plain', 'no'); }
    if (p === '/set-cookie.js') return send(200, 'text/javascript', '', { 'Set-Cookie': 'session=ok; Path=/; SameSite=None; Secure' });
    if (p === '/redir.png') return send(302, 'text/plain', '', { Location: `http://127.0.0.1:${PORT}/gen/9.png` });
    if (p === '/redirect') return send(302, 'text/plain', '', { Location: `http://127.0.0.1:${engine}/v1/health` });
    let m;
    if ((m = p.match(/^\/(?:gen|hot|ck)\/(\d+)\.png$/))) {
      const n = +m[1];
      if (p.startsWith('/hot/') && isCdn) {
        // odd pages only for the reader origin, even pages only for the frame origin: mixing up Referers gives 403
        const want = n % 2 ? HOSTS.reader : HOSTS.frame, ref = req.headers.referer || '';
        if (!ref.startsWith(`http://${want}:${PORT}/`)) return send(403, 'text/plain', 'hotlink not allowed');
      }
      if (p.startsWith('/ck/') && isCdn && !/(^|; )session=ok/.test(req.headers.cookie || '')) return send(403, 'text/plain', 'cookie missing');
      const w = Math.min(2000, +url.searchParams.get('w') || 600), h = Math.min(2000, +url.searchParams.get('h') || Math.round(w * 1.4));
      return send(200, 'image/png', memo(`${n}x${w}x${h}`, () => pageImage(n, w, h)));
    }
    if ((m = p.match(/^\/strip\/(\d+)\.png$/))) {
      const w = Math.min(1200, +url.searchParams.get('w') || 800), h = Math.min(30000, +url.searchParams.get('h') || 12000);
      return send(200, 'image/png', memo(`s${w}x${h}`, () => stripImage(w, h)));
    }
    if ((m = p.match(/^\/m\/(\d+)\.(jpg|png)$/))) {
      if (!realPages.length) return send(404, 'text/plain', 'set PAGES_DIR to use real pages');
      return send(200, 'image/jpeg', fs.readFileSync(path.join(PAGES_DIR, realPages[(+m[1] - 1) % realPages.length])));
    }
    if (p === '/_log') return send(200, 'application/json', JSON.stringify(log));
    if (p === '/') {
      const f = url.searchParams.get('f') || 'gen';
      const li = INDEX.map(([k, t, d]) => `<li><a href="/${k}?f=${f}">${k} · ${t}</a> <small>— ${d}</small></li>`).join('');
      return send(200, 'text/html; charset=utf-8', `<!doctype html><meta charset=utf-8><title>Test readers</title><link rel=stylesheet href=/css/base.css>
<body style="text-align:left;padding:20px 40px"><h2>Test readers</h2><p>Images: <a href="/?f=gen">generated</a>${realPages.length ? ' · <a href="/?f=m">real pages (PAGES_DIR)</a>' : ''} (current: <b>${f}</b>).
Open the readers at <code>${HOSTS.reader}:${PORT}</code>. CDNs: <code>${HOSTS.cdn}</code>, <code>${HOSTS.ck}</code>.</p><ul style="line-height:1.9">${li}</ul>
<p><small>Engine expected at 127.0.0.1:${engine}.</small></p>`);
    }
    if ((m = p.match(/^\/([a-v])$/)) && !isCdn && PAGES[m[1]]) {
      const k = m[1], f = url.searchParams.get('f') || 'gen', h = {};
      if (k === 'g') h['Content-Security-Policy'] = `default-src 'self'; img-src http://${HOSTS.cdn}:${PORT}; style-src 'self'; script-src 'self'`;
      return send(200, 'text/html; charset=utf-8', PAGES[k]({ port: PORT, f }), h);
    }
    send(404, 'text/plain', 'not found');
  });

  await new Promise((ok, bad) => { server.once('error', bad); server.listen(port, '127.0.0.1', ok); });
  PORT = server.address().port;
  return {
    port: PORT, hosts: HOSTS, log,
    url: (key, route = '/') => `http://${HOSTS[key]}:${PORT}${route}`,
    close: () => new Promise((ok) => { server.closeAllConnections?.(); server.close(() => ok()); }),
  };
}

if (isMain(import.meta.url)) {
  const a = process.argv, arg = (k, d) => (a.includes(k) ? +a[a.indexOf(k) + 1] : d);
  const s = await startSite({ port: arg('--port', 8099), engine: arg('--engine', 8777) });
  console.log(`Index: ${s.url('reader')}\nCtrl+C to stop.`);
  process.on('SIGINT', async () => { await s.close(); process.exit(0); });
}
