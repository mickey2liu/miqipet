// The settings window of the desktop pet. Everything goes through window.pywebview.api (app.py's
// SettingsApi; the pet window has its own, smaller one).
// Open with ?mock in a plain browser to look at the layout with sample data.
import { createScreen, playScene } from './screen.js';
import { openOnboarding, setAgentIcon } from './onboarding.js';

const $ = id => document.getElementById(id);
const MOCK = new URLSearchParams(location.search).has('mock');

// ── Bridge ──────────────────────────────────────────────────────

function mockApi() {
  // Every built-in theme, read from previews/manifest.json on the first state() (like app.py's load_themes)
  const themes = [];
  const params = new URLSearchParams(location.search);
  let timers = [];
  const dev = { daemon: true, supported: true, link: 'usb', port: '/dev/cu.usbmodem1101',
    dev: { fw: 'a3f09d1', chip: '34b7da5c1e88', theme: 2, rotation: 1, brightness: 80, themes: [1, 2, 3, 4, 5, 6, 7, 8] },
    ports: [{ device: '/dev/cu.usbmodem1101', description: 'USB JTAG/serial debug unit', espressif: true }],
    serial_port: null, settings: { theme: 2, rotation: 1, brightness: 80 },
    themes: [], flash: { stage: 'idle', pct: 0, message: '', version: null } };
  const screenMode = params.get('screens');
  const mockDisplays = screenMode === '1'
    ? [{ id: 'mac:1', index: 0, name: 'Built-in Retina Display', primary: true, bounds: [0, 0, 1512, 982], work: [0, 38, 1512, 944], orientation: 'landscape' }]
    : screenMode === 'strip'
      ? [
          { id: 'mac:1', index: 0, name: 'Built-in Retina Display', primary: true, bounds: [0, 0, 1512, 982], work: [0, 38, 1512, 944], orientation: 'landscape' },
          { id: 'mac:2', index: 1, name: '8.8" Desk Strip', primary: false, bounds: [1512, 582, 1280, 400], work: [1512, 582, 1280, 400], orientation: 'ultrawide' },
        ]
      : [
          { id: 'mac:1', index: 0, name: 'Built-in Retina Display', primary: true, bounds: [0, 0, 1512, 982], work: [0, 38, 1512, 944], orientation: 'landscape' },
          { id: 'mac:2', index: 1, name: 'Studio Display', primary: false, bounds: [1512, -220, 2560, 1440], work: [1512, -195, 2560, 1415], orientation: 'landscape' },
        ];
  const mockDeck = { displays: mockDisplays, active: false, preview: false, reason: 'off', target_id: null, target_name: null, has_secondary: mockDisplays.length > 1 };
  const syncMockDeck = () => {
    const p = state.pet;
    const sec = mockDisplays.find(d => !d.primary) || null;
    const picked = mockDeck.preview ? mockDisplays[0]
      : p.deck_screen === 'secondary' ? sec
      : p.deck_screen === 'primary' ? mockDisplays[0]
      : mockDisplays.find(d => d.id === p.deck_screen) || null;
    if (mockDeck.preview) { mockDeck.active = true; mockDeck.reason = 'preview'; mockDeck.target_id = mockDisplays[0].id; mockDeck.target_name = mockDisplays[0].name; }
    else if (p.deck_show) { mockDeck.active = Boolean(picked); mockDeck.reason = picked ? 'show' : 'waiting_screen'; mockDeck.target_id = picked?.id || null; mockDeck.target_name = picked?.name || null; }
    else if (p.deck_auto && sec) { mockDeck.active = true; mockDeck.reason = 'auto'; mockDeck.target_id = sec.id; mockDeck.target_name = sec.name; }
    else { mockDeck.active = false; mockDeck.reason = p.deck_auto ? 'auto_idle' : 'off'; mockDeck.target_id = null; mockDeck.target_name = null; }
    return { ...mockDeck };
  };
  const state = { themes, buddy: params.get('buddy') !== 'off',
    pet: { show: true, level: 'top', click_through: false, fullscreen: false, gaze: true, scale: 1, theme: 1, flash: true, notify: true, sound: false, snap_more: false, precise_jump: false, update_auto: true, lang: 'auto',
      deck_show: false, deck_auto: false, deck_screen: 'secondary', deck_level: 'normal', deck_immersive: false, deck_flash: true, onboarded: !params.has('onboard') },
    deck: mockDeck, login: false,
    daemon: true, sessions: 3, waiting: 1, version: '0.1.0', update: null, platform: params.get('platform') || 'darwin',
    notify_permission: params.has('notify_denied') ? 'denied' : 'granted' };   // ?notify_denied: the system refuses our notifications   // ?platform=win32 / linux: the Windows / Linux wording
  // ?update=none: up to date; ?update=error: the check fails; default: a newer version is offered
  const upd = { state: 'idle', current: '0.1.0', version: null, notes: '', url: '', pct: 0, error: null,
    checked_at: null, auto: true, can_install: true, has_zip: true };
  const newer = { version: '0.2.0', url: 'https://example.com/MiqiPet-0.2.0-mac-arm64.dmg',
    notes: tr('- 宠物可以跟着鼠标转头了\n- 修了多屏下吸附位置不对的问题\n- 新增几个样式') };
  const offer = () => Object.assign(upd, { state: 'available', ...newer, pct: 0, error: null, checked_at: Date.now() / 1000 });
  if (params.get('update') !== 'none' && params.get('update') !== 'error') offer();
  state.update = upd;
  const ok = r => new Promise(res => setTimeout(() => res(r), 200));
  const later = (ms, f) => timers.push(setTimeout(f, ms));
  return {
    state: async () => {
      if (!themes.length) {
        const m = await fetch('previews/manifest.json').then(r => r.json());
        themes.push(...m.themes.map(t => ({ id: t.id, key: t.key, name: tr(t.name), tagline: tr(t.tagline || ''), squad: t.scenes.squad })));
      }
      return ok(state);
    },
    update_status: () => ok({ ...upd }),
    update_check: () => {
      Object.assign(upd, { state: 'checking', error: null });
      later(900, () => params.get('update') === 'error' ? Object.assign(upd, { state: 'error', error: tr('检查更新失败：连不上服务器') })
        : params.get('update') === 'none' ? Object.assign(upd, { state: 'idle', checked_at: Date.now() / 1000 }) : offer());
      return ok({ ...upd });
    },
    update_install: () => {
      Object.assign(upd, { state: 'downloading', pct: 0, error: null });
      for (let i = 1; i <= 10; i++) later(i * 300, () => (upd.pct = i * 10));
      later(3300, () => (upd.state = 'ready'));
      later(4300, () => Object.assign(upd, { state: 'error', error: tr('这是假数据，不会真的重启') }));
      return ok({ ...upd });
    },
    open_update_page: () => ok({ ok: true }),
    open_source_page: () => ok({ ok: true }),
    set_pet: (k, v) => { state.pet[k] = v; state.deck = syncMockDeck(); return ok({ ok: true }); },
    displays: () => ok(syncMockDeck()),
    deck_preview: (on) => { mockDeck.preview = Boolean(on); state.deck = syncMockDeck(); return ok({ ok: true, deck: state.deck }); },
    onboarding: (event) => { if (event === 'done' || event === 'skip') state.pet.onboarded = true; return ok(); },
    open_notification_settings: () => ok({ ok: true }),
    set_login: on => { state.login = on; return ok({ ok: true, enabled: on }); },
    move_pet_home: () => ok(), copy: () => ok(),
    agents: () => ok([
      { id: 'claude_code', name: 'Claude Code', src: 'CC', tool: '/opt/homebrew/bin/claude', installed: true, hooked: { state: 'found' }, actions: ['update', 'remove'], steps: tr('重启 claude') },
      { id: 'codex', name: 'Codex CLI', src: 'CX', tool: '~/.local/bin/codex', installed: true, hooked: { state: 'found' }, actions: ['update', 'remove'], steps: tr('需要在 codex 里运行 /hooks，信任 12 个事件'), warn_steps: true },
      { id: 'opencode', name: 'OpenCode', src: 'OC', tool: '~/.opencode/bin/opencode', installed: true, hooked: { state: 'found' }, actions: ['remove'], steps: tr('重启 opencode 后生效；需要 OpenCode 2.0 以上') },
      { id: 'pi', name: 'pi', src: 'PI', tool: '/opt/homebrew/bin/pi', installed: true, hooked: { state: 'absent' }, actions: ['install'], steps: tr('重启 pi 后生效') },
      { id: 'workbuddy', name: 'WorkBuddy', src: 'WB', tool: '/Applications/WorkBuddy.app', installed: true, hooked: { state: 'found' }, actions: ['update', 'remove'], steps: tr('装好或更新后重启 WorkBuddy') },
      { id: 'deepseek', name: 'DeepSeek Harness', src: 'DS', tool: 'dsh', installed: true, hooked: { state: 'found', detail: tr('0.5.0（桌面版）') }, actions: ['update'], latest: '0.5.3', outdated: true, url: 'https://github.com/mickey2liu/miqipet/raw/main/hook/dist/miqipet-dsh-0.5.2.tgz', steps: tr('桌面版要在插件管理里粘贴地址安装；装完重启。装过旧版的，装好新的后在插件管理里把旧的移除') },
      { id: 'cursor', name: 'Cursor', src: 'CU', tool: null, installed: false, hooked: { state: 'unknown' }, actions: [] },
      { id: 'qoder', name: 'Qoder', src: 'QD', tool: '/Applications/Qoder.app', installed: true, hooked: { state: 'found' }, actions: ['update', 'remove'], steps: tr('新开对话后生效') },
      { id: 'antigravity', name: 'Antigravity', src: 'AG', tool: '/Applications/Antigravity.app', installed: true, hooked: { state: 'found' }, actions: ['update', 'remove'], steps: tr('新开对话后生效') },
    ]),
    agent_do: () => ok({ ok: true, output: '$ demo\nok', agent: null }),
    // ?board=none: nothing plugged in; ?board=old: a board whose firmware does not report itself
    device_status: async () => {
      if (!dev.themes.length) {
        const m = await fetch('board/manifest.json').then(r => r.json());
        dev.themes = m.themes.map(t => ({ id: t.id, name: tr(t.name), tagline: tr(t.tagline), squad: `board/${t.scenes.squad.file}`, fps: t.scenes.squad.fps || 10,
          on_board: dev.dev.themes.includes(t.id) }));
      }
      return board();
    },
    device_settings: changes => { Object.assign(dev.settings, changes); if (dev.dev) Object.assign(dev.dev, changes); return ok({ ok: true }); },
    device_port: port => { dev.serial_port = port; return ok({ ok: true }); },
    device_test: () => ok({ ok: true }),
    device_flash_file: () => { fakeFlash(); return ok({ ok: true }); },
  };
  function board() {
    const kind = params.get('board') || 'usb';
    if (kind === 'none') return { ...dev, link: 'none', port: null, dev: null };
    if (kind === 'old') return { ...dev, dev: null };
    return dev;
  }
  function fakeFlash() {
    const f = dev.flash;
    Object.assign(f, { stage: 'downloading', pct: 0, version: 'b7c1e02', message: '' });
    const t = setInterval(() => {
      f.pct += 20;
      if (f.pct >= 100) {
        if (f.stage === 'downloading') Object.assign(f, { stage: 'writing', pct: 0 });
        else if (f.stage === 'writing') Object.assign(f, { stage: 'restarting', pct: 100 });
        else { Object.assign(f, { stage: 'done', message: tr('烧录完成') }); dev.dev.fw = 'b7c1e02'; clearInterval(t); }
      }
    }, 500);
  }
}

