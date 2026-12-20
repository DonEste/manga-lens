// Fills data-i18n (text) and data-i18n-attr (attributes, as attr:key) from chrome.i18n, via textContent only.
export function localizePage(root = document) {
  for (const el of root.querySelectorAll('[data-i18n]')) el.textContent = chrome.i18n.getMessage(el.dataset.i18n) || el.textContent;
  for (const el of root.querySelectorAll('[data-i18n-attr]')) {
    const [attr, key] = el.dataset.i18nAttr.split(':');
    el.setAttribute(attr, chrome.i18n.getMessage(key) || '');
  }
  document.documentElement.lang = chrome.i18n.getUILanguage().split('-')[0];
  document.title = chrome.i18n.getMessage('extName');
}

export const msg = (key, ...subs) => chrome.i18n.getMessage(key, subs.map(String)) || key;

/** Sets the text only when it changed: assistive technology re-announces a live region every time its text node is replaced. */
export function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}
