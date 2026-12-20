// Binary <-> base64 in chunks (no String.fromCharCode.apply overflow). Extension messages are JSON.
const STEP = 0x8000;

/** Bytes per message: multiple of 3, about 1 MB once encoded (the limit is 64 MB). */
export const CHUNK = 768 * 1024;

export function toBase64(u8) {
  let s = '';
  for (let i = 0; i < u8.length; i += STEP) s += String.fromCharCode.apply(null, u8.subarray(i, i + STEP));
  return btoa(s);
}

export function fromBase64(b64) {
  const s = atob(b64);
  const u8 = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) u8[i] = s.charCodeAt(i);
  return u8;
}

/** Yields the blob as base64 strings, one chunk at a time. */
export async function* blobChunks(blob) {
  for (let i = 0; i < blob.size; i += CHUNK) {
    yield toBase64(new Uint8Array(await blob.slice(i, i + CHUNK).arrayBuffer()));
  }
}
