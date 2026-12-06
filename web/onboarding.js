// The first-run guide: a full-window overlay on the settings page, four stages in the arcade look:
// ① hello ② hook up the
// AI tools ③ what the pet's states mean and where it lives ④ pick a style. Every pet screen here is
// the real firmware (screen.js), fed made-up sessions. settings.js opens it while the preference
// "onboarded" is false; finishing it sets it (SettingsApi.onboarding). No skip and no "connect all":
// every tool is hooked up by its own button.
import { createScreen, playScene } from './screen.js';

const $ = id => document.getElementById(id);
const STEPS = 4;
const HELLO = tr('嗨，我是 MiqiPet。你的 AI 编程工具在忙什么，看我就知道。');
const CALM = matchMedia('(prefers-reduced-motion: reduce)').matches;

let ctx = null;          // {call, state, refresh, goto}
let step = 1;
let reached = 1;
let screens = [];        // every screen made here, stopped on close
let timers = [];
let made = new Set();    // stages whose screens exist
let agents = [];
let linking = false;

export function openOnboarding(c) {
  ctx = c;
  step = 1; reached = 1; agents = []; made = new Set();
  const box = $('onboarding');
  box.hidden = false;
  box.classList.remove('onb--off');
  fitOnboarding();
  wordForPlatform();
  $('onb-frame').classList.remove('onb--boot');
  void $('onb-frame').offsetWidth;   // restart the power-on animation
  $('onb-frame').classList.add('onb--boot');
  ctx.call('onboarding', 'start', 1);
  go(1);
  loadAgents();   // early: detection takes a moment, stage 2 should not wait for it
  loadStyles();
}

// The stages are laid out for the full-size window (1200 × 900). Nothing in the guide scrolls: the
// frame is zoomed down until the open stage fits, first for the window
// (a 1366 × 768 laptop at 125 % leaves about 1050 × 520), then for
// what the stage holds (many tools on ②, many styles on ④). A shorter zoom makes the frame taller in its
// own pixels, so k · visible / needed always fits; twice is enough. Only below FIT_MIN does it scroll.
const FIT_W = 1060, FIT_H = 800, FIT_MIN = 0.6;
function fitOnboarding() {
  if ($('onboarding').hidden) return;
  const frame = $('onb-frame');
  let k = Math.max(FIT_MIN, Math.min(1, innerWidth / FIT_W, innerHeight / FIT_H));
  frame.style.zoom = k === 1 ? '' : k.toFixed(3);
  const sec = document.querySelector('#onboarding .onb__step:not([hidden])');
  for (let i = 0; sec && i < 3 && k > FIT_MIN; i++) {
    const need = sec.scrollHeight, have = sec.clientHeight;
    if (need <= have + 1) break;
    k = Math.max(FIT_MIN, Math.floor(k * have / need * 1000) / 1000);
    frame.style.zoom = k.toFixed(3);
  }
  if (step === 2) drawWires();
}
addEventListener('resize', fitOnboarding);

// Windows and Linux have no menu bar item: the icon lives in the tray, and the mock desktop is not a Mac's
function wordForPlatform() {
  const platform = ctx.state()?.platform;
  if (!platform || platform === 'darwin') return;
  const home = platform === 'win32' ? tr('我住在任务栏右下角的托盘里（没看到就点开那个 ^）。') : tr('我住在系统托盘里（没有托盘的桌面，右键点我也有菜单）。');
  const tray = tr('托盘');
  const box = $('onboarding');
  if (box.dataset.worded) return;
  box.dataset.worded = '1';
  for (const el of box.querySelectorAll('.onb-desk__apple, .onb-desk__menubar > b, .onb-desk__menubar > span:not(.onb-spot):not(.mono)')) el.hidden = true;
  const walk = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    // The words as the page shows them (already translated), whatever their capitals
    n.nodeValue = n.nodeValue.replace(tr('我住在菜单栏。'), home)
      .replace(new RegExp(tr('菜单栏'), 'gi'), found => (/^[A-Z]/.test(found) ? tray[0].toUpperCase() + tray.slice(1) : tray));
  }
}

