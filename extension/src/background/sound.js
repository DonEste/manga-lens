// The short "done" sound of "Translate everything", played by an offscreen document (a service worker has no audio).
// Calls are serialised, so two runs finishing together neither race to create the document nor lose a sound.
const OFFSCREEN = 'offscreen.html';
let queue = Promise.resolve();

async function ensureDocument() {
  if (await chrome.offscreen.hasDocument?.()) return;
  const ready = new Promise((ok) => {
    const on = (m, s) => {
      if (s.id === chrome.runtime.id && m?.type === 'offscreen:ready') { chrome.runtime.onMessage.removeListener(on); ok(); }
    };
    chrome.runtime.onMessage.addListener(on);
    setTimeout(ok, 2000);
  });
  await chrome.offscreen.createDocument({ url: OFFSCREEN, reasons: ['AUDIO_PLAYBACK'], justification: 'Sound when every page is translated' });
  await ready;
}

/** Plays the sound once. Never throws. Chrome closes the document by itself after it has been silent for a while. */
export function playDone() {
  queue = queue.then(async () => {
    await ensureDocument();
    await chrome.runtime.sendMessage({ type: 'offscreen:play' });
  }).catch(() => {});
  return queue;
}
