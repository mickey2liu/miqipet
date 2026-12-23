// The desktop pet. app.py pushes the daemon's lines in with window.clawd.feed(); opened in a
// plain browser (no pywebview) it plays the demo scene instead.
import { createScreen, playScene } from './screen.js';

const card = document.getElementById('card');
// Windows: no transparent margin and no shadow, the window is the frame (app.py's MARGIN is 0 there).
// Linux without a compositing window manager too: app.py opens pet.html?flat
if (/Windows/.test(navigator.userAgent) || /[?&]flat\b/.test(location.search)) document.documentElement.classList.add('win');
const screen = await createScreen(document.getElementById('screen'));

// The pet's style is the app's preference: a cfg line (the screen's own settings) is not for it
let mode = { theme: 1, flash: true };
let demo = null;

// A style is a built-in theme id: web/clawd.js carries all of them
let applied = null;

function applyStyle(theme) {
  if (theme === applied) return;
  applied = theme;
  screen.theme(theme);
}

// What the banner says about a session: the page keeps its own table from the lines it feeds the
// firmware (app.py keeps the same for the menu and the notifications). "x" is hook.py's desktop
// fields (working directory, terminal), only ever read by the app when a creature is clicked.
const sessions = new Map();
const STATE_TEXT = { idle: tr('待命'), thinking: tr('思考中'), working: tr('干活中'), waiting: tr('等你批准'), done: tr('完成'),
  error: tr('出错了'), sleeping: tr('睡着了') };

function remember(obj) {
  const id = String(obj.session || 'default');
  if (obj.end) { sessions.delete(id); return; }
  const s = sessions.get(id) || { id, followers: new Map() };
  s.at = Date.now();
  if (obj.name) s.name = obj.name;
  if (obj.title) s.title = obj.title;
  if (obj.src) s.src = obj.src;
  if (obj.agent) {
    if (obj.gone) s.followers.delete(obj.agent);
    else s.followers.set(obj.agent, obj.state);
  } else {
    if (obj.state !== s.state) { s.state = obj.state; s.since = Date.now(); }
    if (obj.tool !== undefined) s.tool = obj.tool;
    if (obj.x) {
      s.x = obj.x;
      // Context length (tokens) and output speed (tokens a second) of the latest reply, when hook.py
      // could read them from the transcript; a line without them keeps the last ones
      if (Number.isFinite(obj.x.ctx) && obj.x.ctx > 0) s.ctx = obj.x.ctx;
      if (Number.isFinite(obj.x.tps) && obj.x.tps > 0) s.tps = obj.x.tps;
    }
  }
  sessions.set(id, s);
}

// Quiet for 30 minutes: gone, like the firmware's SESSION_EXPIRE_MS (and app.py's SESSION_EXPIRE_S). A
// session that never sends `end` (a killed terminal) would otherwise stay in this table for good
const SESSION_EXPIRE_MS = 30 * 60 * 1000;
setInterval(() => {
  const now = Date.now();
  for (const [id, s] of sessions) if (now - s.at > SESSION_EXPIRE_MS) sessions.delete(id);
}, 60 * 1000);

function elapsed(ms) {
  const s = Math.floor(ms / 1000);
  if (s < 60) return tr('{0} 秒', s);
  if (s < 3600) return tr('{0} 分钟', Math.floor(s / 60));
  return tr('{0} 小时 {1} 分', Math.floor(s / 3600), Math.floor((s % 3600) / 60));
}

function tokens(n) {
  if (n < 1000) return String(n);
  if (n < 999950) return `${(n / 1000).toFixed(1)}k`;
  return `${(n / 1e6).toFixed(2)}M`;
}

// The banner's CONTEXT and SPEED cells, each only when its number is known
function showStats(s) {
  const cell = (id, text) => {
    document.getElementById(`cell-${id}`).hidden = !text;
    document.getElementById(`banner-${id}`).textContent = text;
  };
  cell('ctx', s.ctx ? tokens(s.ctx) : '');
  cell('tps', s.tps ? `${s.tps < 10 ? s.tps.toFixed(1) : Math.round(s.tps)} tok/s` : '');
}

