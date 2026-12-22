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
