// Offscreen document (reason AUDIO_PLAYBACK): plays the short "done" sound of "Translate everything".
// It stays open between sounds; Chrome closes an AUDIO_PLAYBACK document by itself after some silence.
// The sound is synthesised (no audio file): a low thump whose pitch falls, like a soft drum.
import { thumpEnvelope } from './shared/sound.js';

async function play() {
  const ctx = new AudioContext();
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  const { start, end, from, to, peak, length } = thumpEnvelope(ctx.currentTime);
  osc.type = 'sine';
  osc.frequency.setValueAtTime(from, start);
  osc.frequency.exponentialRampToValueAtTime(to, end);
  gain.gain.setValueAtTime(0.0001, start);
  gain.gain.exponentialRampToValueAtTime(peak, start + 0.01);
  gain.gain.exponentialRampToValueAtTime(0.0001, end);
  osc.connect(gain).connect(ctx.destination);
  osc.start(start);
  osc.stop(end + 0.05);
  await new Promise((ok) => setTimeout(ok, length * 1000 + 300));
  await ctx.close();
}

chrome.runtime.onMessage.addListener((m, sender) => {
  if (sender.id !== chrome.runtime.id || m?.type !== 'offscreen:play') return;
  play().catch(() => {});
});
chrome.runtime.sendMessage({ type: 'offscreen:ready' }).catch(() => {});
