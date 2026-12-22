// Every page image is decoded here, by Chrome's image decoder, and sent to the engine as a fresh PNG. The engine then
// parses only PNG files that Chrome wrote, never JPEG/WebP/AVIF bytes chosen by a web page (docs/ARCHITECTURE.md).
import { AppError, t } from '../shared/errors.js';

export const MAX_PIXELS = 60_000_000;        // the engine's limit too

/**
 * @param {Blob} blob  the image as downloaded, captured or read by the page
 * @param {object} [o]  replaceable in tests
 * @returns {Promise<Blob>} image/png with the same pixels (EXIF orientation applied, as the browser shows it)
 */
export async function toPng(blob, {
  decode = (b) => createImageBitmap(b, { colorSpaceConversion: 'none', premultiplyAlpha: 'none' }),
  canvas = (w, h) => new OffscreenCanvas(w, h),
} = {}) {
  let bitmap;
  try { bitmap = await decode(blob); } catch { throw new AppError('format', t('errFormat')); }
  try {
    if (!(bitmap.width > 0 && bitmap.height > 0)) throw new AppError('format', t('errFormat'));
    if (bitmap.width * bitmap.height > MAX_PIXELS) throw new AppError('tooBig', t('errTooBig'));
    const c = canvas(bitmap.width, bitmap.height);
    c.getContext('2d').drawImage(bitmap, 0, 0);
    return await c.convertToBlob({ type: 'image/png' });
  } finally {
    bitmap.close?.();
  }
}
