// Wiring of the content scripts. They are classic scripts (no bundler, no ES modules) that share one namespace,
// `globalThis.__mangaLens`, inside the extension's isolated world. This file is loaded FIRST and gives every other
// file three helpers, so that a wrong load order or a missing dependency fails loudly and says what to fix:
//
//   provide(file, {Name: value})   publishes the public names of a file
//   use(file, 'A', 'B')            returns {A, B}; throws if one of them has not been provided yet
//   requireDeps(owner, deps, [..]) used by constructors: throws if a collaborator was not passed in
//
// The one list of content scripts (and their order) lives in background/content-files.js.
(function (root) {
  'use strict';
  // Our own property only: an element with id="__mangaLens" in the page would otherwise be found by named access on
  // window, and the page could break the extension on itself. A namespace from an earlier injection carries the mark.
  const MARK = Symbol.for('manga-lens.namespace');
  let ML = Object.hasOwn(root, '__mangaLens') ? root.__mangaLens : null;
  if (!ML || typeof ML !== 'object' || ML[MARK] !== true) {
    ML = { [MARK]: true };
    Object.defineProperty(root, '__mangaLens', { value: ML, writable: true, configurable: true, enumerable: false });
  }

  function provide(file, exports) {
    for (const [name, value] of Object.entries(exports)) ML[name] = value;
  }

  function use(file, ...names) {
    const missing = names.filter((n) => ML[n] === undefined);
    if (missing.length) {
      throw new Error(`manga-lens: ${file} needs ${missing.join(', ')}, which is not loaded yet. Check the order in background/content-files.js.`);
    }
    return Object.fromEntries(names.map((n) => [n, ML[n]]));
  }

  function requireDeps(owner, deps, names) {
    const missing = names.filter((n) => deps?.[n] === undefined || deps[n] === null);
    if (missing.length) throw new TypeError(`manga-lens: ${owner} is missing ${missing.join(', ')}. Pass it in where it is created (content/main.js).`);
    return deps;
  }

  Object.assign(ML, { provide, use, requireDeps });
})(globalThis);
