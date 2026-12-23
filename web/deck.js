// MiqiPet Command Deck (Mission Control Fusion):
// Scheme A (3-column Mission Control: pet stage + 12m pulse / session matrix / live event feed)
// + Scheme B (per-session 15-minute colored activity ribbon)
// + Scheme C (auto single-session or manual Focus Cockpit with speed spectrum & bottom Fleet Dock).
import { createScreen } from './screen.js';

const $ = (id) => document.getElementById(id);
const api = () => window.pywebview && window.pywebview.api;

const STATE_TEXT = {
  idle: tr('待命'),
  thinking: tr('思考中'),
  working: tr('干活中'),
  waiting: tr('等你批准'),
  done: tr('完成'),
  error: tr('出错了'),
  sleeping: tr('睡着了'),
};

// A line's state as the page keeps it: one of the protocol's, else '' (a line with a state the
// page does not know changes nothing). Lines come from whatever wrote to the daemon: what is kept of
// them is checked here, and what is shown of them goes through textContent or escapeHtml()
const knownState = (value) => (typeof value === 'string' && Object.prototype.hasOwnProperty.call(STATE_TEXT, value) ? value : '');

const LEVEL_TEXT = { normal: tr('普通'), desktop: tr('贴桌面'), top: tr('置顶') };

const SRC_INFO = {
  CC: { name: 'Claude Code', icon: 'icons/claude_code.svg' },
  CX: { name: 'Codex', icon: 'icons/codex.svg' },
  CU: { name: 'Cursor', icon: 'icons/cursor.svg' },
  AG: { name: 'Antigravity', icon: 'icons/antigravity.svg' },
  DS: { name: 'DeepSeek', icon: 'icons/deepseek.svg' },
  OC: { name: 'OpenCode', icon: 'icons/opencode.svg' },
  PI: { name: 'Pi', icon: 'icons/pi.svg' },
  QD: { name: 'Qoder', icon: 'icons/qoder.svg' },
  WB: { name: 'WorkBuddy', icon: 'icons/workbuddy.svg' },
};

const TERM_NAMES = {
  'com.apple.Terminal': tr('终端'),
  'com.googlecode.iterm2': 'iTerm2',
  'com.microsoft.VSCode': 'VS Code',
  'com.todesktop.230313mzl4w4u92': 'Cursor',
  'com.exafunction.windsurf': 'Windsurf',
  'dev.zed.Zed': 'Zed',
  'com.google.antigravity': 'Antigravity',
  'com.github.wez.wezterm': 'WezTerm',
  'com.mitchellh.ghostty': 'Ghostty',
  'dev.warp.Warp-Stable': 'Warp',
  'net.kovidgoyal.kitty': 'kitty',
  'org.alacritty': 'Alacritty',
  'dev.herdr.app': 'Herdr',
  'Apple_Terminal': tr('终端'),
  'iTerm.app': 'iTerm2',
  'vscode': 'VS Code',
  'windows-terminal': 'Windows Terminal',
  'tmux': 'tmux',
};

const STATE_PRIORITY = { error: 0, waiting: 1, working: 2, thinking: 3, done: 4, idle: 5, sleeping: 6 };
const SESSION_EXPIRE_MS = 30 * 60 * 1000;
const RIBBON_WINDOW_MS = 15 * 60 * 1000;
const RIBBON_SLOTS = 30;
const PULSE_WINDOW_MS = 12 * 60 * 1000;
const PULSE_BUCKETS = 24;

const deckEl = $('deck');
const matrixEl = $('matrix');
const focusWrap = $('focus-wrap');
const focusStage = $('focus-stage');
const fleetDock = $('fleet-dock');
const standbyEl = $('standby');
const cabinetEl = $('cabinet');
const cabinetFrame = $('cabinet-frame');
const cabinetHover = $('cabinet-hover');
const canvas = $('deck-canvas');
const alertStrip = $('alert-strip');
const feedUrgent = $('feed-urgent');
const feedList = $('feed-list');
const tickerEl = $('ticker');
const tickerText = $('ticker-text');
const toastEl = $('toast');

const screen = await createScreen(canvas);

// ── State ────────────────────────────────────────────────────────
const sessions = new Map();
let feedEntries = [];       // newest last, capped at 60
let pulseEvents = [];       // [at_ms, state] over last 15m
let toolCounts = {};        // tool -> count
let totalCalls = 0;
let completedTurns = 0;
let newestFeedAt = 0;

let mode = { theme: 1, flash: true, theme_name: tr('经典') };
let meta = { daemon: true, preview: false, level: 'normal', inset_top: 0, insets: null, multi_screen: false, display: null };
let appliedStyle = null;
let linkedSid = null;
let focusedSid = null;      // null = auto grid (auto focus when n===1); string = pinned Focus Cockpit
let paused = false;
let toastTimer = null;
let demoRunner = null;
let sessionSeq = 0;   // arrival order of the sessions, for a stable card order
let urgentTopSid = null;
let renderQueued = false;
// Permission requests the app can answer (app.py's push_approvals), oldest first:
// {id, session, src, tool, detail, agent, always, title}
let approvals = [];

function scheduleRender() {
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => {
    renderQueued = false;
    renderAll();
  });
}

// ── Style synchronization ────────────────────────────────────────
function applyStyle(theme) {
  if (theme === appliedStyle) return;
  appliedStyle = theme;
  screen.theme(theme);
}

// ── Session & live feed ingestion ────────────────────────────────
function effectiveState(s) {
  const waitingFollower = [...(s.followers?.values() || [])].includes('waiting');
  if (s.state === 'error') return 'error';
  if (s.state === 'waiting' || waitingFollower) return 'waiting';
  return s.state || 'idle';
}

function isUrgent(s) {
  if (s.quiet) return null;
  const st = effectiveState(s);
  return st === 'error' || st === 'waiting' ? st : null;
}

function pushFeed(entry) {
  newestFeedAt = entry.at_ms || Date.now();
  feedEntries.push(entry);
  if (feedEntries.length > 60) feedEntries = feedEntries.slice(-60);
}

