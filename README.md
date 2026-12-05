# MiqiPet

[English](README.en.md)

你的 AI 编程工具在忙什么，桌面上的小宠物都告诉你。

Claude Code、Codex、Cursor 这些工具在思考、在干活、在等你点头，还是已经做完了，看一眼桌面角落就知道。需要你批准的时候，宠物会闪一下提醒你。

支持 Claude Code、Codex CLI、OpenCode、pi、WorkBuddy、DeepSeek Harness、Cursor、Qoder 和 Antigravity，可以同时接入多个。

<p align="center">
  <img src="images/demo.gif" width="720" alt="MiqiPet 演示：四个会话各显示为一个小人；有会话等待批准时小人变黄；点小人跳到它所在的终端" />
</p>

## 样式

内置 11 个样式，在设置窗口的「样式」页切换。下面是其中 8 个，另有航班屏、温室和太空站。

<table>
  <tr>
    <td align="center"><img src="hardware/images/themes/classic.gif" width="180" alt="经典" /><br />经典</td>
    <td align="center"><img src="hardware/images/themes/noir.gif" width="180" alt="午夜" /><br />午夜</td>
    <td align="center"><img src="hardware/images/themes/phosphor.gif" width="180" alt="荧光终端" /><br />荧光终端</td>
    <td align="center"><img src="hardware/images/themes/arcade.gif" width="180" alt="街机" /><br />街机</td>
  </tr>
  <tr>
    <td align="center"><img src="hardware/images/themes/stage.gif" width="180" alt="剧场" /><br />剧场</td>
    <td align="center"><img src="hardware/images/themes/metro.gif" width="180" alt="地铁线路" /><br />地铁线路</td>
    <td align="center"><img src="hardware/images/themes/tower.gif" width="180" alt="深夜公寓" /><br />深夜公寓</td>
    <td align="center"><img src="hardware/images/themes/aquarium.gif" width="180" alt="水族箱" /><br />水族箱</td>
  </tr>
</table>

## 安装

### macOS

适用于 Apple 芯片（M1 及以后）的 Mac，macOS 11 及以上。

1. 打开 [miqi.dev](https://miqi.dev)，下载 macOS 版。
2. 打开下载好的文件，把 MiqiPet 拖进「应用程序」文件夹。
3. 在「应用程序」里双击 MiqiPet 打开。

### Windows

适用于 Windows 10 / 11（64 位）。

1. 打开 [miqi.dev](https://miqi.dev)，下载 Windows 版。
2. 把下载的压缩包解压到一个固定的文件夹，比如「文档」里。
3. 双击文件夹里的 MiqiPet.exe 打开。

第一次打开时如果出现「Windows 已保护你的电脑」，点「更多信息」，再点「仍要运行」。如果提示缺少 WebView2，按提示安装后再打开一次。

## 第一次打开

设置窗口会自动弹出，跟着新手引导走一遍就好：在「接入工具」这一步，给你在用的工具点「接入」。之后在菜单栏（Windows 上是右下角托盘）的 MiqiPet 图标里，随时可以打开设置、换样式。

## 更新

有新版本时，菜单里会出现提示，点一下就能下载安装。

## 联网和隐私

MiqiPet 只在检查和下载更新时联网。检查更新时向更新服务器查询最新版本，请求里只有 MiqiPet 的版本号、系统类型和处理器架构。不需要账号，不收集使用数据。

自动检查更新可以在设置窗口的「设置」页关闭，关闭后只在点「检查更新」时查询。

## 参与开发

从源码运行、构建和提交改动的说明见 [CONTRIBUTING.md](CONTRIBUTING.md)，安全问题的报告方式见 [SECURITY.md](SECURITY.md)。

## 许可证

Copyright © 2026 MiqiPet

MiqiPet 的代码、固件和内置样式以 [GNU 通用公共许可证第 3 版](LICENSE)（GPL-3.0-only）发布。

- 「MiqiPet」这个名字和图标不在 GPL 授权范围内：基于本仓库发布的修改版，请换一个名字和图标。
- Claude Code、Codex、Cursor 等第三方名称和标志归各自所有者。它们出现在 MiqiPet 里只是为了标明接入的是哪个工具，MiqiPet 与这些公司没有关联，这些名称和标志也不在 GPL 授权范围内。
- 用到的第三方组件和它们的许可证见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。
