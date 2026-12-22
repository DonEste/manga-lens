// Combines the status that each frame of a tab reports.
export function aggregate(frames) {
  const r = { translated: 0, working: 0, errors: 0, waiting: 0, missingHosts: [], tainted: false, message: '', batch: null };
  const hosts = new Set();
  for (const f of frames) {
    r.translated += f.translated | 0;
    r.working += f.working | 0;
    r.errors += f.errors | 0;
    r.waiting += f.waiting | 0;
    r.tainted ||= !!f.tainted;
    r.message ||= typeof f.message === 'string' ? f.message : '';
    for (const h of f.missingHosts || []) hosts.add(h);
    if (f.batch && (!r.batch || f.batch.running)) r.batch = f.batch;     // "translate everything" runs in the top frame
  }
  r.missingHosts = [...hosts];
  return r;
}

/** The batch progress a content script reports, reduced to known fields with valid values. */
export function cleanBatch(b) {
  if (!b || typeof b !== 'object') return null;
  const n = (v) => (Number.isInteger(v) && v >= 0 ? Math.min(v, 100000) : 0);
  return { running: b.running === true, mode: b.mode === 'scroll' ? 'scroll' : 'paged', pages: n(b.pages), total: n(b.total), errors: n(b.errors) };
}
