import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', 'src');
export const load = (rel) => import(pathToFileURL(path.join(SRC, rel)).href);

/**
 * Runs content scripts (classic scripts that share globalThis.__mangaLens) in a fake global and returns that namespace.
 * By default: the files of background/content-files.js in order, except main.js (which starts the extension).
 * `stubs` are extra globals the scripts may use when their code runs (innerWidth, chrome, fetch, ...).
 */
export async function loadContent({ files, stubs = {} } = {}) {
  const list = files ?? (await load('background/content-files.js')).CONTENT_FILES.filter((f) => f !== 'content/main.js');
  const root = {};
  const names = Object.keys(stubs);
  for (const file of list) {
    const source = fs.readFileSync(path.join(SRC, file), 'utf8');
    new Function('globalThis', 'self', ...names, source)(root, root, ...names.map((n) => stubs[n]));
  }
  return root.__mangaLens;
}