function remember(obj, overrideMeta = null, recordLive = true) {
  const id = String(obj.session || 'default');
  const now = Date.now();
  if (obj.end) {
    const old = sessions.get(id);
    sessions.delete(id);
    if (focusedSid === id) focusedSid = null;
    if (recordLive && old) {
      pushFeed({ at_ms: now, sid: id, src: old.src || '', title: old.title || old.name || id, state: 'idle', detail: tr('会话已结束') });
    }
    return;
  }
  const s = sessions.get(id) || {
    id, state: 'idle', tool: '', detail: '', name: '', title: '', src: '', quiet: false,
    x: null, ctx: null, tps: null, since: now, at: now, order: ++sessionSeq,
    followers: new Map(), history: [], timeline: [], tpsHist: [],
  };
  s.at = overrideMeta?.at_ms || now;
  if (obj.name) s.name = obj.name;
  if (obj.title) s.title = obj.title;
  if (obj.src) s.src = obj.src;

  if (obj.agent) {
    const agent = String(obj.agent).slice(0, 16);
    const agentState = knownState(obj.state) || 'working';
    if (obj.gone) s.followers.delete(agent);
    else s.followers.set(agent, agentState);
    if (recordLive) {
      pushFeed({
        at_ms: now, sid: id, src: s.src || '', title: s.title || s.name || id,
        state: agentState,
        detail: obj.gone ? tr('✓ 子代理 #{0} 完成', agent) : tr('+ 派发子代理 #{0}', agent),
      });
    }
  } else {
    const nextState = knownState(obj.state) || s.state;
    const nextTool = obj.tool !== undefined ? String(obj.tool || '') : s.tool;
    const prevState = s.state;
    const prevTool = s.tool;
    const prevDetail = s.detail;
    if (nextState !== s.state) s.since = overrideMeta?.since_ms || now;
    else if (overrideMeta?.since_ms) s.since = overrideMeta.since_ms;
    s.state = nextState;
    s.quiet = Boolean(obj.quiet);
    s.tool = nextTool;

    let nextDetail = '';
    if (obj.x && typeof obj.x === 'object') {
      s.x = obj.x;
      if (Number.isFinite(obj.x.ctx) && obj.x.ctx > 0) s.ctx = obj.x.ctx;
      if (Number.isFinite(obj.x.tps) && obj.x.tps > 0) {
        s.tps = obj.x.tps;
        if (!s.tpsHist.length || s.tpsHist[s.tpsHist.length - 1] !== obj.x.tps) {
          s.tpsHist = [...s.tpsHist, obj.x.tps].slice(-12);
        }
      }
      if (typeof obj.x.detail === 'string' && obj.x.detail.trim()) nextDetail = obj.x.detail.trim();
    }
    if (obj.event === 'BackgroundTask' && !nextDetail) nextDetail = tr('后台任务运行中');
    s.detail = nextDetail || (nextTool ? '' : (['idle', 'done', 'sleeping'].includes(nextState) ? '' : prevDetail));

    if (overrideMeta) {
      if (Number.isFinite(overrideMeta.ctx) && overrideMeta.ctx > 0) s.ctx = overrideMeta.ctx;
      if (Number.isFinite(overrideMeta.tps) && overrideMeta.tps > 0) s.tps = overrideMeta.tps;
      if (typeof overrideMeta.detail === 'string' && overrideMeta.detail) s.detail = overrideMeta.detail;
      if (Array.isArray(overrideMeta.history) && overrideMeta.history.length) s.history = overrideMeta.history.slice(-12);
      if (Array.isArray(overrideMeta.timeline) && overrideMeta.timeline.length) s.timeline = overrideMeta.timeline.slice(-60);
      if (Array.isArray(overrideMeta.tps_hist) && overrideMeta.tps_hist.length) s.tpsHist = overrideMeta.tps_hist.slice(-12);
    } else {
      const lastPt = s.timeline[s.timeline.length - 1];
      if (!lastPt || lastPt.state !== nextState || (now - lastPt.at_ms > 25000)) {
        s.timeline = [...s.timeline, { at_ms: now, state: nextState }].slice(-60);
      }
      const changed = nextState !== prevState || (nextTool && nextTool !== prevTool) || (s.detail && s.detail !== prevDetail) || !s.history.length;
      if (changed) {
        s.history = [...s.history, { at_ms: now, state: nextState, tool: nextTool, detail: s.detail }].slice(-12);
      }
      if (recordLive) {
        if (obj.event === 'PreToolUse' || (nextTool && (nextTool !== prevTool || s.detail !== prevDetail))) {
          totalCalls++;
          if (nextTool) toolCounts[nextTool] = (toolCounts[nextTool] || 0) + 1;
        }
        if (nextState === 'done' && prevState !== 'done') completedTurns++;
        const cutoff = now - RIBBON_WINDOW_MS;
        pulseEvents = pulseEvents.filter((p) => p[0] >= cutoff);
        pulseEvents.push([now, nextState]);
        if (pulseEvents.length > 400) pulseEvents = pulseEvents.slice(-400);
        if (changed && !obj.quiet) {
          pushFeed({
            at_ms: now, sid: id, src: s.src || '', title: s.title || s.name || id,
            state: nextState, tool: nextTool, detail: s.detail, tps: s.tps,
          });
        }
      }
    }
  }
  sessions.set(id, s);
}

function feedLine(line, fromDemo = false) {
  let obj;
  try { obj = JSON.parse(line); } catch { return; }
  if (!obj || typeof obj !== 'object') return;
  if (!fromDemo && demoRunner) stopDemo(true);
  remember(obj, null, true);
  screen.feed(line);
  scheduleRender();
}

function hydrate(snapshot) {
  if (!snapshot || typeof snapshot !== 'object') return;
  const replay = Array.isArray(snapshot.replay) ? snapshot.replay : [];
  const metaMap = snapshot.meta && typeof snapshot.meta === 'object' ? snapshot.meta : {};
  if (replay.length && demoRunner) stopDemo(true);
  if (Array.isArray(snapshot.feed) && snapshot.feed.length) {
    feedEntries = snapshot.feed.slice(-60);
  }
  if (snapshot.stats && typeof snapshot.stats === 'object') {
    totalCalls = Number(snapshot.stats.total_calls) || 0;
    completedTurns = Number(snapshot.stats.completed_turns) || 0;
    toolCounts = { ...(snapshot.stats.tool_counts || {}) };
    if (Array.isArray(snapshot.stats.pulse)) pulseEvents = snapshot.stats.pulse.slice(-400);
  }
  for (const line of replay) {
    let obj;
    try { obj = JSON.parse(line); } catch { continue; }
    if (!obj || typeof obj !== 'object') continue;
    const sid = String(obj.session || 'default');
    remember(obj, obj.agent ? null : (metaMap[sid] || null), false);
    screen.feed(line);
  }
  scheduleRender();
}