// pywebview defines window.pywebview (with an empty api) first and fills in the api later, then fires
// pywebviewready: a script that runs in between must wait for the methods, not for window.pywebview
const bridged = () => typeof window.pywebview?.api?.state === 'function';
const ready = MOCK ? Promise.resolve() :
  new Promise(r => (bridged() ? r() : addEventListener('pywebviewready', r, { once: true })));
let API;
async function call(name, ...args) {
  await ready;
  API = API || (MOCK ? mockApi() : window.pywebview.api);
  return API[name](...args);
}


function say(el, text, kind = '') {
  el.textContent = text || '';
  el.className = `result ${kind}`;
}

// ── Pages ───────────────────────────────────────────────────────

const PAGES = ['styles', 'agents', 'pet', 'deck', 'device', 'account'];   // account: the 设置 SETUP page
let state = null;

window.showPage = function showPage(name) {
  if (!PAGES.includes(name) || (name === 'device' && !state?.buddy)) name = 'styles';
  for (const p of PAGES) $(`page-${p}`).hidden = p !== name;
  const main = document.querySelector('main');
  main.scrollTop = 0;   // each page starts at its top
  main.classList.toggle('main--split', name === 'styles');   // the styles page scrolls its own right column
  for (const a of document.querySelectorAll('.nav, .gear')) {
    if (a.dataset.page === name) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
  if (name === 'agents') loadAgents();
  if (name === 'deck') renderDeck();
  devicePolling(name === 'device');
};
addEventListener('hashchange', () => showPage(location.hash.slice(1)));

// Buddy (the board) only shows when the app runs with MIQIPET_BUDDY=1 (hardware.enabled()).
// The nav and page numbers close up over a hidden page.
function renderBuddy() {
  const on = Boolean(state?.buddy);
  const nav = document.querySelector('.nav[data-page="device"]');
  nav.hidden = !on;
  let n = 0;
  for (const p of PAGES) {
    const link = document.querySelector(`.nav[data-page="${p}"]`);
    if (!link || link.hidden) continue;   // 设置 is the SETUP button in the sidebar foot, not a numbered nav item
    const num = String(++n).padStart(2, '0');
    link.querySelector('.nav__num').textContent = num;
    const head = document.querySelector(`#page-${p} .page-head h1 b`);
    if (head) head.textContent = num;
  }
  if (!on && !$('page-device').hidden) location.hash = 'styles';
}

// ── Sidebar foot ────────────────────────────────────────────────
// The 设置 SETUP button (NEW when an update is offered), and a warning only when the daemon is down.

function renderHealth() {
  $('side-warn').hidden = Boolean(state.daemon);
}

// ── 样式 ────────────────────────────────────────────────────────
// Every style is built in (web/clawd.js carries all of the firmware's themes); its id is the theme's
// number as a string, and prefs keep the number. With a board connected the page can pick for the
// board instead (board:<id>, below).

let preview = null;
let selected = '1';
const previewSlot = { sig: null };
const petSlot = { sig: null };

const currentId = () => String(state.pet.theme);

// The styles page picks for the pet or, with a board connected, for the board (target "board"):
// the board's themes are built into its firmware (web/board/, from hardware.status()), and a choice
// is a cfg line. A board tile is "board:<id>"; on_board false means the board's firmware predates
// that theme (升级固件 on the 设备 page).
let target = 'pet';
let board = null;            // device_status()
let boardSig = '';
const boardAvailable = () => Boolean(state?.buddy && board && board.supported && (board.link === 'usb' || board.link === 'ble' || board.dev));
const boardCurrent = () => `board:${board?.dev?.theme ?? board?.settings?.theme ?? 1}`;
const targetCurrent = () => (target === 'board' ? boardCurrent() : currentId());

function styleById(id) {
  id = String(id);
  if (id.startsWith('board:')) {
    const t = board?.themes.find(x => `board:${x.id}` === id);
    return t ? { ...t, kind: 'board', id, themeId: t.id, num: String(t.id).padStart(2, '0'), thumb: t.squad, author: 'MiqiPet' } : null;
  }
  const t = state.themes.find(x => String(x.id) === id);
  return t ? { ...t, kind: 'builtin', id, themeId: t.id, num: String(t.id).padStart(2, '0'),
    thumb: t.squad?.file ? `/previews/${t.squad.file}` : null } : null;
}

const fallback = () => styleById(String(state.themes[0].id));

function onScreen(scr, s, slot) {
  if (!scr || !s || s.kind !== 'builtin' || slot.sig === s.id) return;
  slot.sig = s.id;
  scr.theme(s.themeId);
}

// A preview is a vertical strip of 240x240 frames; the still and the tiles show its first frame. Cut out
// on a canvas: WebKit lays a very tall image out wrong as a CSS background (theme 5's 432 frames,
// 240x103680, came out squashed to about 3/4 of the height, so the next frame showed below). The CSS
// background is set to the strip at once and replaced by the cut-out frame when it is ready
const firstFrames = new Map();   // strip url -> Promise of a data: URL (or the url itself on failure)
function firstFrame(url) {
  if (!firstFrames.has(url)) {
    firstFrames.set(url, (async () => {
      try {
        const img = new Image();
        img.src = url;
        await img.decode();
        const side = img.naturalWidth;
        if (!side || img.naturalHeight <= side) return url;   // a single frame: nothing to cut
        const c = document.createElement('canvas');
        c.width = c.height = side;
        const g = c.getContext('2d');
        g.imageSmoothingEnabled = false;
        g.drawImage(img, 0, 0, side, side, 0, 0, side, side);
        return c.toDataURL('image/png');
      } catch { return url; }
    })());
  }
  return firstFrames.get(url);
}

function setThumb(el, url) {
  el.dataset.thumb = url || '';
  el.style.backgroundImage = url ? `url("${url}")` : '';
  if (url) firstFrame(url).then(src => { if (el.dataset.thumb === url) el.style.backgroundImage = `url("${src}")`; });
}

// A Buddy style plays on the board, not in this page's wasm: its preview strip is the whole loop, so
// it is played frame by frame on a canvas over the still, at the strip's own rate (fps from
// hardware.status). One animation at a time; requestAnimationFrame pauses while the window is hidden
let stripPlay = 0;   // bumped to stop the running animation
function playStrip(url, fps) {
  const token = ++stripPlay;
  const box = $('preview-still');
  let canvas = box.querySelector('canvas');
  if (canvas) canvas.hidden = true;
  if (!url || !fps) return;
  const img = new Image();
  img.src = url;
  img.decode().then(() => {
    if (token !== stripPlay) return;
    const side = img.naturalWidth, frames = Math.floor(img.naturalHeight / side);
    if (!side || frames < 2) return;
    if (!canvas) {
      canvas = document.createElement('canvas');
      canvas.className = 'bezel__strip';
      box.append(canvas);
    }
    canvas.width = canvas.height = side;
    canvas.hidden = false;
    const g = canvas.getContext('2d');
    g.imageSmoothingEnabled = false;
    g.drawImage(img, 0, 0, side, side, 0, 0, side, side);   // the first frame now, not at the first animation tick
    const start = performance.now();
    let shown = 0;
    const tick = now => {
      if (token !== stripPlay) return;
      const i = Math.floor((now - start) / 1000 * fps) % frames;
      if (i !== shown) {
        g.drawImage(img, 0, i * side, side, side, 0, 0, side, side);
        shown = i;
      }
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }).catch(() => {});
}

function still(url, caption, fps = 0) {
  $('preview-still').hidden = !url;
  if (url) setThumb($('preview-still'), url);
  playStrip(url, fps);
  $('preview-caption').lastChild.textContent = caption;
}

function showBoardStyle(s) {
  const current = boardCurrent() === s.id;
  $('style-num').textContent = `ROM-${s.num}`;
  $('style-name').textContent = s.name;
  $('style-tagline').textContent = s.tagline || '';
  $('style-meta').textContent = tr('Buddy 固件自带');
  $('style-current').hidden = !current;
  const warn = $('style-warn');
  warn.hidden = s.on_board !== false;
  warn.textContent = tr('这块板子的固件还没有它');
  const apply = $('apply-style'), install = $('install-style');
  apply.hidden = false;
  apply.disabled = current || s.on_board === false;
  setText(apply, tr('用到 Buddy 上'));
  install.hidden = s.on_board !== false;
  install.disabled = false;
  setText(install, tr('去升级固件'));
  still(s.thumb, s.fps ? tr('Buddy 上的样式，播放的是录好的画面') : tr('Buddy 上的样式，显示的是预览图'), s.fps);
}

function showStyle(id) {
  const s = styleById(id) || fallback();
  if (s.kind === 'board') { showBoardStyle(s); return; }
  const current = currentId() === s.id;
  $('style-num').textContent = `ROM-${s.num}`;
  $('style-name').textContent = s.name;
  $('style-tagline').textContent = s.tagline || '';
  $('style-meta').textContent = tr('作者 MiqiPet');
  $('style-current').hidden = !current;
  $('style-warn').hidden = true;
  const apply = $('apply-style');
  apply.hidden = false;
  apply.disabled = current;
  setText(apply, tr('用这个样式'));
  $('install-style').hidden = true;
  still(null, tr('固件真实画面，正在播放示例'));
  onScreen(preview, s, previewSlot);
}

let shownNow = null;
// WebKit drops a click when the node under the pointer at mousedown is gone by mouseup: replacing a
// button's text node while it is being pressed (a blur handler re-rendering, say) loses the click
function setText(el, text) { if (el.textContent !== text) el.textContent = text; }
function show(id) { shownNow = String(id); showStyle(id); }

function makeTile(s) {
  const tile = document.createElement('div');
  tile.className = 'tile';
  tile.setAttribute('role', 'radio');
  tile.tabIndex = 0;
  tile.dataset.id = s.id;
  tile.setAttribute('aria-checked', String(s.id === selected));
  const thumb = document.createElement('div');
  thumb.className = 'tile__thumb';
  if (s.thumb) setThumb(thumb, s.thumb);
  const name = document.createElement('p');
  name.className = 'tile__name';
  const num = document.createElement('b');
  num.textContent = s.num;
  name.append(num, s.name);
  name.title = s.name;
  const tag = document.createElement('p');
  tag.className = 'tile__tag';
  tile.append(thumb, name, tag);
  tile.addEventListener('mouseenter', () => show(s.id));
  tile.addEventListener('mouseleave', () => { if (shownNow !== selected) show(selected); });
  tile.addEventListener('focus', () => show(s.id));      // keyboard: tabbing through tiles previews them too
  tile.addEventListener('blur', () => { if (shownNow !== selected) show(selected); });   // see setText
  tile.addEventListener('click', () => select(s.id));
  tile.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(s.id); } });
  return tile;
}