function close(event) {
  ctx.call('onboarding', event, step);
  const box = $('onboarding');
  box.classList.add('onb--off');   // the CRT power-off
  setTimeout(() => {
    box.hidden = true;
    box.classList.remove('onb--off');
    for (const s of screens) s.stop();
    for (const t of timers) clearInterval(t);
    screens = []; timers = [];
    ctx.refresh();
  }, CALM ? 0 : 420);
}

function go(n) {
  n = Math.max(1, Math.min(STEPS, n));
  step = n;
  reached = Math.max(reached, n);
  for (const sec of document.querySelectorAll('.onb__step')) {
    const on = Number(sec.dataset.step) === n;
    sec.hidden = !on;
    if (on) { sec.classList.remove('onb-in'); void sec.offsetWidth; sec.classList.add('onb-in'); }
  }
  $('onb-count').textContent = `STAGE ${n}/${STEPS}`;
  for (const li of $('onb-map').children) {
    const k = Number(li.dataset.go);
    li.className = k === n ? 'now' : k <= reached ? 'done' : '';
  }
  $('onb-prev').style.visibility = n === 1 ? 'hidden' : 'visible';
  $('onb-next').textContent = n === STEPS ? tr('▶ 开玩 GAME START') : tr('下一步 ›');
  if (n > 1) ctx.call('onboarding', 'step', n);
  enter(n);
  fitOnboarding();
}

async function screenOn(name) {
  const canvas = document.querySelector(`#onboarding canvas[data-screen="${name}"]`);
  const scr = await createScreen(canvas);
  screens.push(scr);
  return scr;
}

function enter(n) {
  if (n === 1) {
    typeOut();
    if (!made.has(1)) { made.add(1); screenOn('hello').then(s => playScene(s, 'demo.ndjson')); }
  }
  if (n === 2) {
    if (!made.has(2)) { made.add(2); screenOn('link').then(s => playScene(s, 'demo.ndjson')); }
    requestAnimationFrame(drawWires);
  }
  if (n === 3 && !made.has(3)) { made.add(3); stage3(); }
  if (n === 4 && !made.has(4)) { made.add(4); stage4(); }
}

// ── ① hello ──

let typing = null;
function typeOut() {
  const el = $('onb-type');
  clearInterval(typing);
  if (CALM) { el.textContent = HELLO; return; }
  let i = 0;
  el.textContent = '';
  setTimeout(() => {
    typing = setInterval(() => {
      el.textContent = HELLO.slice(0, ++i);
      if (i >= HELLO.length) clearInterval(typing);
    }, 55);
  }, 700);
}

// ── ② hook up the tools ──
// The same agents.detect_all() rows as the 工具接入 page: hooked.state found / absent / elsewhere /
// unknown, actions install / update / remove. A tool that is not installed shows dimmed.

const linked = a => a.installed && a.hooked?.state === 'found';
const canLink = a => a.installed && !linked(a) && (a.actions || []).some(x => x === 'install' || x === 'update');
const rank = a => (linked(a) ? 0 : canLink(a) ? 1 : a.installed ? 2 : 3);
const AGENT_ICONS = new Set(['claude_code', 'codex', 'opencode', 'pi', 'workbuddy', 'deepseek', 'cursor', 'qoder', 'antigravity']);

export function setAgentIcon(el, a) {
  if (AGENT_ICONS.has(a.id)) {
    const img = document.createElement('img');
    img.src = `icons/${a.id}.svg`;
    img.alt = '';
    img.draggable = false;
    el.replaceChildren(img);
  } else {
    el.textContent = a.src || '';
  }
}

async function loadAgents() {
  try { agents = await ctx.call('agents'); } catch { agents = []; }
  renderCarts();
}

