// Minimal PNG encoder/decoder (8-bit RGB/RGBA/grey) on top of node:zlib.
import zlib from 'node:zlib';

const SIGNATURE = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);

function chunk(tipo, data) {
  const t = Buffer.from(tipo, 'latin1');
  const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
  const crc = Buffer.alloc(4); crc.writeUInt32BE(zlib.crc32(Buffer.concat([t, data])) >>> 0);
  return Buffer.concat([len, t, data, crc]);
}

/** rgb: Buffer w*h*3 */
export function encodePNG(w, h, rgb) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  const raw = Buffer.alloc((w * 3 + 1) * h);
  for (let y = 0; y < h; y++) {
    raw[y * (w * 3 + 1)] = 0;
    rgb.copy(raw, y * (w * 3 + 1) + 1, y * w * 3, (y + 1) * w * 3);
  }
  return Buffer.concat([SIGNATURE, chunk('IHDR', ihdr), chunk('IDAT', zlib.deflateSync(raw, { level: 3 })), chunk('IEND', Buffer.alloc(0))]);
}

/** Returns {w,h,channels,data} (unfiltered, 1-4 channels). */
export function decodePNG(buf) {
  if (!buf.subarray(0, 8).equals(SIGNATURE)) throw new Error('not a PNG');
  let p = 8, w = 0, h = 0, colorType = 0; const idat = [];
  while (p < buf.length) {
    const len = buf.readUInt32BE(p), t = buf.toString('latin1', p + 4, p + 8), d = buf.subarray(p + 8, p + 8 + len);
    if (t === 'IHDR') { w = d.readUInt32BE(0); h = d.readUInt32BE(4); colorType = d[9]; if (d[8] !== 8 || d[12] !== 0) throw new Error('unsupported PNG'); }
    else if (t === 'IDAT') idat.push(d);
    p += 12 + len;
  }
  const channels = { 0: 1, 2: 3, 4: 2, 6: 4 }[colorType];
  if (!channels) throw new Error('unsupported PNG colour type');
  const raw = zlib.inflateSync(Buffer.concat(idat));
  const stride = w * channels, out = Buffer.alloc(stride * h);
  for (let y = 0; y < h; y++) {
    const f = raw[y * (stride + 1)], src = y * (stride + 1) + 1, dst = y * stride;
    for (let i = 0; i < stride; i++) {
      const x = raw[src + i];
      const a = i >= channels ? out[dst + i - channels] : 0;
      const b = y > 0 ? out[dst - stride + i] : 0;
      const c = (i >= channels && y > 0) ? out[dst - stride + i - channels] : 0;
      let v;
      if (f === 0) v = x; else if (f === 1) v = x + a; else if (f === 2) v = x + b; else if (f === 3) v = x + ((a + b) >> 1);
      else { const pa = Math.abs(b - c), pb = Math.abs(a - c), pc = Math.abs(a + b - 2 * c); v = x + (pa <= pb && pa <= pc ? a : pb <= pc ? b : c); }
      out[dst + i] = v & 255;
    }
  }
  return { w, h, channels, data: out };
}

export function pixel(img, x, y) {
  if (x < 0 || y < 0 || x >= img.w || y >= img.h) return null;
  const o = (y * img.w + x) * img.channels;
  return img.channels >= 3 ? [img.data[o], img.data[o + 1], img.data[o + 2]] : [img.data[o], img.data[o], img.data[o]];
}

/** Unique centre colour of page n (tells pages apart). */
export function pageColor(n) { return [(n * 97) % 200, (n * 57 + 40) % 200, (n * 31 + 90) % 200]; }

/** Test image: light grey background, a centre box with a per-page colour and n stripes. No red on the border. */
export function pageImage(n, w = 600, h = 840) {
  const rgb = Buffer.alloc(w * h * 3, 235);
  const [r, g, b] = pageColor(n);
  const x0 = Math.floor(w * 0.25), x1 = Math.floor(w * 0.75), y0 = Math.floor(h * 0.25), y1 = Math.floor(h * 0.75);
  for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) { const o = (y * w + x) * 3; rgb[o] = r; rgb[o + 1] = g; rgb[o + 2] = b; }
  // dark stripes near the top (per-page pattern), away from the border and the centre
  for (let k = 0; k < (n % 7) + 1; k++) for (let y = 30 + k * 12; y < 36 + k * 12 && y < h; y++) for (let x = 30; x < w - 30; x++) { const o = (y * w + x) * 3; rgb[o] = rgb[o + 1] = rgb[o + 2] = 60; }
  return encodePNG(w, h, rgb);
}

/** Tall strip (webtoon): every row has a colour that depends only on y, so seams or shifts are detectable. b = 100. */
export const stripRow = (y) => [y % 251, Math.floor(y / 251) % 256, 100];
export function stripImage(w, h) {
  const rgb = Buffer.alloc(w * h * 3);
  for (let y = 0; y < h; y++) {
    const [r, g, b] = stripRow(y);
    for (let x = 0; x < w; x++) { const o = (y * w + x) * 3; rgb[o] = r; rgb[o + 1] = g; rgb[o + 2] = b; }
  }
  return encodePNG(w, h, rgb);
}