function renderTiles() {
  const box = $('tiles');
  box.textContent = '';
  for (const t of state.themes) box.append(makeTile(styleById(String(t.id))));
  renderTileTags();
}

function renderTileTags() {
  for (const tile of document.querySelectorAll('.tile')) {
    const id = tile.dataset.id;
    const cur = id.startsWith('board:') ? boardCurrent() : currentId();
    let text = '', cls = '';
    if (id === cur) text = tr('正在使用');
    else if (id.startsWith('board:') && styleById(id)?.on_board === false) [text, cls] = [tr('要升级固件'), 'warn'];
    const tag = tile.querySelector('.tile__tag');
    tag.textContent = text;
    tag.className = `tile__tag ${cls}`;
  }
}

function select(id) {
  selected = String(id);
  for (const tile of document.querySelectorAll('.tile')) tile.setAttribute('aria-checked', String(tile.dataset.id === selected));
  say($('style-result'), '');
  show(selected);
}

function renderBoard() {
  const show = boardAvailable();
  $('style-target').hidden = !show;
  if (!show && target === 'board') setTarget('pet');
  for (const b of $('style-target').children) b.setAttribute('aria-pressed', String(b.dataset.v === target));
  const sig = JSON.stringify(board?.themes || []);
  if (sig !== boardSig) {
    boardSig = sig;
    const box = $('board-tiles');
    box.textContent = '';
    for (const t of board?.themes || []) box.append(makeTile(styleById(`board:${t.id}`)));
  }
  const note = $('board-note');
  if (board && !board.dev && board.link !== 'none') note.textContent = tr('这块板子的固件不会报告自己有哪些样式：到「Buddy」页升级一次固件就能看到');
  else if (board?.themes.some(t => t.on_board === false)) note.textContent = tr('标着「要升级固件」的样式这块板子还没有，到「Buddy」页升级固件后就能用');
  else note.textContent = '';
}