// ── Formatting helpers ───────────────────────────────────────────
function formatDuration(ms) {
  const sec = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  const pad = (n) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

function formatClock(ms) {
  const d = new Date(ms);
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function formatTokens(n) {
  if (!n || n <= 0) return '—';
  if (n < 1000) return String(Math.round(n));
  if (n < 999950) return `${(n / 1000).toFixed(1)}k`;
  return `${(n / 1e6).toFixed(2)}M`;
}

function formatTpsParts(v, compactUnit = false) {
  if (!v || v <= 0) return ['—', ''];
  const num = v < 10 ? v.toFixed(1) : String(Math.round(v));
  return [num, compactUnit ? 't/s' : 'tok/s'];
}

function formatTps(v) {
  const [n, u] = formatTpsParts(v, false);
  return u ? `${n} ${u}` : n;
}

function shortPath(cwd) {
  if (!cwd) return '';
  const parts = String(cwd).replace(/[\\/]+$/, '').split(/[\\/]/).filter(Boolean);
  return parts.length <= 2 ? cwd : `…/${parts.slice(-2).join('/')}`;
}

function describeTerm(x) {
  if (!x || typeof x !== 'object') return '';
  const term = String(x.term || '');
  if (!term) return '';
  return TERM_NAMES[term] || term.split('.').pop() || term;
}

function ctxPercent(ctx) {
  if (!ctx || ctx <= 0) return 0;
  const cap = ctx > 200000 ? 1000000 : 200000;
  return Math.min(100, Math.max(4, Math.round((ctx / cap) * 100)));
}

function describeFeedAction(e) {
  if (e.state === 'waiting') {
    return tr('⚠ 等你批准{0}{1}', e.tool ? `: ${e.tool}` : '', e.detail ? ` ${e.detail}` : '');
  }
  if (e.state === 'error') {
    return tr('✕ 出错{0}{1}', e.tool ? `: ${e.tool}` : '', e.detail ? ` ${e.detail}` : '');
  }
  if (e.state === 'done') {
    return tr('✓ 完成本轮{0}', e.tps ? ` · ${Math.round(e.tps)} tok/s` : '');
  }
  if (e.tool) return `${e.tool}${e.detail ? ` ${e.detail}` : ''}`;
  if (e.detail) return e.detail;
  return STATE_TEXT[e.state] || e.state;
}

// ── Responsive layout & pixel-exact canvas sizing ────────────────
function syncCanvasSquare() {
  const w = cabinetFrame.clientWidth;
  const h = cabinetFrame.clientHeight;
  if (w > 0 && h > 0) {
    const side = Math.floor(Math.min(w, h));
    cabinetFrame.style.setProperty('--canvas-side', `${side}px`);
    canvas.style.imageRendering = side < 240 ? 'auto' : 'pixelated';
  }
}

function computeLayout() {
  const w = deckEl.clientWidth || window.innerWidth;
  const h = deckEl.clientHeight || window.innerHeight;
  const ratio = h > 0 ? w / h : 1.6;
  let layout = 'wide';
  if (h <= 540 && ratio >= 2.15) layout = 'ultrawide';
  else if (ratio < 1.0) layout = 'portrait';
  else if (w < 960 || h <= 540) layout = 'compact';
  else if (w < 1280) layout = 'medium';
  const changed = deckEl.dataset.layout !== layout;
  deckEl.dataset.layout = layout;
  deckEl.dataset.short = h <= 800 ? 'true' : 'false';
  updateGridGeometry(sessions.size, layout);
  requestAnimationFrame(syncCanvasSquare);
  if (changed) scheduleRender();
}

function hasRightFeedPane() {
  const l = deckEl.dataset.layout || 'wide';
  return l === 'wide' || l === 'portrait';
}

function updateGridGeometry(count, layout = deckEl.dataset.layout || 'wide') {
  const n = Math.max(0, count);
  matrixEl.dataset.count = String(n);
  let cols = 1;
  let rows = 1;
  let density = 'grid';

  if (layout === 'ultrawide') {
    if (n <= 1) { cols = 1; rows = 1; density = 'dual'; }
    else if (n <= 3) { cols = n; rows = 1; density = 'dense'; }
    else if (n === 4) { cols = 4; rows = 1; density = 'dense'; }
    else { cols = Math.min(4, Math.ceil(n / 2)); rows = Math.ceil(n / cols); density = 'dense'; }
  } else if (layout === 'portrait') {
    const wideP = (deckEl.clientWidth || window.innerWidth) >= 820;
    if (n <= 1) { cols = 1; rows = 1; density = 'dual'; }
    else if (n <= 4) { cols = 1; rows = n; density = n <= 2 ? 'dual' : 'grid'; }
    else { cols = wideP ? 2 : 1; rows = Math.ceil(n / cols); density = 'dense'; }
  } else if (layout === 'compact') {
    if (n <= 1) { cols = 1; rows = 1; density = 'dual'; }
    else if (n === 2) { cols = 1; rows = 2; density = 'dense'; }
    else { cols = 2; rows = Math.ceil(n / 2); density = 'dense'; }
  } else if (layout === 'medium') {
    if (n <= 1) { cols = 1; rows = 1; density = 'dual'; }
    else if (n === 2) { cols = 1; rows = 2; density = 'dual'; }
    else if (n <= 4) { cols = 2; rows = 2; density = 'grid'; }
    else { cols = 2; rows = Math.ceil(n / 2); density = 'dense'; }
  } else {
    // Wide 3-column desktop
    if (n <= 1) { cols = 1; rows = 1; density = 'dual'; }
    else if (n === 2) { cols = 1; rows = 2; density = 'dual'; }
    else if (n <= 4) { cols = 2; rows = 2; density = 'grid'; }
    else if (n <= 6) { cols = 2; rows = 3; density = 'dense'; }
    else { cols = 3; rows = Math.ceil(n / 3); density = 'dense'; }
  }

  matrixEl.dataset.density = density;
  matrixEl.style.setProperty('--cols', String(cols));
  matrixEl.style.setProperty('--rows', String(rows));
}

// ── Building UI pieces ───────────────────────────────────────────
function sortedSessions() {
  const list = [...sessions.values()];
  list.sort((a, b) => {
    const ua = isUrgent(a);
    const ub = isUrgent(b);
    const pa = ua === 'error' ? -2 : ua === 'waiting' ? -1 : (STATE_PRIORITY[effectiveState(a)] ?? 9);
    const pb = ub === 'error' ? -2 : ub === 'waiting' ? -1 : (STATE_PRIORITY[effectiveState(b)] ?? 9);
    if (pa !== pb) return pa - pb;
    return a.order - b.order;   // arrival: a card keeps its place while its session works
  });
  return list;
}

function srcFullName(src) {
  return SRC_INFO[src]?.name || src || tr('AI 工具');
}

function buildRibbon(s) {
  const wrap = document.createElement('div');
  wrap.className = 'scard__ribbon-wrap';
  const bar = document.createElement('div');
  bar.className = 'ribbon';
  const now = Date.now();
  const start = now - RIBBON_WINDOW_MS;
  const step = RIBBON_WINDOW_MS / RIBBON_SLOTS;
  const pts = (s.timeline && s.timeline.length) ? s.timeline : [{ at_ms: s.since || now, state: effectiveState(s) }];

  let pi = 0;
  let active = null;
  for (let i = 0; i < RIBBON_SLOTS; i++) {
    const tEnd = start + (i + 1) * step;
    while (pi < pts.length && pts[pi].at_ms <= tEnd) {
      active = pts[pi].state;
      pi++;
    }
    const seg = document.createElement('i');
    seg.className = 'rseg' + (i === RIBBON_SLOTS - 1 ? ' rseg--now' : '');
    const st = (i === RIBBON_SLOTS - 1) ? effectiveState(s) : active;
    if (st) seg.dataset.s = st;
    bar.append(seg);
  }
  wrap.append(bar);
  return wrap;
}

function buildSessionCard(s, isFocus = false) {
  const st = effectiveState(s);
  const urgent = isUrgent(s);
  const waitingFollower = [...(s.followers?.values() || [])].includes('waiting');
  const title = s.title || s.name || s.id;
  const srcMeta = SRC_INFO[s.src] || null;
  const layoutNow = deckEl.dataset.layout || 'wide';
  const compactUnit = !isFocus && (layoutNow === 'ultrawide' || layoutNow === 'compact' || matrixEl.dataset.density === 'dense');

  const card = document.createElement('article');
  card.className = 'scard' + (s.x ? ' is-clickable' : '') + (linkedSid === s.id ? ' is-linked' : '');
  card.dataset.sid = s.id;
  card.dataset.state = st;
  if (urgent) {
    card.dataset.urgent = urgent;
    if (mode.flash) card.dataset.flash = 'true';
  }
  if (urgent) {
    const haz = document.createElement('div');
    haz.className = 'scard__hazard';
    card.append(haz);
  }

  // Row 1: Top bar (Full Tool Name + Timer + Focus) & Full-width Title
  const head = document.createElement('div');
  head.className = 'scard__head';

  const headTop = document.createElement('div');
  headTop.className = 'scard__head-top';

  const srcBadge = document.createElement('span');
  srcBadge.className = 'scard__src';
  if (srcMeta?.icon) {
    const img = document.createElement('img');
    img.src = srcMeta.icon;
    img.alt = '';
    srcBadge.append(img);
  }
  srcBadge.append(document.createTextNode(srcFullName(s.src)));

  const headR = document.createElement('div');
  headR.className = 'scard__head-r';
  const timer = document.createElement('span');
  timer.className = 'scard__timer';
  timer.dataset.since = String(s.since || Date.now());
  timer.textContent = formatDuration(Date.now() - (s.since || Date.now()));
  headR.append(timer);

  if (sessions.size > 1) {
    const zoom = document.createElement('button');
    zoom.type = 'button';
    zoom.className = 'scard__zoom';
    zoom.textContent = isFocus ? '⊞' : '⤢';
    zoom.title = isFocus ? tr('返回网格') : tr('聚焦查看');
    zoom.addEventListener('click', (e) => {
      e.stopPropagation();
      focusedSid = isFocus ? null : s.id;
      renderAll();
    });
    headR.append(zoom);
  }
  headTop.append(srcBadge, headR);

  const h3 = document.createElement('h3');
  h3.className = 'scard__name';
  h3.textContent = title;
  head.append(headTop, h3);

  // Row 2: Live Status + Tool + Concrete Detail
  const status = document.createElement('div');
  status.className = 'scard__status';
  const statusRow = document.createElement('div');
  statusRow.className = 'scard__status-row';

  const pulse = document.createElement('span');
  pulse.className = 'scard__pulse';
  pulse.setAttribute('aria-hidden', 'true');
  pulse.innerHTML = '<i></i><i></i><i></i>';

  const label = document.createElement('span');
  label.className = 'scard__status-label';
  let stText = STATE_TEXT[st] || st;
  if (waitingFollower && s.state !== 'waiting') stText = tr('子代理等你批准');
  label.textContent = stText;

  const tool = document.createElement('span');
  tool.className = 'scard__tool';
  tool.textContent = (st === 'working' || st === 'waiting' || st === 'error') && s.tool ? s.tool : '';

  const detail = document.createElement('span');
  detail.className = 'scard__detail';
  detail.textContent = (st === 'working' || st === 'waiting' || st === 'error') && s.detail ? s.detail : '';

  statusRow.append(pulse, label, tool, detail);
  status.append(statusRow);
  if (st === 'working' || st === 'thinking') {
    const prog = document.createElement('div');
    prog.className = 'scard__progress';
    const bar = document.createElement('div');
    bar.className = 'scard__progress-bar';
    prog.append(bar);
    status.append(prog);
  }

  // Row 3: Telemetry Metrics (All Chinese labels)
  const metrics = document.createElement('div');
  metrics.className = 'scard__metrics';

  const ctxCell = document.createElement('div');
  ctxCell.className = 'mcell mcell--ctx' + (s.ctx ? '' : ' mcell--empty');
  ctxCell.innerHTML = `<em>${tr('上下文')}</em>`;
  const ctxVal = document.createElement('span');
  ctxVal.className = 'mcell__val';
  ctxVal.innerHTML = `<span class="mcell__num">${formatTokens(s.ctx)}</span>`;
  const ctxBar = document.createElement('div');
  ctxBar.className = 'mcell__bar';
  const ctxFill = document.createElement('i');
  ctxFill.style.width = `${ctxPercent(s.ctx)}%`;
  ctxBar.append(ctxFill);
  ctxCell.append(ctxVal, ctxBar);

  const tpsCell = document.createElement('div');
  tpsCell.className = 'mcell mcell--tps' + (s.tps ? '' : ' mcell--empty');
  tpsCell.innerHTML = `<em>${tr('输出速度')}</em>`;
  const tpsVal = document.createElement('span');
  tpsVal.className = 'mcell__val';
  const [tpsN, tpsU] = formatTpsParts(s.tps, compactUnit);
  tpsVal.innerHTML = `<span class="mcell__num">${tpsN}</span>${tpsU ? `<small class="mcell__unit">${tpsU}</small>` : ''}`;
  tpsCell.append(tpsVal);
  if (isFocus && s.tpsHist && s.tpsHist.length > 1) {
    const spark = document.createElement('div');
    spark.className = 'tps-spark';
    const hist = s.tpsHist.slice(-10);
    const maxV = Math.max(1, ...hist);
    for (let i = 0; i < 10; i++) {
      const idx = i - (10 - hist.length);
      const bar = document.createElement('i');
      const v = idx >= 0 ? hist[idx] : 0;
      bar.style.height = v ? `${Math.max(18, Math.round((v / maxV) * 100))}%` : '10%';
      if (!v) bar.style.opacity = '0.2';
      spark.append(bar);
    }
    tpsCell.append(spark);
  }

  const fEntries = [...(s.followers?.entries() || [])];
  const fWait = fEntries.filter(([, fst]) => fst === 'waiting').length;
  const subCell = document.createElement('div');
  subCell.className = 'mcell mcell--sub' + (fEntries.length ? '' : ' mcell--empty');
  if (fWait) subCell.dataset.wait = 'true';
  subCell.innerHTML = `<em>${tr('子代理')}</em>`;
  const subVal = document.createElement('span');
  subVal.className = 'mcell__val';
  const subNum = fEntries.length ? (fWait ? (compactUnit ? tr('{0}/{1}待', fEntries.length, fWait) : tr('{0} · {1} 待批', fEntries.length, fWait)) : `${fEntries.length}`) : '0';
  subVal.innerHTML = `<span class="mcell__num">${subNum}</span>${(fEntries.length && !fWait && !compactUnit) ? `<small class="mcell__unit">${tr('运行')}</small>` : ''}`;
  const dots = document.createElement('div');
  dots.className = 'mcell__dots';
  for (const [fid, fst] of fEntries.slice(0, 12)) {
    const dot = document.createElement('i');
    dot.className = 'fdot';
    dot.dataset.s = fst || 'working';
    dot.title = tr('子代理 #{0} · {1}', fid, STATE_TEXT[fst] || fst);
    dots.append(dot);
  }
  subCell.append(subVal, dots);
  metrics.append(ctxCell, tpsCell, subCell);

  // Row 4: 15-Minute Colored Activity Ribbon
  const ribbon = buildRibbon(s);

  // Row 5: Trail or Focus Dual Panels
  let middleExtra;
  if (isFocus) {
    middleExtra = document.createElement('div');
    middleExtra.className = 'scard__hero-extra';
    const subBox = document.createElement('div');
    subBox.className = 'hero-box';
    subBox.innerHTML = `<div class="hero-box__bar">${tr('■ 子代理（{0}）', fEntries.length)}</div>`;
    const subList = document.createElement('div');
    subList.className = 'hero-box__list';
    if (fEntries.length) {
      for (const [fid, fst] of fEntries) {
        const row = document.createElement('div');
        row.className = 'hero-row';
        row.dataset.s = fst || 'working';
        row.innerHTML = `<span class="hero-row__main">${escapeHtml(tr('子代理 #{0}', fid))}</span><span class="hero-row__time">${escapeHtml(STATE_TEXT[fst] || fst)}</span>`;
        subList.append(row);
      }
    } else {
      subList.innerHTML = `<div class="hero-row__empty">${tr('无子代理')}</div>`;
    }
    subBox.append(subList);

    const logBox = document.createElement('div');
    logBox.className = 'hero-box';
    logBox.innerHTML = `<div class="hero-box__bar">${tr('■ 最近动态')}</div>`;
    const logList = document.createElement('div');
    logList.className = 'hero-box__list';
    const hist = [...(s.history || [])].reverse();
    if (hist.length) {
      for (const h of hist) {
        const row = document.createElement('div');
        row.className = 'hero-row';
        row.dataset.s = h.state || 'working';
        const left = document.createElement('span');
        left.className = 'hero-row__main';
        left.textContent = [STATE_TEXT[h.state] || h.state, h.tool, h.detail].filter(Boolean).join(' · ');
        const right = document.createElement('span');
        right.className = 'hero-row__time';
        right.textContent = h.at_ms ? formatClock(h.at_ms) : '';
        row.append(left, right);
        logList.append(row);
      }
    } else {
      logList.innerHTML = `<div class="hero-row__empty">${tr('暂无记录')}</div>`;
    }
    logBox.append(logList);
    middleExtra.append(subBox, logBox);
  } else {
    middleExtra = document.createElement('div');
    middleExtra.className = 'scard__trail';
    const items = (s.history || []).slice(-4);
    if (items.length > 1) {
      items.forEach((h, idx) => {
        if (idx > 0) {
          const sep = document.createElement('span');
          sep.className = 'trail-sep';
          sep.textContent = '▸';
          middleExtra.append(sep);
        }
        const span = document.createElement('span');
        span.className = 'trail-item' + (idx === items.length - 1 ? ' trail-item--now' : '');
        span.textContent = h.tool || STATE_TEXT[h.state] || h.state;
        middleExtra.append(span);
      });
    } else {
      middleExtra.hidden = true;
    }
  }

  // Row 6: Clean Footer (terminal + path only, no redundant jump hint)
  const foot = document.createElement('div');
  foot.className = 'scard__foot';
  const ask = askOf(s.id);
  if (ask) {   // the session asks to run something: the footer is the answer
    card.classList.add('scard--ask');
    foot.classList.add('scard__foot--ask');
    foot.append(...askButtons(ask));
  } else {
    const where = document.createElement('span');
    where.className = 'scard__where';
    where.textContent = [describeTerm(s.x), shortPath(s.x?.cwd)].filter(Boolean).join(' · ') || tr('会话 #{0}', s.id);
    foot.append(where);
  }

  card.append(head, status, metrics, ribbon, middleExtra, foot);
  if (s.x) card.addEventListener('click', (e) => { if (!e.target.closest('[data-approve]')) jumpToSession(s.id); });
  return card;
}

function renderPulseBars() {
  const wrap = $('pulse-bars');
  const now = Date.now();
  const start = now - PULSE_WINDOW_MS;
  const step = PULSE_WINDOW_MS / PULSE_BUCKETS;
  const counts = new Array(PULSE_BUCKETS).fill(0);
  const kinds = new Array(PULSE_BUCKETS).fill('');
  for (const [ts, st] of pulseEvents) {
    if (ts < start) continue;
    const idx = Math.min(PULSE_BUCKETS - 1, Math.max(0, Math.floor((ts - start) / step)));
    counts[idx]++;
    if (st === 'error') kinds[idx] = 'err';
    else if (st === 'waiting' && kinds[idx] !== 'err') kinds[idx] = 'wait';
  }
  const peak = Math.max(3, ...counts);
  const nodes = counts.map((c, i) => {
    const bar = document.createElement('i');
    bar.className = 'pbar' + (i === PULSE_BUCKETS - 1 ? ' pbar--now' : '');
    const pct = c === 0 ? 8 : Math.min(100, Math.max(18, Math.round((c / peak) * 100)));
    bar.style.setProperty('--h', `${pct}%`);
    if (kinds[i]) bar.dataset.level = kinds[i];
    else if (c >= peak * 0.72 && c >= 3) bar.dataset.level = 'high';
    else if (c >= 2) bar.dataset.level = 'mid';
    else if (c === 1) bar.dataset.level = 'low';
    return bar;
  });
  wrap.replaceChildren(...nodes);

  const topTools = Object.entries(toolCounts).sort((a, b) => b[1] - a[1]).slice(0, 4);
  const toolsEl = $('pulse-tools');
  toolsEl.hidden = topTools.length === 0;
  if (topTools.length) {
    toolsEl.textContent = topTools.map(([k, v]) => `${k} ${v}`).join(' · ');
  }
}

function renderFeed(topUrgent) {
  const rightVisible = hasRightFeedPane();
  if (topUrgent) {
    const { s, kind } = topUrgent;
    urgentTopSid = s.id;
    const name = s.title || s.name || s.id;
    const sub = [srcFullName(s.src), s.tool, s.detail || describeTerm(s.x)].filter(Boolean).join(' · ');
    if (rightVisible) {
      alertStrip.hidden = true;
      $('alert-strip-ask').replaceChildren();
      feedUrgent.hidden = false;
      feedUrgent.dataset.kind = kind;
      feedUrgent.innerHTML = `<div class="feed-urgent__haz"></div><div class="feed-urgent__inner"><div class="feed-urgent__text"><strong class="feed-urgent__title">${kind === 'error' ? '✕ ' : '⏳ '}${escapeHtml(name)}</strong><span class="feed-urgent__sub">${escapeHtml(sub || (kind === 'error' ? tr('会话出错') : tr('等你批准')))}</span></div><button class="feed-urgent__btn" type="button">${tr('▶ 去看看')}</button></div>`;
      feedUrgent.querySelector('button').addEventListener('click', () => jumpToSession(s.id));
      const ask = kind === 'waiting' ? askOf(s.id) : null;
      if (ask) {
        const row = document.createElement('div');
        row.className = 'feed-urgent__ask';
        row.append(...askButtons(ask));
        feedUrgent.append(row);
      }
    } else {
      feedUrgent.hidden = true;
      alertStrip.hidden = false;
      alertStrip.dataset.kind = kind;
      $('alert-strip-tag').textContent = kind === 'error' ? tr('出错') : tr('待批准');
      $('alert-strip-name').textContent = name;
      $('alert-strip-meta').textContent = sub;
      $('alert-strip-go').hidden = !s.x;
      const ask = kind === 'waiting' ? askOf(s.id) : null;
      $('alert-strip-ask').replaceChildren(...(ask ? askButtons(ask) : []));
    }
  } else {
    urgentTopSid = null;
    alertStrip.hidden = true;
    $('alert-strip-ask').replaceChildren();
    feedUrgent.hidden = true;
  }

  // Feed items (newest first)
  const recent = [...feedEntries].reverse().slice(0, 28);
  if (!recent.length) {
    feedList.innerHTML = `<p class="feed-empty">${tr('暂无动态')}</p>`;
    tickerText.textContent = tr('暂无动态');
    tickerEl.hidden = rightVisible;
    return;
  }
  const latest = recent[0];
  tickerEl.hidden = rightVisible;
  tickerText.textContent = `${formatClock(latest.at_ms)} ${srcFullName(latest.src)} · ${latest.title} — ${describeFeedAction(latest)}`;

  if (!rightVisible) return;
  const now = Date.now();
  const nodes = recent.map((e, idx) => {
    const row = document.createElement('div');
    const sess = sessions.get(e.sid);
    row.className = 'feed-item' + (sess?.x ? ' is-clickable' : '') + (idx === 0 && (now - newestFeedAt < 900) ? ' feed-item--new' : '');
    row.dataset.s = e.state || 'working';
    const top = document.createElement('div');
    top.className = 'feed-item__top';
    top.innerHTML = `<span class="feed-item__time">${formatClock(e.at_ms)}</span><span class="feed-item__src">${escapeHtml(srcFullName(e.src))}</span>`;
    const sName = document.createElement('span');
    sName.className = 'feed-item__sess';
    sName.textContent = e.title || e.sid;
    top.append(sName);
    const msg = document.createElement('div');
    msg.className = 'feed-item__msg';
    msg.textContent = describeFeedAction(e);
    row.append(top, msg);
    if (sess?.x) row.addEventListener('click', () => jumpToSession(e.sid));
    return row;
  });
  feedList.replaceChildren(...nodes);
}

function escapeHtml(str) {
  return String(str || '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function renderAll() {
  const list = sortedSessions();
  const n = list.length;
  if (focusedSid && !sessions.has(focusedSid)) focusedSid = null;
  updateGridGeometry(n);

  let busy = 0, waiting = 0, errors = 0, subagents = 0, totalCtx = 0, peakTps = 0;
  let topUrgent = null;
  for (const s of list) {
    const st = effectiveState(s);
    const u = isUrgent(s);
    if (st === 'working' || st === 'thinking') busy++;
    if (u === 'waiting') { waiting++; if (!topUrgent) topUrgent = { s, kind: 'waiting' }; }
    if (u === 'error') { errors++; if (!topUrgent || topUrgent.kind !== 'error') topUrgent = { s, kind: 'error' }; }
    subagents += s.followers ? s.followers.size : 0;
    if (s.ctx) totalCtx += s.ctx;
    if (s.tps && s.tps > peakTps) peakTps = s.tps;
  }

  $('kpi-total').textContent = String(n);
  $('kpi-busy').textContent = String(busy);
  $('kpi-wait').textContent = String(waiting);
  $('kpi-err').textContent = String(errors);
  $('kpi-agents').textContent = String(subagents);
  $('kpi-wait-box').toggleAttribute('data-hot', waiting > 0);
  $('kpi-err-box').toggleAttribute('data-hot', errors > 0);
  $('kpi-busy').parentElement.classList.toggle('kpi--dim', busy === 0);
  $('kpi-agents-box').classList.toggle('kpi--dim', subagents === 0);

  const alertKind = errors > 0 ? 'error' : waiting > 0 ? 'waiting' : '';
  if (alertKind && mode.flash) deckEl.dataset.alertFlash = alertKind;
  else delete deckEl.dataset.alertFlash;
  if (alertKind) cabinetEl.dataset.alert = alertKind;
  else delete cabinetEl.dataset.alert;

  $('tele-ctx').textContent = formatTokens(totalCtx);
  $('tele-tps').textContent = formatTps(peakTps);
  $('tele-calls').textContent = String(totalCalls);
  $('tele-done').textContent = String(completedTurns);
  $('telemetry-tag').textContent = errors ? tr('出错') : waiting ? tr('待批准') : busy ? tr('运行中') : n ? tr('待命') : tr('空闲');

  renderPulseBars();
  renderFeed(topUrgent);

  // Center pane: Standby vs Focus Cockpit (Scheme C) vs Grid Matrix (Scheme A)
  const layout = deckEl.dataset.layout || 'wide';
  const allowFocus = layout !== 'ultrawide' && layout !== 'compact';
  const useFocus = allowFocus && n > 0 && (n === 1 || focusedSid !== null);

  const viewBtn = $('btn-view');
  viewBtn.hidden = !(allowFocus && n > 1);
  viewBtn.dataset.active = String(focusedSid !== null);
  viewBtn.textContent = focusedSid !== null ? tr('网格') : tr('聚焦');

  standbyEl.hidden = n > 0;
  matrixEl.hidden = n === 0 || useFocus;
  focusWrap.hidden = n === 0 || !useFocus;

  if (n === 0) {
    matrixEl.replaceChildren();
    focusStage.replaceChildren();
    fleetDock.hidden = true;
    return;
  }

  if (useFocus) {
    matrixEl.replaceChildren();
    const target = (focusedSid && sessions.get(focusedSid)) || list[0];
    focusStage.replaceChildren(buildSessionCard(target, true));
    if (n > 1) {
      fleetDock.hidden = false;
      const chips = list.map((s) => {
        const st = effectiveState(s);
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'dock-chip';
        btn.dataset.state = st;
        btn.dataset.selected = String(s.id === target.id);
        btn.innerHTML = `<div class="dock-chip__top"><span>${escapeHtml(srcFullName(s.src))} · ${escapeHtml(STATE_TEXT[st] || st)}</span><span>${formatDuration(Date.now() - (s.since || Date.now()))}</span></div>`;
        const nm = document.createElement('div');
        nm.className = 'dock-chip__name';
        nm.textContent = s.title || s.name || s.id;
        const mt = document.createElement('div');
        mt.className = 'dock-chip__meta';
        mt.textContent = [s.tool, s.ctx ? formatTokens(s.ctx) : '', s.tps ? `${Math.round(s.tps)} t/s` : ''].filter(Boolean).join(' · ') || tr('待命');
        btn.append(nm, mt);
        btn.addEventListener('click', () => { focusedSid = s.id; renderAll(); });
        btn.addEventListener('dblclick', () => jumpToSession(s.id));
        return btn;
      });
      const back = document.createElement('button');
      back.type = 'button';
      back.className = 'dock-back';
      back.textContent = tr('⊞ 返回网格');
      back.addEventListener('click', () => { focusedSid = null; renderAll(); });
      fleetDock.replaceChildren(...chips, back);
    } else {
      fleetDock.hidden = true;
      fleetDock.replaceChildren();
    }
  } else {
    focusStage.replaceChildren();
    fleetDock.hidden = true;
    fleetDock.replaceChildren();
    matrixEl.replaceChildren(...list.map((s) => buildSessionCard(s, false)));
  }
  fitAskCards();
}

function renderMeta() {
  const statusEl = $('hud-status');
  const online = Boolean(meta.daemon) || Boolean(demoRunner);
  statusEl.toggleAttribute('data-offline', !online);
  $('hud-link-text').textContent = demoRunner ? tr('演示') : online ? tr('在线') : tr('离线');
  $('hud-preview').hidden = !meta.preview;
  $('btn-demo-stop').hidden = !demoRunner;
  deckEl.dataset.preview = String(Boolean(meta.preview));
  const ins = meta.insets && typeof meta.insets === 'object' ? meta.insets : {};
  const top = Math.max(0, Number(ins.top ?? meta.inset_top) || 0);
  const right = Math.max(0, Number(ins.right) || 0);
  const bottom = Math.max(0, Number(ins.bottom) || 0);
  const left = Math.max(0, Number(ins.left) || 0);
  const insetSig = `${top},${right},${bottom},${left}`;
  if (deckEl.dataset.insets !== insetSig) {
    deckEl.dataset.insets = insetSig;
    const rootStyle = document.documentElement.style;
    rootStyle.setProperty('--inset-top', `${top}px`);
    rootStyle.setProperty('--inset-right', `${right}px`);
    rootStyle.setProperty('--inset-bottom', `${bottom}px`);
    rootStyle.setProperty('--inset-left', `${left}px`);
    requestAnimationFrame(() => computeLayout());
  }
  $('btn-screen').hidden = !meta.multi_screen;
  $('btn-level').textContent = LEVEL_TEXT[meta.level] || tr('普通');
  $('cabinet-style').textContent = mode.theme_name || tr('经典');
}

// ── Clock & periodic refresh ─────────────────────────────────────
let tickStep = 0;
function tickClock() {
  if (paused) return;
  const nowMs = Date.now();
  $('hud-clock').textContent = formatClock(nowMs);
  let expired = false;
  for (const [id, s] of sessions) {
    if (nowMs - s.at > SESSION_EXPIRE_MS) { sessions.delete(id); expired = true; }
  }
  if (expired) { renderAll(); return; }
  for (const el of document.querySelectorAll('.scard__timer')) {
    const since = Number(el.dataset.since || 0);
    if (since) el.textContent = formatDuration(nowMs - since);
  }
  if (++tickStep % 15 === 0) renderPulseBars();
}
tickClock();
setInterval(tickClock, 1000);

// ── Approvals ────────────────────────────────────────────────────
// The first request of a session, if the app holds one for it
function askOf(sid) {
  return approvals.find((a) => a.session === sid) || null;
}

// 允许 / 始终允许 / 拒绝 for one request. 始终允许 only when the CLI itself suggested a rule (its
// text is the tooltip); the terminal's own prompt stays open the whole time
function askButtons(a) {
  const make = (choice, text, title) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = `ask-btn ask-btn--${choice}`;
    b.dataset.approve = a.id;
    b.dataset.choice = choice;
    b.textContent = text;
    if (title) b.title = title;
    return b;
  };
  const what = [a.tool, a.detail].filter(Boolean).join(' · ');
  return [
    make('allow', tr('✓ 允许'), tr('允许：{0}', what)),
    ...(a.always ? [make('always', tr('✓ 始终'), tr('始终允许 {0}', a.always))] : []),
    make('deny', tr('✗ 拒绝'), tr('拒绝：{0}', what)),
  ];
}

function decide(id, choice) {
  if (!approvals.some((a) => a.id === id)) return;
  approvals = approvals.filter((a) => a.id !== id);   // gone at once; the app's next push says the same
  renderAll();
  api()?.approve(id, choice);
}

// A card that asks keeps its buttons in view: when its rows do not fit (the card clips them), it
// gives up the numbers, then the badge row. The buttons go only when even that is not enough: never
// buttons without the command they are about
function fitAskCards() {
  for (const card of document.querySelectorAll('.scard--ask')) {
    const foot = card.querySelector('.scard__foot');
    const clipped = () => foot.getBoundingClientRect().bottom > card.getBoundingClientRect().bottom - 3;
    for (const step of ['is-tight', 'is-tighter', 'is-cramped']) {
      if (!clipped()) break;
      card.classList.add(step);
    }
  }
}

// The cards are rebuilt on every line, and WebKit drops the click of a button that was replaced
// while held: the press and the release are matched here by what they hit, not by the element
let approvePress = null;
deckEl.addEventListener('pointerdown', (e) => {
  const b = e.button === 0 ? e.target.closest?.('[data-approve]') : null;
  approvePress = b ? { id: b.dataset.approve, choice: b.dataset.choice } : null;
}, true);
deckEl.addEventListener('pointerup', (e) => {
  const press = approvePress;
  approvePress = null;
  if (!press) return;
  const b = document.elementFromPoint(e.clientX, e.clientY)?.closest?.('[data-approve]');
  if (b && b.dataset.approve === press.id && b.dataset.choice === press.choice) decide(press.id, press.choice);
}, true);

// ── Toast & Jump ─────────────────────────────────────────────────
function showToast(text) {
  if (!text) return;
  toastEl.textContent = text;
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, 2800);
}

function jumpToSession(sid) {
  if (!sid) return;
  if (demoRunner) {
    const s = sessions.get(sid);
    showToast(tr('演示会话「{0}」— 真实会话点击可直接跳回终端', s?.title || s?.name || sid));
    return;
  }
  api()?.jump_session(sid);
}

// ── Canvas ↔ Card linkage ────────────────────────────────────────
function hitCanvas(e) {
  const r = canvas.getBoundingClientRect();
  if (!r.width || !r.height) return null;
  const x = Math.floor((e.clientX - r.left) * 240 / r.width);
  const y = Math.floor((e.clientY - r.top) * 240 / r.height);
  if (x < 0 || y < 0 || x >= 240 || y >= 240) return null;
  const id = screen.hit(x, y);
  return id ? sessions.get(id) || null : null;
}

function setLinked(sid) {
  if (linkedSid === sid) return;
  linkedSid = sid;
  for (const el of document.querySelectorAll('.scard')) {
    el.classList.toggle('is-linked', el.dataset.sid === sid);
  }
}

canvas.addEventListener('mousemove', (e) => {
  const s = hitCanvas(e);
  cabinetFrame.classList.toggle('is-hit', Boolean(s));
  setLinked(s ? s.id : null);
  if (s) {
    cabinetHover.textContent = `${srcFullName(s.src)} · ${s.title || s.name || s.id} · ${STATE_TEXT[effectiveState(s)] || ''}`;
    cabinetHover.hidden = false;
  } else {
    cabinetHover.hidden = true;
  }
});
canvas.addEventListener('mouseleave', () => {
  cabinetFrame.classList.remove('is-hit');
  cabinetHover.hidden = true;
  setLinked(null);
});
canvas.addEventListener('click', (e) => {
  const s = hitCanvas(e);
  if (s) jumpToSession(s.id);
});

// ── Toolbar & shortcuts ──────────────────────────────────────────
$('alert-strip-go').addEventListener('click', () => { if (urgentTopSid) jumpToSession(urgentTopSid); });
$('btn-hide').addEventListener('click', () => api()?.hide_deck());
$('btn-settings').addEventListener('click', () => api()?.open_settings());
$('btn-standby-settings').addEventListener('click', () => api()?.open_settings());
$('btn-view').addEventListener('click', () => {
  if (focusedSid) focusedSid = null;
  else {
    const first = sortedSessions()[0];
    if (first) focusedSid = first.id;
  }
  renderAll();
});
$('btn-screen').addEventListener('click', async () => {
  const r = await api()?.cycle_screen();
  if (r?.name) showToast(tr('已切换到：{0}', r.name));
  else if (r?.explain) showToast(r.explain);
});
$('btn-level').addEventListener('click', async () => {
  const r = await api()?.toggle_level();
  if (r?.level) showToast(tr('看板层级已切换为「{0}」', LEVEL_TEXT[r.level] || r.level));
});
$('btn-demo').addEventListener('click', () => startDemo());
$('btn-demo-stop').addEventListener('click', () => stopDemo(false));

addEventListener('contextmenu', (e) => { e.preventDefault(); api()?.show_menu(); });
addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    if (focusedSid && sessions.size > 1) { focusedSid = null; renderAll(); return; }
    if (demoRunner) { stopDemo(false); return; }
    api()?.hide_deck();
  }
});