function renderCarts() {
  const box = $('onb-carts');
  box.textContent = '';
  const list = [...agents].sort((a, b) => rank(a) - rank(b));
  if (!list.length) {
    const p = document.createElement('p');
    p.className = 'note';
    p.textContent = tr('工具接入的组件没找到，请重新安装 MiqiPet。');
    box.append(p);
  }
  for (const a of list.filter(x => x.installed)) box.append(cart(a));
  const absent = list.filter(x => !x.installed);   // one line, not a card each: keeps the stage on one screen
  if (absent.length) {
    const p = document.createElement('p');
    p.className = 'onb-carts__absent';
    p.textContent = tr('没有安装：{0}', absent.map(x => x.name).join(tr('、')));
    box.append(p);
  }
  const n = list.filter(linked).length;
  $('onb-link-count').textContent = list.length ? tr('已接入 {0} 个工具', n) : tr('没有检测到工具');
  fitOnboarding();
}

function cart(a) {
  const el = document.createElement('article');
  el.className = `onb-cart ${linked(a) ? 'is-linked' : canLink(a) ? 'is-ready' : 'is-off'}`;
  el.dataset.id = a.id;
  const icon = document.createElement('i');
  icon.className = 'onb-cart__icon';
  setAgentIcon(icon, a);
  const text = document.createElement('div');
  text.className = 'onb-cart__text';
  const name = document.createElement('b');
  name.textContent = a.name;
  const sub = document.createElement('span');
  sub.className = 'onb-cart__sub';
  sub.textContent = linked(a) ? tr('已接入{0}', a.id === 'deepseek' && a.hooked?.detail ? ' ' + a.hooked.detail : '')   // other details are paths: not for the user
    : canLink(a) ? (a.hooked?.state === 'elsewhere' ? tr('检测到 · 接的是别处，点一下改好') : tr('检测到 · 还没接入'))
      : a.installed ? tr('检测到') : tr('没有安装');
  const head = document.createElement('div');
  head.className = 'onb-cart__head';
  head.append(name, sub);
  text.append(head);
  const note = linked(a) && a.steps ? a.steps : '';
  if (note) {
    const n = document.createElement('span');
    n.className = `onb-cart__note${a.warn_steps ? ' warn' : ''}`;
    n.textContent = note;
    n.title = note;
    text.append(n);
  }
  el.append(icon, text);
  if (linked(a)) {
    const tag = document.createElement('span');
    tag.className = 'onb-cart__tag';
    tag.textContent = 'LINKED';
    el.append(tag);
  } else if (canLink(a)) {
    const btn = document.createElement('button');
    btn.className = 'btn btn--primary btn--small';
    btn.textContent = tr('接入');
    btn.addEventListener('click', () => link([a]));
    el.append(btn);
  } else if (a.installed && a.url) {   // DeepSeek's desktop app: the address is pasted into its plugin manager
    const btn = document.createElement('button');
    btn.className = 'btn btn--small';
    btn.textContent = tr('复制地址');
    btn.addEventListener('click', async () => { await ctx.call('copy', a.url); btn.textContent = tr('已复制'); });
    el.append(btn);
  }
  return el;
}

async function link(list) {
  if (linking) return;
  linking = true;
  for (const a of list) {
    const el = document.querySelector(`.onb-cart[data-id="${a.id}"]`);
    el?.classList.add('is-busy');
    const btn = el?.querySelector('button');
    if (btn) { btn.disabled = true; btn.textContent = tr('接入中…'); }
    const action = (a.actions || []).includes('install') ? 'install' : 'update';
    let reply;
    try { reply = await ctx.call('agent_do', a.id, action); } catch (e) { reply = { ok: false }; }
    if (reply?.agent) agents = agents.map(x => (x.id === a.id ? reply.agent : x));
    if (!reply?.ok) {
      linking = false;
      renderCarts();
      const again = document.querySelector(`.onb-cart[data-id="${a.id}"] .onb-cart__sub`);
      if (again) { again.textContent = tr('没接上：到「工具接入」页看输出'); again.classList.add('bad'); }
      return;
    }
    renderCarts();
    document.querySelector(`.onb-cart[data-id="${a.id}"]`)?.classList.add('is-new');
  }
  linking = false;
  renderCarts();
}