function setTarget(t) {
  target = t;
  $('styles-board').hidden = t !== 'board';
  $('styles-pet').hidden = t === 'board';
  for (const b of $('style-target').children) b.setAttribute('aria-pressed', String(b.dataset.v === t));
  select(targetCurrent());
}
for (const b of $('style-target').children) b.addEventListener('click', () => { if (b.dataset.v !== target) setTarget(b.dataset.v); });

$('install-style').addEventListener('click', () => {
  if (styleById(selected)?.kind === 'board') location.hash = 'device';   // 去升级固件
});

$('apply-style').addEventListener('click', async () => {
  const s = styleById(selected);
  if (s?.kind === 'board') {
    const reply = await call('device_settings', { theme: s.themeId });
    say($('style-result'), reply.ok ? tr('Buddy 换成了「{0}」', s.name) : reply.explain, reply.ok ? 'ok' : 'warn');
    board = await call('device_status');
    renderBoard();
    renderTileTags();
    show(selected);
    return;
  }
  if (!s) return;
  const reply = await call('set_pet', 'theme', s.themeId);
  if (reply && reply.ok === false) say($('style-result'), reply.explain || tr('换不了这个样式'), 'bad');
  else say($('style-result'), tr('桌面宠物换成了「{0}」', s.name), 'ok');
  await refresh();
});

// ── 工具接入 ────────────────────────────────────────────────────

const HOOKED = { found: [tr('已接入'), 'chip--green'], absent: [tr('未接入'), 'chip--grey'], unknown: [tr('未知'), 'chip--grey'],
  elsewhere: [tr('接的是别处的仓库'), 'chip--yellow'] };
const VERB = { install: tr('接入'), update: tr('更新'), remove: tr('移除') };

async function loadAgents() {
  renderAgents(await call('agents'));
}

function renderAgents(list) {
  const box = $('agents');
  box.textContent = '';
  if (!list.length) {   // app.py found no hook/ folder (core.HOOK)
    const note = document.createElement('p');
    note.className = 'note';
    note.textContent = tr('工具接入的组件没找到，请重新安装 MiqiPet。');
    box.append(note);
  }
  for (const a of list) box.append(agentRow(a));
}

function agentRow(a) {
  const row = $('agent-row').content.firstElementChild.cloneNode(true);
  row.dataset.installed = String(a.installed);
  row.dataset.id = a.id;
  setAgentIcon(row.querySelector('.agent__icon'), a);
  row.querySelector('.agent__title').textContent = a.name;
  const chip = row.querySelector('.agent__chip');
  if (a.installed) {
    const [label, cls] = HOOKED[a.hooked?.state] || HOOKED.unknown;
    chip.textContent = a.id === 'deepseek' && a.hooked?.state === 'found' ? tr('已接入 {0}', a.hooked.detail) : label;
    chip.classList.add(cls);
  } else {
    chip.textContent = tr('没有检测到');
    chip.classList.add('chip--grey');
  }
  if (a.outdated) {
    const nw = row.querySelector('.agent__new');
    nw.hidden = false;
    nw.textContent = tr('有新版本 {0}', a.latest);
  }
  const sub = row.querySelector('.agent__sub');   // where the tool lives is nothing the user asked for
  sub.textContent = a.installed ? '' : tr('没有检测到 {0}', a.name);
  sub.hidden = !sub.textContent;
  const note = row.querySelector('.agent__note');
  note.textContent = [a.hooked?.note, a.installed ? a.steps : ''].filter(Boolean).join(' · ');
  if (a.warn_steps && a.installed) note.classList.add('warn');
  const actions = row.querySelector('.agent__actions');
  if (a.id === 'deepseek' && a.url && a.installed) {
    const box = document.createElement('div');
    box.className = 'agent__url';
    const span = document.createElement('span');
    span.textContent = a.url;
    span.title = a.url;
    const copy = document.createElement('button');
    copy.className = 'btn';
    copy.textContent = tr('复制地址');
    copy.addEventListener('click', async () => { await call('copy', a.url); copy.textContent = tr('已复制'); setTimeout(() => (copy.textContent = tr('复制地址')), 1500); });
    box.append(span, copy);
    actions.append(box);
  }
  for (const action of a.actions || []) actions.append(actionButton(a, action, row));
  return row;
}

