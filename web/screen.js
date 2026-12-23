// One live firmware screen on a <canvas>: the real sketch as WebAssembly (clawd.js, built by
// tools/build.py). The pet window and the settings preview each run their own.
import Clawd from './clawd.js';

const W = 240, H = 240;
const PAUSED_STEP_EVERY = 64;   // lines a paused screen takes before one step reads them all

// RGB565 to the canvas's RGBA, as one little-endian word per pixel
const LUT = new Uint32Array(65536);
for (let c = 0; c < 65536; c++) {
  const r = (c >> 11) & 31, g = (c >> 5) & 63, b = c & 31;
  LUT[c] = 0xff000000 | (((b << 3) | (b >> 2)) << 16) | (((g << 2) | (g >> 4)) << 8) | ((r << 3) | (r >> 2));
}

export function rgb565ToCss(c) {
  const r = (c >> 11) & 31, g = (c >> 5) & 63, b = c & 31;
  return `rgb(${(r << 3) | (r >> 2)}, ${(g << 2) | (g >> 4)}, ${(b << 3) | (b >> 2)})`;
}

// A line as the screen takes it: without "x", the pages' own details of a session (working folder,
// terminal…). The screen does not read it, and with it a line can pass the screen's line limit
// (LINE_MAX in miqipet.ino), where the whole line is lost.
function forScreen(line) {
  if (!line.includes('"x"')) return line;
  try {
    const obj = JSON.parse(line);
    if (!obj || typeof obj !== 'object' || !('x' in obj)) return line;
    delete obj.x;
    return JSON.stringify(obj);
  } catch { return line; }
}

export async function createScreen(canvas) {
  const m = await Clawd();
  const ctx = canvas.getContext('2d');
  const img = ctx.createImageData(W, H);
  const px = new Uint32Array(img.data.buffer);
  m._clawd_begin();
  const t0 = performance.now();
  let alert = 0;
  let running = true;
  let paused = false;
  let ticking = false;
  let unread = 0;   // lines fed while paused: nothing steps the sketch then, so its input only grows

  // The clock is real time: when the window was hidden and frames stopped, the firmware's timers
  // (Done back to Idle, sleeping, expiry) jump ahead on the next frame.
  function frame() {
    if (m._clawd_step(Math.floor(performance.now() - t0))) {
      const at = m._clawd_frame() >> 1;
      const src = m.HEAPU16.subarray(at, at + W * H);  // HEAPU16 is re-read: memory may have grown
      for (let i = 0; i < src.length; i++) px[i] = LUT[src[i]];
      ctx.putImageData(img, 0, 0);
    }
    alert = m._clawd_alert();
  }

  function tick() {
    if (!running || paused) {
      ticking = false;
      return;
    }
    ticking = true;
    requestAnimationFrame(tick);
    frame();
  }
  ticking = true;
  requestAnimationFrame(tick);

  return {
    feed(line) {
      if (!running) return;   // stopped for good: nothing would ever read it
      m.ccall('clawd_feed', null, ['string'], [forScreen(line)]);
      // A paused page (hidden pet, deck off screen) still follows every session: one step reads
      // everything waiting; its frame is not put on the canvas
      if (paused && ++unread >= PAUSED_STEP_EVERY) {
        unread = 0;
        m._clawd_step(Math.floor(performance.now() - t0));
      }
    },
    // Where the squad looks: -1, 0 or 1 on each axis, y down; (0, 0) is straight ahead
    gaze(x, y) { m._clawd_gaze(x, y); },
    // The session id drawn under screen pixel (x, y) in the frame on screen, or null
    hit(x, y) { return m.ccall('clawd_hit', 'string', ['number', 'number'], [x, y]) || null; },
    theme(id) { m._clawd_theme(id); },
    // null, or {mood: 'waiting' | 'error', color: CSS colour of the theme's state}
    alert() {
      if (!alert) return null;
      return { mood: (alert >>> 16) === 5 ? 'error' : 'waiting', color: rgb565ToCss(alert & 0xffff) };
    },
    pause() { paused = true; },
    resume() {
      if (!running || !paused) return;
      paused = false;
      if (!ticking) {
        ticking = true;
        requestAnimationFrame(tick);
      }
    },
    stop() { running = false; },
    get stopped() { return !running; },
  };
}

// Plays an NDJSON scene ({"t":ms,"send":{...}}) over and over. Each round ends its sessions so
// the next starts from an empty screen, like a fresh demo.
export async function playScene(screen, url, { loopMs } = {}) {
  const text = await (await fetch(url)).text();
  const events = [];
  let meta = {};
  for (const raw of text.split('\n')) {
    if (!raw.trim()) continue;
    const e = JSON.parse(raw);
    if (typeof e.t !== 'number') { meta = { ...meta, ...e }; continue; }
    if (e.send) events.push({ t: e.t, line: JSON.stringify(e.send), session: e.send.session });
  }
  events.sort((a, b) => a.t - b.t);
  const period = loopMs || meta.loop_ms || (events.length ? events[events.length - 1].t + 4000 : 4000);
  const sessions = [...new Set(events.map(e => e.session).filter(Boolean))];
  let start = performance.now(), next = 0, stopped = false;
  function pump() {
    if (stopped || screen.stopped) return;   // the page closed the screen (onboarding)
    const now = performance.now() - start;
    while (next < events.length && events[next].t <= now) screen.feed(events[next++].line);
    if (now >= period) {
      for (const s of sessions) screen.feed(JSON.stringify({ state: 'idle', session: s, end: true }));
      start = performance.now();
      next = 0;
    }
    setTimeout(pump, 50);
  }
  pump();
  return { stop() { stopped = true; } };
}