// ── Rich demo scene (pre-seeds 12m pulse, 15m ribbons & live event feed) ──
const DEMO_EVENTS = [
  { t: 100, send: { state: 'working', session: 'd0', name: 'my-app', title: tr('副屏总控台设计'), src: 'CC', event: 'PreToolUse', tool: 'Edit', x: { cwd: '/Users/dev/projects/my-app', term: 'com.googlecode.iterm2', ctx: 184200, tps: 74.2, detail: 'web/deck.css' } } },
  { t: 160, send: { state: 'thinking', session: 'd1', name: 'api-server', title: tr('重构订单缓存层'), src: 'CX', event: 'UserPromptSubmit', x: { cwd: '/Users/dev/projects/api-server', term: 'com.microsoft.VSCode', ctx: 96400, tps: 58.6, detail: tr('分析 Redis 失效策略') } } },
  { t: 220, send: { state: 'working', session: 'd2', name: 'miqipet-web', title: tr('官网街机动画优化'), src: 'CU', event: 'PreToolUse', tool: 'Read', x: { cwd: '/Users/dev/projects/miqipet-web', term: 'com.todesktop.230313mzl4w4u92', ctx: 142800, tps: 63.1, detail: 'src/styles/arcade.css' } } },
  { t: 280, send: { state: 'working', session: 'd3', name: 'img-tools', title: tr('缩略图生成提速'), src: 'AG', event: 'PreToolUse', tool: 'Bash', x: { cwd: '/Users/dev/projects/img-tools', term: 'com.google.antigravity', ctx: 68500, tps: 88.4, detail: 'cargo bench resize' } } },
  { t: 900, send: { state: 'working', session: 'd0', name: 'my-app', title: tr('副屏总控台设计'), src: 'CC', event: 'SubagentStart', agent: 'sub01a' } },
  { t: 1400, send: { state: 'thinking', session: 'd0', name: 'my-app', title: tr('副屏总控台设计'), src: 'CC', event: 'SubagentStart', agent: 'sub02b' } },
  { t: 2200, send: { state: 'working', session: 'd1', name: 'api-server', title: tr('重构订单缓存层'), src: 'CX', event: 'PreToolUse', tool: 'Bash', x: { cwd: '/Users/dev/projects/api-server', term: 'com.microsoft.VSCode', ctx: 108900, tps: 61.3, detail: 'pytest tests/cache' } } },
  { t: 3200, send: { state: 'waiting', session: 'd2', name: 'miqipet-web', title: tr('官网街机动画优化'), src: 'CU', event: 'PermissionRequest', tool: 'Bash', x: { cwd: '/Users/dev/projects/miqipet-web', term: 'com.todesktop.230313mzl4w4u92', ctx: 151400, tps: 66.0, detail: 'pnpm build' } } },
  { t: 4600, send: { state: 'working', session: 'd0', name: 'my-app', title: tr('副屏总控台设计'), src: 'CC', event: 'PreToolUse', tool: 'Bash', x: { cwd: '/Users/dev/projects/my-app', term: 'com.googlecode.iterm2', ctx: 192400, tps: 79.5, detail: 'uv run tools/build.py --check' } } },
  { t: 6800, send: { state: 'done', session: 'd3', name: 'img-tools', title: tr('缩略图生成提速'), src: 'AG', event: 'Stop', x: { cwd: '/Users/dev/projects/img-tools', term: 'com.google.antigravity', ctx: 74200, tps: 88.4 } } },
  { t: 9200, send: { state: 'working', session: 'd2', name: 'miqipet-web', title: tr('官网街机动画优化'), src: 'CU', event: 'PostToolUse', tool: 'Edit', x: { cwd: '/Users/dev/projects/miqipet-web', term: 'com.todesktop.230313mzl4w4u92', ctx: 158900, tps: 64.7, detail: 'src/app/page.tsx' } } },
  { t: 11500, send: { state: 'done', session: 'd0', name: 'my-app', title: tr('副屏总控台设计'), src: 'CC', event: 'SubagentStop', agent: 'sub02b', gone: true } },
  { t: 14000, send: { state: 'error', session: 'd1', name: 'api-server', title: tr('重构订单缓存层'), src: 'CX', event: 'StopFailure', tool: 'Bash', x: { cwd: '/Users/dev/projects/api-server', term: 'com.microsoft.VSCode', ctx: 121500, tps: 54.0, detail: 'pytest exit 1' } } },
  { t: 18500, send: { state: 'thinking', session: 'd1', name: 'api-server', title: tr('重构订单缓存层'), src: 'CX', event: 'UserPromptSubmit', x: { cwd: '/Users/dev/projects/api-server', term: 'com.microsoft.VSCode', ctx: 126300, tps: 59.8 } } },
  { t: 21000, send: { state: 'done', session: 'd0', name: 'my-app', title: tr('副屏总控台设计'), src: 'CC', event: 'Stop', x: { cwd: '/Users/dev/projects/my-app', term: 'com.googlecode.iterm2', ctx: 204100, tps: 81.0 } } },
];