function actionButton(a, action, row) {
  const btn = document.createElement('button');
  btn.className = `btn ${action === 'install' || (action === 'update' && a.hooked?.state === 'elsewhere') ? 'btn--primary' : ''}`;
  btn.textContent = action === 'update' && a.hooked?.state === 'elsewhere' ? tr('更新到本仓库') : VERB[action];
  let armed = null;
  btn.addEventListener('click', async () => {
    if (action === 'remove' && !armed) {   // a second click within 3 s, no dialog
      btn.classList.add('btn--danger');
      btn.textContent = tr('确认移除？3 秒内再点一次');
      armed = setTimeout(() => { armed = null; btn.classList.remove('btn--danger'); btn.textContent = VERB.remove; }, 3000);
      return;
    }
    clearTimeout(armed);
    for (const b of row.querySelectorAll('button')) b.disabled = true;
    btn.textContent = tr('正在{0}…', VERB[action]);
    const reply = await call('agent_do', a.id, action);
    const fresh = reply.agent ? agentRow(reply.agent) : row;
    const out = fresh.querySelector('.agent__output');
    out.textContent = reply.output || '';
    out.hidden = reply.ok || !reply.output;   // failures stay open; a success only says so
    const res = document.createElement('p');
    res.className = `agent__result result ${reply.ok ? 'ok' : 'bad'}`;
    res.textContent = reply.ok ? tr('{0}完成{1}', VERB[action], reply.agent?.steps ? tr('。') + reply.agent.steps : '') : tr('{0}没成功，看下面的输出', VERB[action]);
    fresh.querySelector('.agent__text').append(res);
    row.replaceWith(fresh);
  });
  return btn;
}

// ── 桌面宠物 ────────────────────────────────────────────────────

let petPreview = null;

function renderPet() {
  const p = state.pet;
  for (const sw of document.querySelectorAll('[data-pref]')) sw.checked = Boolean(p[sw.dataset.pref]);
  for (const b of $('pet-scale').children) b.setAttribute('aria-pressed', String(Number(b.dataset.v) === p.scale));
  for (const b of $('pet-level').children) b.setAttribute('aria-pressed', String(b.dataset.v === p.level));
  for (const b of $('lang').children) b.setAttribute('aria-pressed', String(b.dataset.v === (p.lang || 'auto')));
  const fullscreenRow = document.querySelector('[data-pref="fullscreen"]')?.closest('label');
  const tray = state.platform !== 'darwin';   // Windows and Linux: a tray icon, work areas without the taskbar / panels
  if (fullscreenRow) fullscreenRow.hidden = tray;   // a topmost window already shows over full-screen apps there
  if (tray) $('snap-more-note').textContent = state.platform === 'win32' ? tr('拖到顶边附近也会贴上去（任务栏一直会让开）') : tr('拖到顶边附近也会贴上去（面板和程序坞一直会让开）');
  $('login-item').checked = state.login;
  $('notify-denied').hidden = !(p.notify && state.notify_permission === 'denied');
  $('precise-jump-row').hidden = state.platform !== 'darwin';   // jump.py's window search is macOS's Accessibility API
  $('ax-denied').hidden = !(state.platform === 'darwin' && p.precise_jump && state.ax_trusted === false);
  const s = styleById(currentId()) || fallback();
  $('pet-caption').textContent = tr('和桌面上的宠物一样：「{0}」，在「样式」页换', s.name);
  onScreen(petPreview, s, petSlot);
}

for (const sw of document.querySelectorAll('[data-pref]')) {
  sw.addEventListener('change', async () => {
    await call('set_pet', sw.dataset.pref, sw.checked);
    await refresh();
    if (sw.dataset.pref === 'precise_jump') {   // turning it on: say plainly what it needs and what happens next
      if (!sw.checked) say($('pet-result'), tr('已关闭精确跳到窗口：点会话仍会跳到终端，多个窗口时不再挑具体哪一个'));
      else if (state.ax_trusted) say($('pet-result'), tr('已打开精确跳到窗口：MiqiPet 已经有辅助功能权限，点会话会切到它所在的窗口'), 'ok');
      else say($('pet-result'), tr('已打开精确跳到窗口。macOS 会弹框请求「辅助功能」权限：点「打开系统设置」，把 MiqiPet 的开关打开后生效'), 'warn');
    }
  });
}
$('open-ax-settings').addEventListener('click', async () => {
  const reply = await call('open_accessibility_settings');
  if (!reply.ok) say($('pet-result'), reply.explain || tr('请在系统设置的「隐私与安全性 → 辅助功能」里打开 MiqiPet'), 'bad');
});
$('open-notify-settings').addEventListener('click', async () => {
  const reply = await call('open_notification_settings');
  if (!reply.ok) say($('pet-result'), reply.explain, 'bad');
});
// Back from System Settings: ask again (twice, the app's own answer arrives a moment after the first)
window.addEventListener('focus', async () => { await refresh(); setTimeout(refresh, 800); });
for (const b of $('pet-scale').children) {
  b.addEventListener('click', async () => { await call('set_pet', 'scale', Number(b.dataset.v)); await refresh(); });
}
for (const b of $('pet-level').children) {
  b.addEventListener('click', async () => { await call('set_pet', 'level', b.dataset.v); await refresh(); });
}
// The app loads its pages again in the new language (i18n.reload); with sample data this page does it itself
for (const b of $('lang').children) {
  b.addEventListener('click', async () => {
    await call('set_pet', 'lang', b.dataset.v);
    if (MOCK) i18n.reload(b.dataset.v === 'auto' ? (navigator.language.startsWith('zh') ? 'zh' : 'en') : b.dataset.v);
    await refresh();
  });
}
$('login-item').addEventListener('change', async () => {
  const reply = await call('set_login', $('login-item').checked);
  say($('pet-result'), reply.ok ? (reply.enabled ? tr('下次登录时会自动启动') : tr('已取消登录时启动')) : reply.explain, reply.ok ? 'ok' : 'bad');
  await refresh();
});
$('pet-home').addEventListener('click', async () => {
  await call('move_pet_home');
  say($('pet-result'), tr('已移回右下角'), 'ok');
});

// ── 统一街机风下拉框 ────────────────────────────────────────────
const arcadeSelects = new Map();

function closeArcadeSelects(exceptId = null) {
  for (const [id, ctrl] of arcadeSelects) {
    if (id !== exceptId) ctrl.close();
  }
}

