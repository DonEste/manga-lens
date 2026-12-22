// Timing of the "done" sound (offscreen.js). Pure numbers, kept apart so they are tested.
export const THUMP = Object.freeze({ from: 150, to: 45, peak: 0.6, length: 0.45 });

/** Envelope of one thump starting at `t0` (AudioContext seconds). */
export function thumpEnvelope(t0, s = THUMP) {
  return { start: t0, end: t0 + s.length, from: s.from, to: s.to, peak: s.peak, length: s.length };
}
