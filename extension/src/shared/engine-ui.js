// What the popup's engine controls show, from the native host's state. Pure, so it is unit-tested.

/**
 * @param {null|{running:boolean, status:string, profile:string|null}} state  host state, null when there is no host
 * @param {string} picked  translator chosen in the list
 * @returns {{controls:boolean, start?:string|null, stop?:boolean}}  start: i18n key of the start button, null = hidden
 */
export function engineButtons(state, picked) {
  if (!state) return { controls: false };
  const on = state.running || state.status === 'starting';
  return {
    controls: true,
    start: !on ? 'btnEngineStart' : (state.profile !== picked ? 'btnEngineRestart' : null),
    stop: on,
  };
}

/** Translator to preselect: the running one, then the last one started, then the better one, when downloaded. */
export function preferredProfile(state) {
  const installed = (n) => state.profiles.some((p) => p.name === n && p.installed);
  return [state.running ? state.profile : null, state.chosen, 'quality', 'fast'].find((n) => n && installed(n)) ?? null;
}

/**
 * The "Translate everything" button and its line of progress.
 * @param {boolean} active  translation is on in this tab
 * @param {null|{running:boolean, mode:string, pages:number, total:number, errors:number}} batch
 * @returns {{button:string|null, text:string|null, args:Array}}  i18n keys (null = hidden) and the text's arguments
 */
export function batchView(active, batch) {
  if (!active) return { button: null, text: null, args: [] };
  if (batch?.running) {
    return batch.mode === 'scroll'
      ? { button: 'btnBatchStop', text: 'batchScroll', args: [batch.pages, batch.total] }
      : { button: 'btnBatchStop', text: 'batchPaged', args: [batch.pages] };
  }
  if (batch && batch.pages > 0) return { button: 'btnBatch', text: batch.errors ? 'batchDoneErrors' : 'batchDone', args: [batch.pages, batch.errors] };
  return { button: 'btnBatch', text: null, args: [] };
}
