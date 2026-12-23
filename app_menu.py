"""The menu's part of DesktopApp: its content, shared by the macOS menu and the tray, and what its items do.

A mixin of app.DesktopApp: the methods use the state its __init__ sets up."""

import json
import sys
import threading

from appdefs import MAX_MENU_SESSIONS, STATE_TEXT
from applog import log
from login_item import login_enabled, set_login
from screens import list_displays, resolve_deck_display
from i18n import tr


class MenuMixin:
    def refresh_menu(self) -> None:
        if self.tray is not None:
            self.tray.refresh()

    def popup_menu(self) -> None:
        if self.tray is not None:
            self.tray.popup()

    # ── menu content, shared by the macOS menu and the tray ──

    def menu_items(self) -> list:
        _, count, waiting = self.alerts.summary()
        sessions = (tr("{0} 个会话", count) + (tr("，{0} 个在等你", waiting) if waiting else "")) if self.daemon_connected else tr("后台没有运行")
        p = self.prefs
        return [
            {"label": sessions, "disabled": True},
            *self.session_menu(),
            None,
            {"label": tr("显示桌面宠物"), "checked": p["show"], "action": ("pref", "show", not p["show"])},
            {"label": tr("显示副屏看板"), "checked": self.deck_visible,
             "action": ("deck_toggle",)},
            {"label": tr("副屏看板"), "submenu": self.deck_menu()},
            {"label": tr("等你或出错时通知"), "checked": p["notify"], "action": ("pref", "notify", not p["notify"])},
            {"label": tr("提示音"), "checked": p["sound"], "action": ("pref", "sound", not p["sound"])},
            {"label": tr("在这里直接批准（Claude Code）"), "checked": p["approve"], "action": ("pref", "approve", not p["approve"])},
            {"label": tr("宠物大小"), "submenu": [
                {"label": f"{n}×", "checked": p["scale"] == n, "action": ("pref", "scale", n)} for n in (1, 2)]},
            {"label": tr("宠物层级"), "submenu": [
                {"label": name, "checked": p["level"] == level, "action": ("pref", "level", level)}
                for level, name in (("top", tr("置顶")), ("normal", tr("普通窗口")), ("desktop", tr("贴在桌面上")))]},
            {"label": tr("鼠标穿透"), "checked": p["click_through"], "action": ("pref", "click_through", not p["click_through"])},
            *([{"label": tr("全屏应用上也显示"), "checked": p["fullscreen"], "action": ("pref", "fullscreen", not p["fullscreen"])}]
              if sys.platform == "darwin" else []),   # Windows, Linux: a topmost window already shows over full-screen apps
            {"label": tr("眼睛跟着鼠标"), "checked": p["gaze"], "action": ("pref", "gaze", not p["gaze"])},
            None,
            {"label": tr("样式"), "submenu": self.style_menu()},
            {"label": tr("设置…"), "action": ("settings",)},
            None,
            *self.update_menu(),
            {"label": tr("登录时启动"), "checked": login_enabled(), "action": ("login", not login_enabled())},
            {"label": tr("退出 MiqiPet"), "action": ("quit",)},
        ]

    def session_menu(self) -> list:
        """The sessions waiting for the user (or failed) as top-level lines, every session in a
        submenu; a click brings its terminal forward (jump.py). Nothing while no daemon."""
        if not self.daemon_connected:
            return []
        import jump
        listing = self.alerts.listing()
        if not listing:
            return []

        def line(s, prefix=""):
            where = jump.describe(s["x"]) if isinstance(s.get("x"), dict) else ""
            state = tr(STATE_TEXT.get(s["own"], s["own"]))
            if s["level"] == "waiting" and s["own"] != "waiting":
                state = tr("子代理等你批准")
            text = f"{prefix}{self.alerts.label(s)} · {state}" + (f" · {where}" if where else "")
            return {"label": text[:60], "action": ("jump", s["id"])}

        urgent = [s for s in listing if s["level"]]
        items = self.approval_menu({s["id"]: s for s in listing})
        items += [line(s, tr("⚠ 去看看：") if s["level"] == "error" else tr("⏳ 去看看：")) for s in urgent[:5]]
        items.append({"label": tr("跳到会话"), "submenu": [line(s) for s in listing[:MAX_MENU_SESSIONS]]})
        return items

    def approvals_changed(self) -> None:
        """The permission requests waiting for an answer changed (approvals.py): the menu, the pet
        and the Command Deck all show them. Reached from any thread, the GUI thread included: the
        menu opening (its listing sweeps the requests whose hook is gone) and the system asking the
        app to quit. run_js waits for the GUI thread to run the script, so on that thread it would
        wait for itself: the pages are told from another one."""
        self.refresh_menu()
        if self.quitting:
            return   # the windows are closing
        if threading.current_thread() is threading.main_thread():
            threading.Thread(target=self.push_approvals, name="approvals-push", daemon=True).start()
        else:
            self.push_approvals()

    def push_approvals(self) -> None:
        """What waits for an answer, to the pet (clawd.approvals: a bar along its bottom, 允许 / 拒绝)
        and to the Command Deck (clawdDeck.approvals: buttons on the session's card and on the alert
        strip). The pet's buttons need its window to take clicks: with 鼠标穿透 on it only shows what
        is asked. Each page answers its own way: the pet through clawd.takeClick() (PetApi stays as
        it is), the deck through DeckApi.approve."""
        sessions = {s["id"]: s for s in self.alerts.listing()}
        cards = [{**a, "title": self.alerts.label(sessions[a["session"]]) if a["session"] in sessions else a["session"]}
                 for a in self.approvals.listing()]
        for a in cards:
            a.pop("at", None)
        data = json.dumps(cards, ensure_ascii=False)
        if self.pet is not None and self.pet_is_ready:
            try:
                buttons = json.dumps(not self.prefs["click_through"])
                self.pet.run_js(f"window.clawd && clawd.approvals && clawd.approvals({data}, {buttons})")
            except Exception as e:   # noqa: BLE001
                log(f"pet approvals: {e}")
        if self.deck is not None and self.deck_is_ready:
            try:
                self.deck.run_js(f"window.clawdDeck && clawdDeck.approvals && clawdDeck.approvals({data})")
            except Exception as e:   # noqa: BLE001
                log(f"deck approvals: {e}")

    def approval_menu(self, sessions: dict) -> list:
        """The permission requests waiting for an answer (approvals.py), each as 允许 / 始终允许 / 拒绝
        lines under what is being asked. The terminal's own prompt stays open: these are a second
        place to answer from."""
        items = []
        for a in self.approvals.listing()[:3]:
            s = sessions.get(a["session"])
            who = self.alerts.label(s) if s else a["session"]
            what = a["tool"] + (f" · {a['detail']}" if a["detail"] else "")
            items.append({"label": tr("{0} 请求批准：{1}", who, what)[:90], "disabled": True})
            items.append({"label": tr("    ✓ 允许"), "action": ("approve", a["id"], "allow")})
            if a["always"]:
                items.append({"label": tr("    ✓ 始终允许 {0}", a['always'])[:70], "action": ("approve", a["id"], "always")})
            items.append({"label": tr("    ✗ 拒绝"), "action": ("approve", a["id"], "deny")})
        if items:
            items.append(None)
        return items

    def update_menu(self) -> list:
        """The updater's state as menu lines (updater.py's state machine). One click on the "available"
        line downloads, verifies, installs and relaunches; nothing is downloaded before that."""
        u = self.updater.status()
        state, v = u["state"], u["version"]
        if state == "checking":
            return [{"label": tr("正在检查更新…"), "disabled": True}]
        if state == "available":
            if u["has_zip"]:
                return [{"label": tr("有新版本 v{0}，下载并安装", v), "action": ("update", "install")}]
            return [{"label": tr("有新版本 v{0}，打开下载页", v), "action": ("update", "page")}]
        if state == "downloading":
            return [{"label": tr("正在下载 v{0}… {1}%", v, u['pct']), "disabled": True}]
        if state == "ready":
            items = [{"label": tr("安装 v{0} 并重启", v), "action": ("update", "install")}]
            if u["error"]:
                items.insert(0, {"label": tr("更新失败：{0}", u['error']), "disabled": True})
            return items
        if state == "error":
            items = [{"label": tr("更新失败：{0}", u['error']), "disabled": True}]
            if v and u["has_zip"]:
                items.append({"label": tr("重试：下载并安装 v{0}", v), "action": ("update", "install")})
            else:
                items.append({"label": tr("再检查一次更新"), "action": ("update", "check")})
            return items
        if u["checked_at"]:
            return [{"label": tr("MiqiPet v{0}，已是最新", u['current']), "disabled": True},
                    {"label": tr("检查更新"), "action": ("update", "check")}]
        return [{"label": tr("检查更新"), "action": ("update", "check")}]

    def style_menu(self) -> list:
        theme = self.prefs["theme"]
        return [{"label": t["name"], "checked": t["id"] == theme, "action": ("pref", "theme", t["id"])} for t in self.themes]

    def deck_menu(self) -> list:
        p = self.prefs
        displays = list_displays()
        has_sec = any(not d.get("primary") for d in displays)
        items = []
        if not has_sec:
            items.append({"label": tr("当前未连接副屏"), "disabled": True})
        elif self.deck_visible and self.deck_display:
            items.append({"label": tr("正在显示：{0}", self.deck_display['name']), "disabled": True})
        items.append({"label": tr("在主屏预览") if not self.deck_preview else tr("关闭主屏预览"),
                      "checked": self.deck_preview, "action": ("deck_preview", not self.deck_preview)})
        items.append({"label": tr("接入副屏时自动显示"), "checked": p["deck_auto"],
                      "action": ("pref", "deck_auto", not p["deck_auto"])})
        items.append(None)
        screen_sub = [
            {"label": tr("自动选择副屏") + ("" if has_sec else tr("（待连接）")),
             "checked": p["deck_screen"] == "secondary", "action": ("pref", "deck_screen", "secondary")},
        ]
        for d in displays:
            bw, bh = d["bounds"][2], d["bounds"][3]
            tag = tr("主屏") if d["primary"] else tr("副屏")
            screen_sub.append({
                "label": tr("{0}（{1} · {2}×{3}）", d["name"], tag, bw, bh),
                "checked": p["deck_screen"] == d["id"] or (p["deck_screen"] == "primary" and d["primary"]),
                "action": ("pref", "deck_screen", d["id"]),
            })
        items.append({"label": tr("目标屏幕"), "submenu": screen_sub})
        items.append({"label": tr("看板层级"), "submenu": [
            {"label": name, "checked": p["deck_level"] == lv, "action": ("pref", "deck_level", lv)}
            for lv, name in (("normal", tr("普通窗口")), ("desktop", tr("贴在桌面上")), ("top", tr("置顶")))]})
        items.append({"label": tr("副屏看板设置…"), "action": ("settings", "deck")})
        return items

    def do(self, action: tuple) -> None:
        kind = action[0]
        if kind == "pref":
            self.set_pref(action[1], action[2])
        elif kind == "deck_toggle":
            if self.deck_preview or self.deck_visible:
                self.dismiss_deck()
            elif resolve_deck_display(list_displays(), self.prefs["deck_screen"]) is None:
                # 目标屏幕没接（比如只有一块屏）：开着 deck_show 也只是干等，点了看不到任何东西，改成在主屏临时预览
                if self.prefs["deck_show"]:
                    self.set_pref("deck_show", False)
                self.set_deck_preview(True)
            else:
                self.set_pref("deck_show", True)
        elif kind == "deck_preview":
            self.set_deck_preview(action[1])
        elif kind == "settings":
            self.open_settings(*action[1:])
        elif kind == "login":
            error = set_login(action[1])
            if error:
                log(error)
            self.refresh_menu()
        elif kind == "update":
            if action[1] == "check":
                self.updater.check(manual=True)
            elif action[1] == "install":
                self.updater.install()
            elif action[1] == "page":
                self.open_update_page()
        elif kind == "jump":
            self.jump_to(action[1], source="menu")
        elif kind == "approve":
            self.approvals.decide(action[1], action[2])
        elif kind == "quit":
            self.quit()
