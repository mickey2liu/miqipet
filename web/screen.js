// One live firmware screen on a <canvas>: the real sketch as WebAssembly (clawd.js, built by
// tools/build.py). The pet window and the settings preview each run their own.
//
// clawd.js is a main module: usePackage(url) loads a style package's theme.wasm (a side module,
// tools/package.py) into it and switches to its theme. The caller checks the package (signature,
// api) before it hands over the address.
import Clawd from './clawd.js';

const W = 240, H = 240;
// What a side module imports that Emscripten's loader provides itself, not the main module's exports
const LOADER = new Set(['memory', '__indirect_function_table', '__stack_pointer', '__memory_base', '__table_base']);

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

export async function createScreen(canvas) {
  // Emscripten puts clawd.js's folder in front of a library's name; the packages' blob: URLs are
  // absolute and must stay as they are
  const m = await Clawd({ locateFile: (path, dir) => new URL(path, dir).href });
  const ctx = canvas.getContext('2d');
  const img = ctx.createImageData(W, H);
  const px = new Uint32Array(img.data.buffer);
  m._clawd_begin();
  const t0 = performance.now();
  let alert = 0;
  let running = true;
  let paused = false;
  let ticking = false;
  let onPackage = false;     // the theme drawing now came from a package
  let choice = 0;            // counts theme() and usePackage(): a slow load must not undo a later choice
  const packages = new Map();   // URL -> Promise of the package's Theme*: each loads once per page
  const screen = {};

  // The clock is real time: when the window was hidden and frames stopped, the firmware's timers
  // (Done back to Idle, sleeping, expiry) jump ahead on the next frame, as on the device.
  function frame() {
    if (m._clawd_step(Math.floor(performance.now() - t0))) {
      const at = m._clawd_frame() >> 1;
      const src = m.HEAPU16.subarray(at, at + W * H);  // HEAPU16 is re-read: memory may have grown
      for (let i = 0; i < src.length; i++) px[i] = LUT[src[i]];
      ctx.putImageData(img, 0, 0);
    }
    alert = m._clawd_alert();
  }

  // A package's drawing that throws (a trap: a bug in the package) must not stop the pet: back to
  // the classic style, and tell whoever listens
  function tick() {
    if (!running || paused) {
      ticking = false;
      return;
    }
    ticking = true;
    requestAnimationFrame(tick);
    const sp = m.stackSave();
    try {
      frame();
    } catch (err) {
      m.stackRestore(sp);   // the throw skipped the epilogues of the frames it left
      if (!onPackage) throw err;
      onPackage = false;
      m._clawd_theme(1);
      console.error('clawd: the style package failed, back to the classic style', err);
      if (typeof screen.onPackageError === 'function') screen.onPackageError(err);
    }
  }
  ticking = true;
  requestAnimationFrame(tick);

  // The Theme* of the package at url. The file is checked before Emscripten sees it: a symbol the
  // main module lacks would stay undefined in Emscripten's global symbol table and fail every later
  // load too. Then it is loaded from those same bytes, through a blob: URL; that name is new each
  // time, so a load that failed (it stays in Emscripten's table of libraries) does not block a retry.
  async function loadPackage(url) {
    const res = await fetch(new URL(url, document.baseURI));
    if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
    const bytes = await res.arrayBuffer();
    let mod;
    try {
      mod = await WebAssembly.compile(bytes);
    } catch (err) {
      throw new Error(`${url} 不是 WebAssembly：${err.message}`);
    }
    // The main module exports the style interface as Module._<symbol> (tools/style-api.txt)
    const missing = WebAssembly.Module.imports(mod).map(i => i.name).filter(n => !LOADER.has(n) && !(`_${n}` in m));
    if (missing.length) {
      throw new Error(`${url} 用了主模块没有的符号（包比这版 app 新？）：${missing.slice(0, 5).join(', ')}`
        + (missing.length > 5 ? ` 等 ${missing.length} 个` : ''));
    }
    const blob = URL.createObjectURL(new Blob([bytes], { type: 'application/wasm' }));
    const scope = {};
    try {
      await m.loadDynamicLibrary(blob, { loadAsync: true, global: false }, scope);
    } finally {
      URL.revokeObjectURL(blob);
    }
    if (typeof scope.clawd_package_theme !== 'function') throw new Error(`${url} 不是样式包：没有 clawd_package_theme()`);
    const theme = scope.clawd_package_theme();
    if (!theme) throw new Error(`${url} 的 clawd_package_theme() 返回空`);
    // How many agents its SKINS has; a package built before clawd_package_skins() existed has 7
    const skins = typeof scope.clawd_package_skins === 'function' ? scope.clawd_package_skins() : 7;
    return { theme, skins };
  }

  return Object.assign(screen, {
    feed(line) { m.ccall('clawd_feed', null, ['string'], [line]); },
    // Where the squad looks: -1, 0 or 1 on each axis, y down; (0, 0) is straight ahead
    gaze(x, y) { m._clawd_gaze(x, y); },
    // The session id drawn under screen pixel (x, y) in the frame on screen, or null
    hit(x, y) { return m.ccall('clawd_hit', 'string', ['number', 'number'], [x, y]) || null; },
    theme(id) {
      choice++;
      onPackage = false;
      m._clawd_theme(id);
    },
    // Loads theme.wasm at url (relative to the page, or a one-time address the
    // host serves the theme at) and switches to it, without the
    // on-screen notice. id names the package ("<key>@<version>"): a package loads once per page, so
    // the same id again reuses it and leaves url unused (a one-time address differs on every call).
    // Resolves true once it is the theme, false when a later theme() or usePackage() came first
    // (nothing changed). Rejects when it can't load (the screen keeps the style it had) or its theme
    // fails to start (the screen goes to the classic style). Should the package fail while drawing
    // later, the screen goes back to the classic style and calls screen.onPackageError(err), if set.
    usePackage(url, id = url) {
      const mine = ++choice;
      let theme = packages.get(id);
      if (!theme) {
        theme = loadPackage(url);
        packages.set(id, theme);
        theme.catch(() => packages.delete(id));   // the next call tries again
      }
      return theme.then(({ theme: ptr, skins }) => {
        if (mine !== choice) return false;
        const sp = m.stackSave();
        try {
          m._clawd_use(ptr, skins);   // runs the theme's enter hook, if it has one
        } catch (err) {
          m.stackRestore(sp);
          onPackage = false;
          m._clawd_theme(1);
          throw err;
        }
        onPackage = true;
        return true;
      });
    },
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
  });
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
    if (stopped) return;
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
