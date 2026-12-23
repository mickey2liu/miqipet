// MiqiPet plugin for opencode >= 2.0 — pushes states straight to the daemon over
// TCP (one uv process per event would lose the last state: `opencode run` exits
// milliseconds after the turn).
// Exports a plain object so it needs no @opencode/plugin install.

import { execFile } from "node:child_process";
import { readFileSync } from "node:fs";
import { connect } from "node:net";
import { homedir, userInfo } from "node:os";
import { basename, dirname, join } from "node:path";

// One creature per process; child sessions show as followers above it.
const IDENTITY = { session: `oc${process.pid.toString(36)}`, name: basename(process.cwd()).slice(0, 16), src: "OC" };

// Where the session lives, for the desktop app ("x", like hook.py's desktop_fields):
// the folder, this process (the CLI itself: live, the session ends with it),
// the terminal app, and its tab for iTerm2 (ITERM_SESSION_ID) and Terminal.app (the tty, asked once).
const X = { cwd: process.cwd(), pid: process.pid, live: 1 };
{
  const env = process.env;
  let term = env.__CFBundleIdentifier || env.TERM_PROGRAM || (env.WT_SESSION ? "windows-terminal" : "");
  // the pane inside a multiplexer or terminal, for the desktop jump (hook.py place_fields)
  if (env.HC_TERMINAL_ID) { X.hc = env.HC_TERMINAL_ID.slice(0, 32); term = "dev.herdr.app"; }
  if (env.TMUX && env.TMUX_PANE) { X.tmux = env.TMUX_PANE.slice(0, 16); X.tsock = env.TMUX.split(",")[0].slice(0, 200); }
  if (env.WEZTERM_PANE) X.wez = env.WEZTERM_PANE.slice(0, 16);
  if (env.KITTY_WINDOW_ID) {
    X.kitty = env.KITTY_WINDOW_ID.slice(0, 16);
    if (env.KITTY_LISTEN_ON) X.ksock = env.KITTY_LISTEN_ON.slice(0, 200);
  }
  if (env.TERM_PROGRAM === "vscode") X.vsc = 1;
  if (term) X.term = term.slice(0, 64);
  if (env.ITERM_SESSION_ID) X.iterm = env.ITERM_SESSION_ID.slice(0, 64);
  else if (term === "com.apple.Terminal" || term === "Apple_Terminal") {
    try {
      execFile("ps", ["-o", "tty=", "-p", String(process.pid)], { timeout: 1000 }, (error, out) => {
        const tty = error ? "" : String(out).trim();
        if (tty && tty !== "?" && tty !== "??") X.tty = "/dev/" + tty;
      }).on("error", () => {}); // no ps must never break the agent
    } catch {}
  }
}

// The daemon's portfile, <config dir>/daemon.port: line 1 the port, line 2 the token every line
// carries. Same rules as hook.py: MIQIPET_CONFIG names config.json, else ~/.miqipet of the account
// (not $HOME, which a sandbox can replace). The desktop app starts the daemon: with no app running
// there is no portfile and nothing is sent.

function configFile() {
  if (process.env.MIQIPET_CONFIG) return process.env.MIQIPET_CONFIG;
  let home;
  try {
    home = userInfo().homedir;
  } catch {
    home = homedir();
  }
  return join(home, ".miqipet", "config.json");
}

function endpoint() {
  let lines;
  try {
    lines = readFileSync(join(dirname(configFile()), "daemon.port"), "utf8").split(/\r?\n/);
  } catch {
    return null;
  }
  const port = Number(lines[0].trim());
  const token = (lines[1] ?? "").trim();
  return Number.isInteger(port) && port > 0 && port < 65536 && token ? { port, token } : null;
}

function send(state, event, extra = {}) {
  const at = endpoint();
  if (!at) return; // no daemon: the desktop app is not running
  const socket = connect(at.port, "127.0.0.1");
  socket.on("error", () => {}); // daemon not responding; silently drop
  socket.setTimeout(300, () => socket.destroy());
  // The daemon checks the token and takes it off before anything is forwarded
  // A follower's line (extra.agent) carries no x, like hook.py's
  socket.end(JSON.stringify({ state, event, tool: "", ...IDENTITY, ...(extra.agent ? {} : { x: X }), ...extra, token: at.token }) + "\n");
}

const END_STATES = {
  "session.execution.succeeded": "done",
  "session.execution.failed": "error",
  "session.execution.interrupted": "idle",
};

// Child session events -> follower state; done also removes the follower
const CHILD_STATES = {
  "session.execution.started": "thinking",
  "session.execution.succeeded": "done",
  "session.execution.failed": "done",
  "session.execution.interrupted": "done",
  "session.deleted": "done",
  "session.tool.called": "working",
  "session.tool.success": "working",
  "session.tool.failed": "working",
  "permission.asked": "waiting",
  "permission.replied": "working",
  "form.created": "waiting",
  "form.replied": "working",
  "form.cancelled": "working",
  "session.compaction.started": "thinking",
  "session.compaction.ended": "working",
  "session.compaction.failed": "working",
};

function sendChild(session, type) {
  const state = CHILD_STATES[type];
  if (state) send(state, type, { agent: session.slice(-6), ...(state === "done" ? { gone: true } : {}) });
}

export default {
  id: "miqipet",
  async setup(ctx) {
    // Subagents are child sessions in-process; they must not drive the main creature.
    const children = new Set();
    const running = new Set();

    const onEvent = ({ type, data }) => {
      const session = data?.sessionID;
      if (children.has(session)) {
        sendChild(session, type);
        if (type === "session.deleted") children.delete(session);
        return;
      }
      switch (type) {
        case "session.created":
          if (data.parentID) {
            children.add(session);
            sendChild(session, "session.execution.started");
          }
          break;
        case "session.execution.started":
          running.add(session);
          send("thinking", type);
          break;
        case "session.execution.succeeded":
        case "session.execution.failed":
        case "session.execution.interrupted":
          running.delete(session);
          send(END_STATES[type], type);
          break;
        case "session.tool.called":
        case "session.tool.success":
        case "session.tool.failed": // e.g. `diff` exiting 1; the agent carries on
        case "permission.replied":
        case "form.replied":
        case "form.cancelled":
          send("working", type);
          break;
        case "permission.asked":
        case "form.created":
          send("waiting", type);
          break;
        case "session.compaction.started":
          send("thinking", type);
          break;
        case "session.compaction.ended":
        case "session.compaction.failed":
          // A manual /compact runs with no turn in flight, so "working" would stick.
          send(running.size > 0 ? "working" : "idle", type);
          break;
      }
    };

    const controller = new AbortController();
    void (async () => {
      for await (const event of ctx.event.subscribe({ signal: controller.signal })) onEvent(event);
    })().catch(() => {}); // aborted on unload

    // Resumed sessions never emit session.created, so say so on load.
    send("idle", "plugin.setup");
    return () => controller.abort();
  },
};