function seedDemoHistory() {
  const now = Date.now();
  totalCalls = 138;
  completedTurns = 9;
  toolCounts = { Bash: 46, Edit: 39, Read: 35, Grep: 18 };
  pulseEvents = [];
  const pattern = [1, 2, 1, 3, 2, 4, 3, 2, 1, 3, 5, 4, 2, 3, 4, 6, 4, 3, 2, 5, 6, 4, 5, 3];
  pattern.forEach((cnt, b) => {
    const t = now - (PULSE_BUCKETS - b) * (PULSE_WINDOW_MS / PULSE_BUCKETS) + 8000;
    for (let k = 0; k < cnt; k++) pulseEvents.push([t + k * 2500, b === 21 && k === 0 ? 'waiting' : 'working']);
  });
  feedEntries = [
    { at_ms: now - 165000, sid: 'd3', src: 'AG', title: tr('缩略图生成提速'), state: 'working', tool: 'Read', detail: 'src/resize.rs' },
    { at_ms: now - 130000, sid: 'd0', src: 'CC', title: tr('副屏总控台设计'), state: 'working', tool: 'Grep', detail: 'list_displays' },
    { at_ms: now - 95000, sid: 'd1', src: 'CX', title: tr('重构订单缓存层'), state: 'working', tool: 'Edit', detail: 'src/cache/store.ts' },
    { at_ms: now - 62000, sid: 'd0', src: 'CC', title: tr('副屏总控台设计'), state: 'working', tool: 'Read', detail: 'screens.py' },
    { at_ms: now - 34000, sid: 'd2', src: 'CU', title: tr('官网街机动画优化'), state: 'thinking', tool: '', detail: tr('思考中') },
  ];
  // Seed realistic 15m timelines once demo sessions are created
  const mkRibbon = (seq) => seq.map(([minAgo, st]) => ({ at_ms: now - minAgo * 60000, state: st }));
  return {
    d0: { timeline: mkRibbon([[14, 'thinking'], [12, 'working'], [8, 'thinking'], [6, 'working'], [2, 'working']]), tpsHist: [58, 64, 71, 69, 74, 78, 74] },
    d1: { timeline: mkRibbon([[13, 'idle'], [10, 'thinking'], [7, 'working'], [3, 'thinking']]), tpsHist: [49, 54, 58, 61, 59] },
    d2: { timeline: mkRibbon([[12, 'working'], [9, 'done'], [5, 'thinking'], [2, 'working']]), tpsHist: [55, 60, 63, 66] },
    d3: { timeline: mkRibbon([[14, 'working'], [11, 'working'], [6, 'thinking'], [2, 'working']]), tpsHist: [78, 84, 88] },
  };
}