window.clawd = {
  feed(line) {
    let obj;
    try { obj = JSON.parse(line); } catch { return; }
    if (typeof obj === 'object' && obj) remember(obj);
    screen.feed(line);
  },
  // What the last left click landed on, read once by app.py after pet_dropped when the window
  // did not move (a click, not a drag): a session ({id, x}), a button of the approval bar
  // ({approve: {id, choice}}) or null. The pet's js_api stays as it is
  takeClick() {
    const c = clicked;
    clicked = null;
    return c;
  },
  // {theme, flash, theme_name}; the theme switches without the on-screen notice
  setMode(next) {
    mode = { ...mode, ...next };
    if (next.theme !== undefined) applyStyle(mode.theme);
  },
  setScale(s) { document.documentElement.style.setProperty('--scale', s); },
  // The eyes follow the mouse: app.py reads where it is (the page only sees it over the window,
  // and not at all when clicks pass through) and sends its direction, -1..1 on each axis, y down
  gaze(x, y) { screen.gaze(x, y); },
  // The hover banner, driven by app.py too: [x, y] in window points (top-left origin) while the
  // mouse is over the pet, null once it left. macOS only delivers mouse moves to the key window,
  // which the pet never is, so the page's own mousemove never fires there
  hover(at) {
    const under = at ? document.elementFromPoint(at[0], at[1]) : null;
    heat(under);
    if (toastUntil > Date.now()) return;   // a toast has the banner for a moment
    hovered = at && !under?.closest?.('.ask') ? hitAt({ clientX: at[0], clientY: at[1] }) : null;
    showBanner(hovered);
  },
  // The permission requests the app can answer (app.py's push_approvals), oldest first: the
  // first one gets the bar along the bottom. buttons false: the window takes no clicks (鼠标穿透)
  approvals(list, buttons) {
    asks = Array.isArray(list) ? list : [];
    askButtons = buttons !== false;
    showAsk();
  },
  // A line in the banner for 2.5 s: what a click did, or why it could not
  toast(text) {
    toastUntil = Date.now() + 2500;
    document.getElementById('banner-src').textContent = '';
    document.getElementById('banner-name').textContent = text;
    document.getElementById('banner-cells').hidden = true;
    banner.dataset.state = 'toast';
    banner.hidden = false;
    setTimeout(() => { if (toastUntil <= Date.now()) { hovered = null; showBanner(null); } }, 2600);   // the next mouse move brings the session back
  },
  demo(on) {
    if (on && !demo) playScene(screen, 'demo.ndjson').then(d => { demo = d; });
    if (!on && demo) { demo.stop(); demo = null; }
  },
};

function pollAlert() {
  const a = mode.flash ? screen.alert() : null;
  if (a) {
    card.dataset.alert = a.mood;
    card.style.setProperty('--alert', a.color);
  } else {
    delete card.dataset.alert;
  }
  setTimeout(pollAlert, 200);
}
pollAlert();

const api = () => window.pywebview && window.pywebview.api;
addEventListener('contextmenu', e => {
  e.preventDefault();
  api()?.show_menu();
});

// ── Hover banner and click ──
// Mouse position → firmware pixel (the canvas is 240 × scale CSS px) → the session drawn there
const canvas = document.getElementById('screen');
const banner = document.getElementById('banner');
let hovered = null, clicked = null, pressAt = null, toastUntil = 0;

// ── The approval bar ──
const askEl = document.getElementById('ask');
let asks = [], askButtons = true;

function showAsk() {
  const a = asks[0];
  askEl.hidden = !a;
  if (!a) { heat(null); return; }
  document.getElementById('ask-src').textContent = a.src || '';
  document.getElementById('ask-what').textContent = [a.tool, a.detail].filter(Boolean).join(' · ');
  document.getElementById('ask-more').textContent = asks.length > 1 ? `+${asks.length - 1}` : '';
  askEl.dataset.buttons = askButtons ? 'on' : 'off';
}