function initArcadeSelect(id, { onSelect, onBeforeOpen } = {}) {
  const wrap = $(id);
  const btn = $(`${id}-btn`);
  const labelEl = $(`${id}-label`);
  const menu = $(`${id}-menu`);
  const fmt = o => (o.meta ? tr('{0}（{1}）', o.name, o.meta) : o.name);
  const ctrl = {
    open() {
      closeArcadeSelects(id);
      menu.dataset.sig = '';
      if (onBeforeOpen) onBeforeOpen();
      const spaceBelow = window.innerHeight - btn.getBoundingClientRect().bottom;
      wrap.classList.toggle('is-up', spaceBelow < 190);
      menu.hidden = false;
      wrap.classList.add('is-open');
      btn.setAttribute('aria-expanded', 'true');
    },
    close(restoreFocus = false) {
      if (menu.hidden) return;
      menu.hidden = true;
      wrap.classList.remove('is-open', 'is-up');
      btn.setAttribute('aria-expanded', 'false');
      if (restoreFocus) btn.focus();
    },
    isOpen() { return !menu.hidden; },
    sync(opts, value) {
      const active = opts.find(o => o.value === value) || opts[0];
      if (active) setText(labelEl, fmt(active));
      const sig = JSON.stringify({ opts, value });
      if (menu.dataset.sig === sig || !menu.hidden) return;
      menu.dataset.sig = sig;
      menu.replaceChildren(...opts.map(o => {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'arcade-select__opt';
        item.setAttribute('role', 'option');
        item.setAttribute('aria-selected', String(o.value === value));
        const nm = document.createElement('span');
        nm.className = 'arcade-select__opt-name';
        nm.textContent = o.name;
        item.append(nm);
        if (o.meta) {
          const mt = document.createElement('span');
          mt.className = 'arcade-select__opt-meta';
          mt.textContent = o.meta;
          item.append(mt);
        }
        item.addEventListener('click', async () => {
          setText(labelEl, fmt(o));
          menu.dataset.sig = '';
          ctrl.close();
          if (onSelect) await onSelect(o);
        });
        return item;
      }));
    },
  };
  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    if (ctrl.isOpen()) ctrl.close();
    else ctrl.open();
  });
  arcadeSelects.set(id, ctrl);
  return ctrl;
}

document.addEventListener('click', (e) => {
  for (const [id, ctrl] of arcadeSelects) {
    if (ctrl.isOpen() && !$(id).contains(e.target)) ctrl.close();
  }
});
document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  let closed = false;
  for (const [, ctrl] of arcadeSelects) {
    if (ctrl.isOpen()) {
      ctrl.close(true);
      closed = true;
    }
  }
  if (!closed && state?.deck?.preview) toggleDeckPreview();
});

// ── 副屏看板 ────────────────────────────────────────────────────

const ORIENT_LABEL = { landscape: tr('横屏'), portrait: tr('竖屏'), ultrawide: tr('超宽条屏') };
let deckMapSig = '';

function renderDeck() {
  if (!state) return;
  const p = state.pet || {};
  const d = state.deck || { displays: [], active: false, preview: false, reason: 'off', target_id: null, target_name: null, has_secondary: false };
  const displays = Array.isArray(d.displays) ? d.displays : [];

  // Status chip
  const chip = $('deck-status-chip');
  let chipText = tr('未开启');
  let chipCls = 'chip chip--grey';
  if (d.preview) { chipText = tr('主屏预览中'); chipCls = 'chip chip--yellow'; }
  else if (d.active) { chipText = tr('运行中 · {0}', d.target_name || tr('副屏')); chipCls = 'chip chip--green'; }
  else if (d.reason === 'waiting_screen') { chipText = tr('等待副屏接入'); chipCls = 'chip chip--yellow'; }
  else if (p.deck_auto) { chipText = tr('自动待命'); chipCls = 'chip'; }
  setText(chip, chipText);
  chip.className = chipCls;

  // Display count & concise banner
  setText($('deck-count'), tr('{0} 块显示器', displays.length) + (d.has_secondary ? '' : tr('（未接副屏）')));
  const banner = $('deck-banner');
  if (d.preview) {
    setText(banner, tr('正在主屏临时预览，按 Esc 可退出。'));
    banner.dataset.tone = 'ok';
  } else if (d.active) {
    setText(banner, tr('正在「{0}」上显示。', d.target_name || tr('副屏')));
    banner.dataset.tone = 'ok';
  } else if (d.reason === 'waiting_screen') {
    setText(banner, tr('已开启，等待目标副屏接入。'));
    banner.dataset.tone = 'warn';
  } else if (p.deck_auto && !d.has_secondary) {
    setText(banner, tr('接入副屏后将自动显示。'));
    banner.dataset.tone = '';
  } else if (d.reason === 'auto_dismissed') {
    setText(banner, tr('已手动隐藏，重新插拔副屏或打开开关后恢复。'));
    banner.dataset.tone = '';
  } else {
    setText(banner, d.has_secondary ? tr('点击上方显示器可切换目标屏幕。') : tr('当前未连接副屏，可点「主屏预览」查看效果。'));
    banner.dataset.tone = '';
  }

  // Unified custom arcade dropdown for target screen
  const opts = [{ value: 'secondary', name: tr('自动选择副屏'), meta: d.has_secondary ? '' : tr('待连接') }];
  for (const m of displays) {
    const [,, w, h] = m.bounds;
    const role = m.primary ? tr('主屏') : tr('副屏');
    opts.push({ value: m.id, name: m.name, meta: `${role} · ${w}×${h} ${ORIENT_LABEL[m.orientation] || ''}`.trim() });
  }
  const curTarget = p.deck_screen || 'secondary';
  const effectiveVal = curTarget === 'primary' && displays[0] ? displays[0].id : curTarget;
  if (curTarget !== 'secondary' && curTarget !== 'primary' && !displays.some(m => m.id === curTarget)) {
    opts.push({ value: curTarget, name: tr('已保存的副屏'), meta: tr('未连接') });
  }
  deckScreenSelect.sync(opts, effectiveVal);

  // Level buttons & immersive wording
  for (const b of $('deck-level').children) {
    b.setAttribute('aria-pressed', String(b.dataset.v === (p.deck_level || 'normal')));
  }
  if (state.platform !== 'darwin') {
    setText($('deck-immersive-note'), tr('副屏置顶时覆盖任务栏与面板'));
  }
  const previewLabel = d.preview ? tr('■ 关闭预览') : tr('▶ 主屏预览');
  setText($('deck-preview-btn'), previewLabel);
  setText($('deck-preview-top'), previewLabel);

  // Interactive multi-monitor topology map
  const mapW = $('deck-map')?.clientWidth || 0;
  const mapSig = JSON.stringify({ displays, curTarget, targetId: d.target_id, active: d.active, preview: d.preview, mapW });
  if (mapSig !== deckMapSig) {
    deckMapSig = mapSig;
    renderDeckMap(displays, curTarget, d);
  }
}

