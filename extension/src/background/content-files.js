// THE list of content scripts, in load order. They are classic scripts that share one namespace in the isolated world
// of the extension (see content/wiring.js), so a file can only use what the files before it have provided: a wrong
// order or a missing file stops the page with an error that names the file and what it lacks.
//
// To add a kind of page element: create content/kinds/<name>.js (interface in content/kinds/registry.js) and list it
// below, after the files it uses and before content/sources.js.
export const CONTENT_FILES = [
  'content/wiring.js',
  // pure logic and small helpers
  'content/page-settings.js', 'content/urls.js', 'content/viewport.js', 'content/image-io.js', 'content/site-tweaks.js',
  'content/lru-cache.js', 'content/reading-order.js', 'content/tiles.js', 'content/tall-plan.js', 'content/prefetch-plan.js',
  'content/stitch-plan.js', 'content/batch-plan.js',
  'content/scheduler.js', 'content/idle-queue.js', 'content/bus.js',
  // presentation
  'content/present/frame-batch.js', 'content/present/layout-watch.js', 'content/present/layer.js', 'content/present/overlay-view.js',
  'content/present/painters.js', 'content/present/sibling-view.js', 'content/present/tall-progress.js',
  // kinds of page elements: the registry, then one file per kind (the first that matches an element wins)
  'content/kinds/registry.js', 'content/kinds/env.js', 'content/kinds/image.js', 'content/kinds/tiled.js', 'content/kinds/canvas.js', 'content/kinds/background.js',
  // observing the page, running jobs, deciding
  'content/sources.js', 'content/tall-strip.js', 'content/page-runner.js', 'content/jobs.js', 'content/targets.js',
  'content/prefetcher.js', 'content/status.js', 'content/snapshot.js', 'content/translator.js', 'content/batch.js',
  'content/main.js',
];