// Circuit traces from the pet to each cartridge: linked ones carry cyan pulses, ready ones a dim
// dashed yellow line, tools that are not installed none. Positions come from offsetTop / offsetLeft
// (layout pixels of the body), not getBoundingClientRect: those are scaled by the frame's zoom and
// moved by the slide-in animations, which would leave wires pointing at nothing.
// Lanes never cross: the wires start in card order down the pet's edge; a wire going up turns later
// the lower it starts, one going down turns earlier, so no vertical run cuts another wire's horizontal.
let wireWatch = null;
function drawWires() {
  const svg = $('onb-wires');
  const body = $('onb-link-body');
  if (!svg || body.offsetParent === null) return;
  if (!wireWatch && 'ResizeObserver' in window) {
    wireWatch = new ResizeObserver(() => requestAnimationFrame(drawWires));
    wireWatch.observe(body);
    wireWatch.observe($('onb-carts'));
  }
  const at = el => {   // el's box in the body's own pixels
    let x = 0, y = 0;
    for (let e = el; e && e !== body; e = e.offsetParent) { x += e.offsetLeft; y += e.offsetTop; }
    return { x, y, w: el.offsetWidth, h: el.offsetHeight };
  };
  const pet = at(document.querySelector('.onb-link__pet .onb-screen'));
  const carts = [...document.querySelectorAll('.onb-cart:not(.is-off)')].map(c => ({ el: c, ...at(c) }));
  svg.setAttribute('viewBox', `0 0 ${body.clientWidth} ${body.clientHeight}`);
  svg.textContent = '';
  if (!carts.length) return;
  const sx = pet.x + pet.w + 4;   // past the glow ring
  const gap = carts[0].x - sx;
  const n = carts.length;
  const span = Math.min(pet.h - 40, (n - 1) * 22);
  const top = pet.y + (pet.h - span) / 2;
  const lane = Math.min(12, (gap - 40) / Math.max(1, n));
  const runs = carts.map((c, i) => ({ c, i, sy: n > 1 ? top + span * i / (n - 1) : pet.y + pet.h / 2, ey: c.y + c.h / 2 }));
  const up = runs.filter(r => r.ey < r.sy - 1), down = runs.filter(r => r.ey > r.sy + 1);
  const left = sx + 20;
  up.forEach((r, k) => { r.x = left + k * lane; });
  down.forEach((r, k) => { r.x = left + (down.length - 1 - k) * lane; });
  for (const r of runs) {
    const ex = r.c.x;
    const d = r.x === undefined ? `M${sx} ${r.sy} H${ex}` : `M${sx} ${r.sy} H${r.x} V${r.ey} H${ex}`;
    const on = r.c.el.classList.contains('is-linked');
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', d);
    path.setAttribute('class', on ? 'wire wire--on' : 'wire wire--wait');
    svg.append(path);
    if (on) {
      const pulse = path.cloneNode();
      pulse.setAttribute('class', 'wire wire--pulse');
      pulse.style.animationDelay = `${-r.i * 0.37}s`;
      svg.append(pulse);
    }
  }
}

// ── ③ the states ──
// Three small screens, each with one made-up session held in its state; done is replayed every few
// seconds (the firmware goes back to idle after a while). The waiting one flashes its frame the way
// the desktop pet does (pet.js), in the theme's own colour from screen.alert().

function line(state, extra = {}) {
  return JSON.stringify({ state, session: 'onb', name: 'miqipet', title: tr('新手引导'), src: 'CC', ...extra });
}

async function stage3() {
  const desk = await screenOn('desk');
  playScene(desk, 'demo.ndjson');
  flashLoop(desk, $('onb-desk-card'));
  const working = await screenOn('working');
  working.feed(line('working', { event: 'PreToolUse', tool: 'Edit' }));
  const waiting = await screenOn('waiting');
  waiting.feed(line('working', { event: 'PreToolUse', tool: 'Bash' }));
  waiting.feed(line('waiting', { event: 'PermissionRequest', tool: 'Bash' }));
  flashLoop(waiting, document.querySelector('.onb-screen[data-mood="waiting"]'));
  const done = await screenOn('done');
  const replay = () => { done.feed(line('working', { event: 'PreToolUse', tool: 'Edit' })); setTimeout(() => done.feed(line('done', { event: 'Stop' })), 600); };
  replay();
  timers.push(setInterval(replay, 7000));
  const clock = () => { const d = new Date(); $('onb-clock').textContent = `${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`; };
  clock();
  timers.push(setInterval(clock, 20000));
}

