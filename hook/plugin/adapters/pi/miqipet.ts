// MiqiPet extension for pi — pushes states straight to the daemon over TCP (no
// uv process per event, so order holds and the last state survives a fast exit).
// hook.py is only used to autostart the daemon.

import { execFile } from "node:child_process";
import { readFileSync } from "node:fs";
import { connect } from "node:net";
import { homedir, userInfo } from "node:os";
import { basename, dirname, join } from "node:path";

let identity: Record<string, string> = { session: `pi${process.pid.toString(36)}`, name: basename(process.cwd()).slice(0, 16), src: "PI" };

// Where the session lives, for the desktop app ("x", like hook.py's desktop_fields):
// the folder, this process (the CLI itself: live, the session ends with it),
// the terminal app, and its tab for iTerm2 (ITERM_SESSION_ID) and Terminal.app (the tty, asked once).
const X: Record<string, string | number> = { cwd: process.cwd(), pid: process.pid, live: 1 };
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

function configFile(): string {
  if (process.env.MIQIPET_CONFIG) return process.env.MIQIPET_CONFIG;
  let home: string;
  try {
    home = userInfo().homedir;
  } catch {
    home = homedir();
  }
  return join(home, ".miqipet", "config.json");
}

function endpoint(): { port: number; token: string } | null {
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

function send(state: string, event: string, tool = "", extra: object = {}): Promise<void> {
  tool = String(tool || "").slice(0, 32);   // the protocol's limit
  return new Promise((resolve) => {
    const at = endpoint();
    if (!at) return resolve(); // no daemon: the desktop app is not running
    const socket = connect(at.port, "127.0.0.1");
    socket.on("error", () => {}); // daemon not responding; silently drop
    socket.on("close", () => resolve());
    socket.setTimeout(300, () => socket.destroy());
    // The daemon checks the token and takes it off before anything is forwarded
    // A follower's line (identity.agent: a subagent's pi process) carries no x, like hook.py's
    socket.end(JSON.stringify({ state, event, tool, ...identity, ...(identity.agent ? {} : { x: X }), ...extra, token: at.token }) + "\n");
  });
}

function follower(pi: any, owner: string): void {
  identity = { ...identity, session: `pi${Number(owner).toString(36)}`, agent: String(process.pid).slice(-6) };
  const leave = (event: string) => send("done", event, "", { gone: true });
  pi.on("session_start", (event: any) => {
    if (event.reason !== "reload") send("thinking", "session_start");
  });
  pi.on("before_agent_start", () => send("thinking", "before_agent_start"));
  pi.on("tool_execution_start", (event: any) => send("working", "tool_execution_start", event.toolName));
  pi.on("tool_execution_end", (event: any) => send("working", "tool_execution_end", event.toolName));
  pi.on("ui_prompt_start", () => send("waiting", "ui_prompt_start"));
  pi.on("ui_prompt_end", () => send("working", "ui_prompt_end"));
  pi.on("agent_settled", () => leave("agent_settled"));
  pi.on("session_shutdown", async (event: any) => {
    if (event.reason !== "reload") await leave("session_shutdown");
  });
}

export default function (pi: any): void {
  // Subagents are pi child processes that load this extension too; only the
  // top-level process drives the main creature, the rest show as its followers.
  const owner = process.env.MIQIPET_PI_OWNER;
  if (owner && owner !== String(process.pid)) return follower(pi, owner);
  process.env.MIQIPET_PI_OWNER = String(process.pid);

  let running = false;
  let failed = false;

  pi.on("session_start", (event: any) => {
    if (event.reason === "reload") return;
    send("idle", "session_start");
  });
  pi.on("before_agent_start", () => {
    running = true;
    failed = false;
    send("thinking", "before_agent_start");
  });
  pi.on("tool_execution_start", (event: any) => {
    send("working", "tool_execution_start", event.toolName);
  });
  pi.on("tool_execution_end", (event: any) => {
    // A failed tool (e.g. `diff` exiting 1) doesn't stop the agent.
    send("working", "tool_execution_end", event.toolName);
  });
  pi.on("message_end", (event: any) => {
    if (event.message?.role === "assistant") failed = event.message.stopReason === "error";
  });
  pi.on("ui_prompt_start", () => {
    if (running) send("waiting", "ui_prompt_start");
  });
  pi.on("ui_prompt_end", () => {
    if (running) send("working", "ui_prompt_end");
  });
  pi.on("session_before_compact", () => {
    send("thinking", "session_before_compact");
  });
  // A manual /compact runs with no turn in flight, so "working" would stick.
  const afterCompact = (event: any) => {
    send(running ? "working" : "idle", event.type);
  };
  pi.on("session_compact", afterCompact);
  pi.on("session_compact_failed", afterCompact);
  // agent_end is not final (retries, compaction, queued work); agent_settled is.
  pi.on("agent_settled", (event: any) => {
    running = false;
    send(event.aborted ? "idle" : failed ? "error" : "done", "agent_settled");
  });
  pi.on("session_shutdown", async (event: any) => {
    if (event.reason === "quit") await send("idle", "session_shutdown", "", { end: true });
  });
}
