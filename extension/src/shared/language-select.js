// The "Translate into" menu of the popup and the options page.
import { TARGETS } from './settings.js';

/** [code, name] of every output language, named in the browser's language and sorted by that name. */
export function targetNames(uiLanguage, targets = TARGETS) {
  const names = new Intl.DisplayNames([uiLanguage, 'en'], { type: 'language' });
  const title = (s) => s.charAt(0).toLocaleUpperCase(uiLanguage) + s.slice(1);
  return targets.map((code) => [code, title(names.of(code))]).sort((a, b) => a[1].localeCompare(b[1], uiLanguage));
}

export function fillTargets(select, value) {
  select.replaceChildren(...targetNames(chrome.i18n.getUILanguage()).map(([code, name]) => {
    const option = document.createElement('option');
    option.value = code;
    option.textContent = name;
    return option;
  }));
  select.value = value;
}
