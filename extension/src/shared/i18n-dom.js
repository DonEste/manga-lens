// Fills data-i18n (text) and data-i18n-attr (attributes, as attr:key) from chrome.i18n, via textContent only.
//
// Chrome keeps the messages it read when the extension was loaded. When its files are updated on disk (git pull, a new
// release unpacked over the old one) the popup already runs the new code but chrome.i18n still has the old messages, and
// new keys come back empty. loadMessages() reads them from the extension's own files, so a raw key is never shown.
let own = {};

/** The locale folder of this extension that serves a Chrome UI language such as "es_419". */
export const localeOf = (ui, available = ['en', 'es']) => available.find((l) => l === String(ui).split(/[-_]/)[0]) ?? 'en';

/** Loads the messages on disk. Resolves to true when the files are newer than the loaded extension: it needs a reload. */
export async function loadMessages(read = async (path) => (await fetch(chrome.runtime.getURL(path), { cache: 'no-store' })).json()) {
  try {
    own = await read(`_locales/${localeOf(chrome.i18n.getUILanguage())}/messages.json`);
    const { version } = await read('manifest.json');
    return version !== chrome.runtime.getManifest().version
      || Object.entries(own).some(([key, m]) => m.message && !chrome.i18n.getMessage(key));
  } catch {
    return false;
  }
}

const lookup = (key, subs = []) => chrome.i18n.getMessage(key, subs)
  || (own[key]?.message ?? '').replace(/\$(\d)/g, (_, n) => subs[n - 1] ?? '');

export function localizePage(root = document) {
  for (const el of root.querySelectorAll('[data-i18n]')) el.textContent = lookup(el.dataset.i18n) || el.textContent;
  for (const el of root.querySelectorAll('[data-i18n-attr]')) {
    const [attr, key] = el.dataset.i18nAttr.split(':');
    el.setAttribute(attr, lookup(key));
  }
  document.documentElement.lang = chrome.i18n.getUILanguage().split('-')[0];
  document.title = chrome.i18n.getMessage('extName');
}

export const msg = (key, ...subs) => lookup(key, subs.map(String)) || key;

/** Sets the text only when it changed: assistive technology re-announces a live region every time its text node is replaced. */
export function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}