function startDemo() {
  if (demoRunner) return;
  const demoSids = [...new Set(DEMO_EVENTS.map((e) => e.send.session))];
  const seeded = seedDemoHistory();
  let start = performance.now();
  let idx = 0;
  let stopped = false;
  const period = 25000;

  function pump() {
    if (stopped) return;
    if (!paused) {
      const elapsed = performance.now() - start;
      while (idx < DEMO_EVENTS.length && DEMO_EVENTS[idx].t <= elapsed) {
        const send = DEMO_EVENTS[idx++].send;
        feedLine(JSON.stringify(send), true);
        const s = sessions.get(send.session);
        if (s && seeded[send.session] && s.timeline.length <= 2) {
          s.timeline = [...seeded[send.session].timeline, ...s.timeline];
          s.tpsHist = [...seeded[send.session].tpsHist];
          scheduleRender();
        }
      }
      if (elapsed >= period) {
        for (const sid of demoSids) feedLine(JSON.stringify({ state: 'idle', session: sid, end: true }), true);
        start = performance.now();
        idx = 0;
      }
    }
    setTimeout(pump, 120);
  }
  demoRunner = {
    stop(clear) {
      stopped = true;
      if (clear) {
        for (const sid of demoSids) {
          sessions.delete(sid);
          screen.feed(JSON.stringify({ state: 'idle', session: sid, end: true }));
        }
        feedEntries = [];
        pulseEvents = [];
        toolCounts = {};
        totalCalls = 0;
        completedTurns = 0;
      }
    },
  };
  renderMeta();
  pump();
}

