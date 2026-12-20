import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
/** Is this module the entry script? (compares real paths, so links and drive aliases do not matter) */
export function isMain(metaUrl) {
  try { return !!process.argv[1] && fs.realpathSync(fileURLToPath(metaUrl)) === fs.realpathSync(process.argv[1]); } catch { return false; }
}
