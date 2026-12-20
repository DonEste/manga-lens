// Combines the status that each frame of a tab reports.
export function aggregate(frames) {
  const r = { translated: 0, working: 0, errors: 0, waiting: 0, missingHosts: [], tainted: false, message: '' };
  const hosts = new Set();
  for (const f of frames) {
    r.translated += f.translated | 0;
    r.working += f.working | 0;
    r.errors += f.errors | 0;
    r.waiting += f.waiting | 0;
    r.tainted ||= !!f.tainted;
    r.message ||= typeof f.message === 'string' ? f.message : '';
    for (const h of f.missingHosts || []) hosts.add(h);
  }
  r.missingHosts = [...hosts];
  return r;
}