function flashLoop(scr, card) {
  const t = setInterval(() => {
    const a = scr.alert();
    if (a) { card.dataset.alert = a.mood; card.style.setProperty('--alert', a.color); } else delete card.dataset.alert;
    $('onboarding').dataset.alert = document.querySelector('#onb-desk-card[data-alert]') ? 'on' : '';
  }, 200);
  timers.push(t);
}

// ── ④ pick a style ──
// The cartridges: every built-in theme (web/clawd.js carries them all), live on the big screen;
// "用这个样式" sets the pet's theme.

let shelf = [];
let picked = '1';
let pickScreen = null;
let pickBusy = false;

async function loadStyles() {
  const st = ctx.state();
  shelf = st.themes.map(t => ({ id: String(t.id), themeId: t.id, name: t.name, tagline: t.tagline,
    thumb: t.squad?.file ? `/previews/${t.squad.file}` : null }));
  picked = String(st.pet.theme);
  if (!shelf.some(s => s.id === picked)) picked = shelf[0]?.id || '1';
  if (made.has(4)) renderShelf();
}

async function stage4() {
  pickScreen = await screenOn('pick');
  playScene(pickScreen, 'demo.ndjson');
  renderShelf();
}

function renderShelf() {
  const box = $('onb-shelf');
  box.textContent = '';
  const current = String(ctx.state().pet.theme);
  shelf.forEach((s, i) => {
    const el = document.createElement('button');
    el.className = 'onb-tape';
    el.setAttribute('role', 'radio');
    el.setAttribute('aria-checked', String(s.id === picked));
    el.style.setProperty('--i', i);
    const thumb = document.createElement('span');
    thumb.className = 'onb-tape__thumb';
    if (s.thumb) thumb.style.backgroundImage = `url("${s.thumb}")`;
    const name = document.createElement('b');
    name.textContent = s.name;
    const tag = document.createElement('span');
    tag.className = 'onb-tape__tag ok';
    tag.textContent = s.id === current ? tr('正在用') : '';
    el.append(thumb, name, tag);
    el.addEventListener('click', () => { picked = s.id; renderShelf(); });
    box.append(el);
  });
  showPick();
  fitOnboarding();
}

function showPick() {
  const s = shelf.find(x => x.id === picked) || shelf[0];
  if (!s) return;
  const current = String(ctx.state().pet.theme) === s.id;
  $('onb-pick-name').textContent = s.name;
  $('onb-pick-tagline').textContent = s.tagline || '';
  $('onb-still').hidden = true;
  if (pickScreen) pickScreen.theme(s.themeId);
  const btn = $('onb-pick-use');
  btn.disabled = pickBusy || current;
  btn.textContent = current ? tr('正在用这个') : tr('用这个样式');
  $('onb-pick-result').textContent = '';
}

$('onb-pick-use').addEventListener('click', async () => {
  const s = shelf.find(x => x.id === picked);
  if (!s || pickBusy) return;
  const out = $('onb-pick-result');
  pickBusy = true;
  const r = await ctx.call('set_pet', 'theme', s.themeId);
  pickBusy = false;
  await ctx.refresh();
  renderShelf();
  out.textContent = r?.ok ? tr('换好了，看看桌面上的宠物') : (r?.explain || tr('没换成'));
  out.className = `result ${r?.ok ? 'ok' : 'bad'}`;
});


// ── controls ──

$('onb-prev').addEventListener('click', () => go(step - 1));
$('onb-next').addEventListener('click', () => (step === STEPS ? close('done') : go(step + 1)));
for (const li of $('onb-map').children) li.addEventListener('click', () => go(Number(li.dataset.go)));
document.addEventListener('keydown', e => {
  if ($('onboarding').hidden || e.target.closest?.('input, textarea')) return;
  if (e.key === 'ArrowRight' || (e.key === 'Enter' && step === 1 && e.target === document.body)) { e.preventDefault(); step === STEPS ? null : go(step + 1); }
  if (e.key === 'ArrowLeft') { e.preventDefault(); go(step - 1); }
});