// The button under the mouse lights up; macOS tells through clawd.hover(), elsewhere :hover does too
function heat(el) {
  const hot = el?.closest?.('.ask-btn') || null;
  for (const b of askEl.querySelectorAll('.ask-btn')) b.classList.toggle('hot', b === hot);
}

// A press on the bar: one of its buttons answers the request, the rest of it is the session that asks
function pressOnAsk(e) {
  const a = asks[0];
  if (!a || !e.target.closest?.('.ask')) return null;
  const button = e.target.closest('.ask-btn');
  if (button && askButtons) {
    button.classList.add('down');
    return { approve: { id: a.id, choice: button.dataset.choice } };
  }
  return sessions.get(a.session) || { id: a.session };
}

function hitAt(e) {
  const r = canvas.getBoundingClientRect();
  if (!r.width || e.clientX < r.left || e.clientX >= r.right || e.clientY < r.top || e.clientY >= r.bottom) return null;
  const x = Math.floor((e.clientX - r.left) * 240 / r.width), y = Math.floor((e.clientY - r.top) * 240 / r.height);
  const id = screen.hit(x, y);
  return id ? sessions.get(id) || { id } : null;
}

function showBanner(s) {
  if (!s) { banner.hidden = true; card.classList.remove('clickable'); return; }
  const name = s.title || s.name || s.id;
  const waitingFollower = [...s.followers?.values() || []].includes('waiting');
  const state = s.state === 'waiting' || waitingFollower ? 'waiting' : s.state;
  let text = STATE_TEXT[state] || state || '';
  if (waitingFollower && s.state !== 'waiting') text = tr('子代理等你批准');
  if (state === 'working' && s.tool) text += ` · ${s.tool}`;
  if (s.since) text += ` · ${elapsed(Date.now() - s.since)}`;
  document.getElementById('banner-src').textContent = s.src || '';   // the two letters the screen shows too
  document.getElementById('banner-name').textContent = name;
  document.getElementById('banner-state').textContent = text;
  document.getElementById('banner-cells').hidden = false;
  showStats(s);
  banner.dataset.state = state || '';
  banner.hidden = false;
  card.classList.toggle('clickable', Boolean(s.x));
}

addEventListener('mousemove', e => {   // Windows; on macOS clawd.hover() does this (see there)
  if (toastUntil > Date.now()) return;
  hovered = e.target.closest?.('.ask') ? null : hitAt(e);
  showBanner(hovered);
});
addEventListener('mouseleave', () => { hovered = null; showBanner(null); });
document.addEventListener('mouseout', e => { if (!e.relatedTarget) { hovered = null; showBanner(null); } });
setInterval(() => { if (hovered && !banner.hidden && toastUntil <= Date.now()) showBanner(sessions.get(hovered.id) || hovered); }, 1000);

addEventListener('mousedown', e => { if (e.button === 0) pressAt = pressOnAsk(e) || hitAt(e); });
addEventListener('mouseup', e => {
  if (e.button !== 0) return;
  for (const b of askEl.querySelectorAll('.ask-btn.down')) b.classList.remove('down');
  // app.py decides click or drag
  clicked = !pressAt ? null : pressAt.approve ? { approve: pressAt.approve } : { id: pressAt.id, x: pressAt.x || null };
  pressAt = null;
  api()?.pet_dropped();   // snap to a screen edge after a drag; a click jumps to the session
});

// Ready once both the firmware and the bridge are up; without pywebview, show the demo.
// pywebview defines window.pywebview (with an empty api) before it fills in the api and fires
// pywebviewready, so check for the method itself
if (typeof api()?.pet_ready === 'function') {
  api().pet_ready();
} else {
  let bridged = false;
  addEventListener('pywebviewready', () => { bridged = true; api().pet_ready(); });
  // a plain browser has no window.pywebview at all; in the app the bridge may just be slow
  setTimeout(() => { if (!bridged && !window.pywebview) window.clawd.demo(true); }, 600);
}