function stopDemo(incomingReal) {
  if (!demoRunner) return;
  const runner = demoRunner;
  demoRunner = null;
  runner.stop(true);
  renderMeta();
  if (!incomingReal) renderAll();
}

// ── Bridge exposed to app.py ─────────────────────────────────────
window.clawdDeck = {
  feed(line) { feedLine(line, false); },
  hydrate(snapshot) { hydrate(snapshot); },
  setMode(next) {
    mode = { ...mode, ...next };
    if (next.theme !== undefined) applyStyle(mode.theme);
    renderMeta();
    scheduleRender();
  },
  setMeta(next) {
    meta = { ...meta, ...next };
    renderMeta();
    computeLayout();
  },
  setPaused(on) {
    paused = Boolean(on);
    document.body.classList.toggle('paused', paused);
    if (paused) screen.pause();
    else { screen.resume(); tickClock(); computeLayout(); }
  },
  toast(text) { showToast(text); },
  approvals(list) { approvals = Array.isArray(list) ? list : []; scheduleRender(); },
  demo(on) { if (on) startDemo(); else stopDemo(false); },
  focus(sid) { focusedSid = sid || null; renderAll(); },
};

// ── Resize & Init ────────────────────────────────────────────────
const ro = new ResizeObserver(() => {
  computeLayout();
  syncCanvasSquare();
});
ro.observe(document.documentElement);
ro.observe(deckEl);
ro.observe(cabinetFrame);
computeLayout();
renderMeta();
renderAll();

const forceDemo = /[?&]demo\b/.test(location.search);
if (typeof api()?.deck_ready === 'function') {
  api().deck_ready();
} else {
  let bridged = false;
  addEventListener('pywebviewready', () => { bridged = true; api().deck_ready(); });
  setTimeout(() => { if (!bridged && !window.pywebview) startDemo(); }, forceDemo ? 50 : 500);
}
if (forceDemo) startDemo();