function renderDeckMap(displays, curTarget, deckState) {
  const map = $('deck-map');
  if (!displays.length) {
    map.replaceChildren();
    return;
  }
  const boxes = displays.map(m => ({ ...m, rect: m.bounds }));
  // When only primary exists, place a dashed secondary placeholder next to it so the map communicates the concept
  const ghost = displays.length === 1 ? {
    id: '__ghost__',
    name: tr('等待副屏接入'),
    primary: false,
    ghost: true,
    orientation: 'landscape',
    rect: [displays[0].bounds[0] + displays[0].bounds[2] + 120, displays[0].bounds[1],
      Math.round(displays[0].bounds[2] * 0.9), Math.round(displays[0].bounds[3] * 0.9)],
  } : null;
  const all = ghost ? [...boxes, ghost] : boxes;

  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const m of all) {
    const [x, y, w, h] = m.rect;
    minX = Math.min(minX, x);
    minY = Math.min(minY, y);
    maxX = Math.max(maxX, x + w);
    maxY = Math.max(maxY, y + h);
  }
  const spanW = Math.max(1, maxX - minX);
  const spanH = Math.max(1, maxY - minY);
  const pad = 18;
  const availW = Math.max(260, (map.clientWidth || 720) - pad * 2);
  const availH = Math.max(120, (map.clientHeight || 196) - pad * 2);
  const scale = Math.min(availW / spanW, availH / spanH);
  const offsetX = pad + (availW - spanW * scale) / 2;
  const offsetY = pad + (availH - spanH * scale) / 2;

  const autoSecondary = displays.find(m => !m.primary);
  const selectedId = curTarget === 'secondary' ? (autoSecondary?.id || '__ghost__')
    : curTarget === 'primary' ? displays[0]?.id : curTarget;

  const nodes = all.map(m => {
    const [x, y, w, h] = m.rect;
    const left = Math.round(offsetX + (x - minX) * scale);
    const top = Math.round(offsetY + (y - minY) * scale);
    const width = Math.max(116, Math.round(w * scale));
    const height = Math.max(66, Math.round(h * scale));
    const el = document.createElement(m.ghost ? 'div' : 'button');
    el.className = 'deck-mon' + (m.ghost ? ' deck-mon--ghost' : '');
    if (!m.ghost) el.type = 'button';
    el.style.left = `${left}px`;
    el.style.top = `${top}px`;
    el.style.width = `${width}px`;
    el.style.height = `${height}px`;

    const isSelected = !m.ghost && m.id === selectedId;
    const isActive = !m.ghost && deckState.active && deckState.target_id === m.id;
    if (!m.ghost) {
      el.setAttribute('role', 'radio');
      el.setAttribute('aria-checked', String(isSelected));
    }
    if (isActive) el.classList.add('is-active');

    const topRow = document.createElement('div');
    topRow.className = 'deck-mon__top';
    const role = document.createElement('span');
    role.className = 'deck-mon__role';
    role.textContent = m.ghost ? tr('副屏') : m.primary ? tr('主屏') : tr('副屏 {0}', m.index + 1);
    topRow.append(role);
    if (m.ghost) {
      const badge = document.createElement('span');
      badge.className = 'deck-mon__badge deck-mon__badge--standby';
      badge.textContent = tr('待接入');
      topRow.append(badge);
    } else if (isActive || isSelected) {
      const badge = document.createElement('span');
      badge.className = 'deck-mon__badge';
      badge.textContent = isActive ? (deckState.preview ? tr('预览中') : tr('显示中')) : tr('目标');
      topRow.append(badge);
    }

    const name = document.createElement('div');
    name.className = 'deck-mon__name';
    name.textContent = m.name;

    const size = document.createElement('div');
    size.className = 'deck-mon__size';
    size.textContent = m.ghost ? tr('外接屏 · 随航 · 小副屏') : `${m.bounds[2]}×${m.bounds[3]} · ${ORIENT_LABEL[m.orientation] || ''}`;

    el.append(topRow, name, size);
    if (!m.ghost) {
      el.addEventListener('click', async () => {
        await call('set_pet', 'deck_screen', m.id);
        say($('deck-result'), tr('目标屏幕已设为「{0}」', m.name), 'ok');
        await refresh();
      });
    }
    return el;
  });
  map.replaceChildren(...nodes);
}

const deckScreenSelect = initArcadeSelect('deck-screen', {
  onBeforeOpen: () => renderDeck(),
  onSelect: async (o) => {
    if (state?.pet) state.pet.deck_screen = o.value;
    await call('set_pet', 'deck_screen', o.value);
    await refresh();
  },
});
for (const b of $('deck-level').children) {
  b.addEventListener('click', async () => {
    await call('set_pet', 'deck_level', b.dataset.v);
    await refresh();
  });
}
$('deck-rescan').addEventListener('click', async () => {
  const info = await call('displays');
  if (info && state) {
    state.deck = info;
    deckMapSig = '';
    renderDeck();
    say($('deck-result'), tr('已检测到 {0} 块显示器', info.displays.length), 'ok');
  }
});
async function toggleDeckPreview() {
  const want = !state?.deck?.preview;
  const reply = await call('deck_preview', want);
  if (reply?.deck && state) state.deck = reply.deck;
  say($('deck-result'), want ? tr('已在主屏打开临时预览（按 Esc 随时退出）') : tr('已关闭主屏预览'), 'ok');
  await refresh();
}
$('deck-preview-btn').addEventListener('click', toggleDeckPreview);
$('deck-preview-top').addEventListener('click', toggleDeckPreview);
$('deck-open-styles').addEventListener('click', () => { location.hash = 'styles'; showPage('styles'); });

// ── 设备 ────────────────────────────────────────────────────────
// The board, through hardware.py and the daemon: polled every 2 s while this page is open (every
// second while flashing). Settings go out as cfg lines; the board has no way to confirm them
// except its own on-screen toast, so what shows here is what was last sent (config.json last_sent).

let device = null;
let devicePoll = null;
let devicePollMs = 0;   // the running poll's period: 2000, or 1000 while flashing (setInterval's id is a number)
const LINK = { usb: [tr('已连接 · USB'), 'chip--green'], ble: [tr('已连接 · 蓝牙'), 'chip--green'],
  released: [tr('正在烧录'), 'chip--yellow'], none: [tr('没有连接'), 'chip--grey'] };
const FLASH_STAGE = { writing: tr('写入中'), restarting: tr('重启板子'), done: tr('烧录完成'), error: tr('烧录失败') };

function devicePolling(on) {
  clearInterval(devicePoll);
  devicePoll = null;
  devicePollMs = 0;
  if (!on) return;
  loadDevice();
  devicePollEvery(2000);
}

async function loadDevice() {
  device = await call('device_status');
  renderDevice();
}

function renderDevice() {
  if (!device) return;
  const d = device;
  $('dev-old').hidden = !d.daemon || d.supported;
  const [text, cls] = d.daemon ? LINK[d.link] || LINK.none : [tr('后台没有运行'), 'chip--grey'];
  setText($('dev-link'), text);
  $('dev-link').className = `chip ${cls}`;
  setText($('dev-link-detail'), d.link === 'usb' ? d.port || '' : d.link === 'ble' ? tr('蓝牙不能烧录固件，要烧录请插 USB 线')
    : d.link === 'released' ? tr('后台暂时放开了串口') : tr('插上 USB 线；或让板子在附近通电，会自动走蓝牙'));

  const portOpts = [
    { value: '', name: tr('自动'), meta: '' },
    ...d.ports.map(p => ({
      value: p.device,
      name: p.device,
      meta: p.espressif ? 'ESP32' : (p.description || ''),
    })),
  ];
  if (d.serial_port && !d.ports.some(p => p.device === d.serial_port)) {
    portOpts.push({ value: d.serial_port, name: d.serial_port, meta: tr('未连接') });
  }
  devPortSelect.sync(portOpts, d.serial_port || '');

  const live = d.dev || {};
  const rotation = live.rotation ?? d.settings.rotation;
  const brightness = live.brightness ?? d.settings.brightness;
  for (const b of $('dev-rotation').children) b.setAttribute('aria-pressed', String(Number(b.dataset.v) === rotation));
  for (const b of $('dev-brightness').children) b.setAttribute('aria-pressed', String(Number(b.dataset.v) === brightness));
  setText($('dev-brightness-text'), tr('现在 {0}%{1}', brightness, d.dev ? '' : tr('（上次发的）')));

  setText($('dev-fw'), d.dev ? d.dev.fw : d.link === 'usb' ? tr('旧固件') : '—');
  setText($('dev-fw-detail'), d.dev ? tr('芯片 {0}', d.dev.chip) : d.link === 'usb' ? tr('这版固件不会报版本，烧录一次就有了') : tr('连上 Buddy 后显示'));

  const f = d.flash;
  const flashing = ['writing', 'restarting'].includes(f.stage);
  $('dev-progress-row').hidden = f.stage === 'idle';
  $('dev-progress').value = f.stage === 'done' ? 100 : f.pct;
  setText($('dev-progress-text'), `${FLASH_STAGE[f.stage] || ''}${f.version ? ` · ${f.version}` : ''}${f.message && f.stage === 'error' ? tr('：{0}', f.message) : ''}`);
  $('dev-flash-file').disabled = flashing || d.link === 'ble';
  if (devicePoll) devicePollEvery(flashing ? 1000 : 2000);
}

