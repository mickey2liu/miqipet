# 参与贡献

欢迎提 issue 和 PR。issue 里写清楚系统版本、MiqiPet 版本、做了什么、看到了什么；有截图更好。

## 许可证

本仓库的代码和内置样式都以 [MIT 许可证](LICENSE)发布。提交 PR 即表示你同意你的贡献也以 MIT 许可证发布。

「MiqiPet」这个名字和图标不在 MIT 许可证的授权范围内：基于本仓库发布的修改版，请换一个名字和图标，并把 `core.py` 里的 `SOURCE_URL` 改成你自己的源码地址。

各工具的名称和标志（`web/icons/`、样式里各工具的小人）归各自所有者，也不在 MIT 许可证的授权范围内。第三方组件见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)；加了或换了依赖、字体、宠物画面用到的库，请同步更新它。

## 不接收新样式

这个仓库不接收新样式（新主题）的 PR，社区样式以后会有单独的项目。修样式里的 bug 可以提。

## 从源码运行

需要 [uv](https://docs.astral.sh/uv/)：

```bash
uv run app.py
```

已经装了 MiqiPet 并且正在运行时，上面的命令只会打开已经在跑的那个的设置窗口，先退出它再运行。

改了宠物画面的绘制（`firmware/miqipet/`）要重新构建宠物用的 WebAssembly 并逐帧比对，需要 Emscripten：

```bash
uv run tools/build.py --verify
```

hook、daemon 和 app 之间的行协议定义在 [hook/protocol.json](hook/protocol.json)，各端各自实现。改了协议、插件版本或 daemon 的依赖后跑一遍一致性检查（CI 也会跑）：

```bash
uv run tools/check.py
```

界面有中文和英文两种语言。代码里的界面文字写中文，并放进 `tr()`：Python 里是 `tr("…")`（带值写成 `tr("已切到 {0}", name)`，不要用 f-string），页面脚本里是 `tr('…')`；页面的静态标记不用处理。加了或改了界面文字，要在 [web/locales/en.js](web/locales/en.js) 里补上英文，`tools/check.py` 会指出缺了哪些。要加一种语言，照着 `en.js` 再写一份词典。

提交前跑一遍 `uv run tools/verify.py`：它按你改了什么，串起一致性检查、页面脚本的语法检查、宠物画面的逐帧比对和 macOS 上的端到端实测（`--all` 全跑）。再手动试一遍改到的功能。

## 打包

macOS（Apple 芯片）在本机打，需要 `librsvg`（`brew install librsvg`）。没有 Developer ID 证书时是 ad-hoc 签名，打出来的 app 只能在本机打开：

```bash
tools/release.sh --skip-notarize    # 输出到 build/out/
```

Windows 和 Linux 的包由 GitHub Actions 打（`.github/workflows/windows.yml`、`linux.yml`），脚本是 `tools/release_win.py` 和 `tools/release_linux.py`。

## 安全问题

安全漏洞请不要提公开 issue，按 [SECURITY.md](SECURITY.md) 的方式报告。
