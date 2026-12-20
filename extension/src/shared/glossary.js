// Glossary validation (the engine stores {"terms": {source: target}}).
export const MAX_TERMS = 500;
export const MAX_SOURCE = 40;
export const MAX_TARGET = 60;

/**
 * Validates a list of [source, target] rows from the editor.
 * @returns {{ok:true, terms:Object<string,string>}|{ok:false, row:number, error:'empty'|'long'|'duplicate'|'tooMany'}}
 */
export function validateRows(rows) {
  if (rows.length > MAX_TERMS) return { ok: false, row: MAX_TERMS, error: 'tooMany' };
  const terms = Object.create(null);
  for (let i = 0; i < rows.length; i++) {
    const source = String(rows[i][0] ?? '').trim();
    const target = String(rows[i][1] ?? '').trim();
    if (!source || !target) return { ok: false, row: i, error: 'empty' };
    if (source.length > MAX_SOURCE || target.length > MAX_TARGET) return { ok: false, row: i, error: 'long' };
    if (source in terms) return { ok: false, row: i, error: 'duplicate' };
    terms[source] = target;
  }
  return { ok: true, terms: { ...terms } };
}

/** Rows for the editor from an engine response; ignores malformed entries. */
export function rowsFromResponse(json) {
  const t = json && typeof json.terms === 'object' && json.terms ? json.terms : {};
  return Object.entries(t).filter(([k, v]) => typeof k === 'string' && typeof v === 'string').slice(0, MAX_TERMS);
}