function devicePollEvery(ms) {
  if (devicePoll && devicePollMs === ms) return;
  clearInterval(devicePoll);
  devicePoll = setInterval(loadDevice, ms);
  devicePollMs = ms;
}

async function sendDevice(changes) {
  const r = await call('device_settings', changes);
  say($('dev-result'), r.ok ? tr('已发给 Buddy，屏幕上会提示 3 秒') : r.explain, r.ok ? 'ok' : 'warn');
  await loadDevice();
}
for (const b of $('dev-rotation').children) b.addEventListener('click', () => sendDevice({ rotation: Number(b.dataset.v) }));
for (const b of $('dev-brightness').children) b.addEventListener('click', () => sendDevice({ brightness: Number(b.dataset.v) }));
const devPortSelect = initArcadeSelect('dev-port', {
  onBeforeOpen: () => renderDevice(),
  onSelect: async (o) => {
    if (device) device.serial_port = o.value || null;
    const r = await call('device_port', o.value || null);
    say($('dev-result'), r.ok ? tr('已切换串口') : r.explain, r.ok ? 'ok' : 'warn');
    await loadDevice();
  },
});
$('dev-test').addEventListener('click', async () => {
  const r = await call('device_test');
  say($('dev-result'), r.ok ? tr('测试小人出发了（桌面宠物上也会出现）') : r.explain, r.ok ? 'ok' : 'warn');
});
$('dev-flash-file').addEventListener('click', async () => {
  const r = await call('device_flash_file');
  if (!r.ok && !r.cancelled) say($('dev-result'), r.explain, 'bad');
  await loadDevice();
});

// Dropping a file anywhere in the window must not navigate the web view to it
for (const type of ['dragover', 'drop']) document.addEventListener(type, (e) => { if (e.dataTransfer?.types?.includes('Files')) e.preventDefault(); });

// ── 更新 ────────────────────────────────────────────────────────
// updater.py's state machine: idle → checking → available → downloading → ready → (relaunch) / error.
// The page only shows update_status() and polls it while something is going on.

let updatePoll = null;

function renderUpdate(u) {
  if (!u) return;
  state.update = u;
  $('app-version').textContent = `v${u.current || state.version || '—'}`;
  const busy = u.state === 'checking' || u.state === 'downloading';
  const offered = Boolean(u.version) && ['available', 'downloading', 'ready', 'error'].includes(u.state);
  $('gear-dot').hidden = !offered;
  const chip = $('update-chip');
  chip.hidden = !offered;
  chip.textContent = offered ? tr('有新版本 {0}', u.version) : '';
  $('update-check').disabled = busy;
  $('update-check').textContent = u.state === 'checking' ? tr('正在检查…') : tr('检查更新');
  const install = $('update-install');
  install.hidden = !(offered && u.has_zip && !busy);
  install.textContent = u.state === 'ready' ? tr('安装并重启') : u.state === 'error' ? tr('重试下载并安装') : tr('下载并安装');
  install.disabled = !u.can_install && u.state === 'ready';
  $('update-page').hidden = !(offered && u.url && !u.has_zip);
  $('update-progress').hidden = u.state !== 'downloading';
  $('update-bar').style.width = `${u.pct || 0}%`;
  const text = {
    idle: u.checked_at ? tr('已是最新版本') : '',
    checking: tr('正在向服务器查询最新版本…'),
    available: u.has_zip ? tr('可以更新到 {0}：点「下载并安装」，装好后 MiqiPet 会自动重新打开', u.version) : tr('可以更新到 {0}，这个版本没有自动安装包，请到下载页手动安装', u.version),
    downloading: tr('正在下载 {0}… {1}%', u.version, u.pct),
    ready: u.error || tr('{0} 已下载并校验，点「安装并重启」完成更新', u.version),
    error: u.error || tr('更新失败'),
  }[u.state] || '';
  say($('update-result'), text, u.state === 'error' ? 'bad' : u.state === 'idle' && u.checked_at ? 'ok' : u.state === 'ready' && u.error ? 'warn' : '');
  const notes = $('update-notes');
  notes.hidden = !(offered && u.notes);
  $('update-title').textContent = tr('{0} 更新说明', u.version);
  $('update-notes-text').textContent = u.notes || '';
  $('update-hint').textContent = !u.can_install ? tr('源码运行的检出不会自动更新，这里只能检查和下载') : '';
  clearTimeout(updatePoll);
  updatePoll = null;
  if (busy) updatePoll = setTimeout(async () => renderUpdate(await call('update_status')), 700);   // ready/error only change on a click; refresh() (4 s) covers those
}

$('update-check').addEventListener('click', async () => renderUpdate(await call('update_check')));
$('update-install').addEventListener('click', async () => renderUpdate(await call('update_install')));
$('update-page').addEventListener('click', () => call('open_update_page'));
$('open-source').addEventListener('click', async () => {
  const reply = await call('open_source_page');
  if (!reply.ok) say($('update-result'), reply.explain || tr('打不开浏览器'), 'bad');
});

// ── Start ───────────────────────────────────────────────────────

async function refresh() {
  state = await call('state');
  board = state.buddy ? await call('device_status') : null;
  renderBuddy();
  renderBoard();
  renderHealth();
  renderPet();
  renderDeck();
  renderTileTags();
  if (!updatePoll) renderUpdate(state.update);   // while the page polls the updater itself, it has fresher data
  if (!styleById(selected)) select(targetCurrent());
  else show(shownNow ?? selected);
}

state = await call('state');
renderBuddy();
selected = currentId();
renderTiles();
await refresh();
showPage(location.hash.slice(1));
// The first-run guide (onboarding.js): over the whole window until it is finished or skipped
const onboard = () => openOnboarding({ call, state: () => state, refresh, goto: page => { location.hash = page; showPage(page); } });
$('onb-replay').addEventListener('click', onboard);
if (!state.pet.onboarded) onboard();

// Two live screens: the big style preview and the pet specimen, both playing the demo
preview = await createScreen($('preview'));
playScene(preview, 'demo.ndjson');
show(selected);
petPreview = await createScreen($('pet-preview'));
playScene(petPreview, 'demo.ndjson');
renderPet();

setInterval(refresh, 4000);
