// Error with a stable code and a short, user-facing message (already localised where it is created).
export class AppError extends Error {
  /**
   * @param {string} code
   * @param {string} message
   * @param {{wait?: boolean, pattern?: string}} [extra]
   *   wait: the engine is not available right now, retry on its own.
   *   pattern: host permission that is missing.
   */
  constructor(code, message, extra = {}) {
    super(message);
    this.code = code;
    this.wait = !!extra.wait;
    this.pattern = extra.pattern;
  }
}

export const isAbort = (e) => e?.name === 'AbortError';

/** Localised text from `_locales`, with a fallback so tests can run outside Chrome. */
export function t(key, subs) {
  try {
    return globalThis.chrome?.i18n?.getMessage(key, subs) || key;
  } catch {
    return key;
  }
}
