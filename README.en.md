# MiqiPet

[中文](README.md)

A desktop pet that shows what your AI coding tools are doing.

Whether Claude Code, Codex, Cursor and similar tools are thinking, working, waiting for your approval or finished, the pet in the corner of your desktop shows it. When a session needs your approval, the pet flashes.

It works with Claude Code, Codex CLI, OpenCode, pi, WorkBuddy, DeepSeek Harness, Cursor, Qoder and Antigravity, and several can be hooked up at once.

<p align="center">
  <img src="images/demo.gif" width="720" alt="MiqiPet demo: four sessions, each shown as a pixel creature; a session waiting for approval turns yellow; clicking a creature brings its terminal to the front" />
</p>

The captions in the demo are in Chinese: sessions shown live, a reminder when one waits for approval, click a creature to jump to its terminal.

## Styles

11 built-in styles, switched on the Styles page of the settings window. Eight of them are shown below; the others are Departures, Greenhouse and Orbit.

<table>
  <tr>
    <td align="center"><img src="hardware/images/themes/classic.gif" width="180" alt="Classic" /><br />Classic</td>
    <td align="center"><img src="hardware/images/themes/noir.gif" width="180" alt="Noir" /><br />Noir</td>
    <td align="center"><img src="hardware/images/themes/phosphor.gif" width="180" alt="Phosphor" /><br />Phosphor</td>
    <td align="center"><img src="hardware/images/themes/arcade.gif" width="180" alt="Arcade" /><br />Arcade</td>
  </tr>
  <tr>
    <td align="center"><img src="hardware/images/themes/stage.gif" width="180" alt="Stage" /><br />Stage</td>
    <td align="center"><img src="hardware/images/themes/metro.gif" width="180" alt="Metro" /><br />Metro</td>
    <td align="center"><img src="hardware/images/themes/tower.gif" width="180" alt="Tower" /><br />Tower</td>
    <td align="center"><img src="hardware/images/themes/aquarium.gif" width="180" alt="Aquarium" /><br />Aquarium</td>
  </tr>
</table>

## Install

### macOS

For Macs with Apple silicon (M1 or later), macOS 11 or later.

1. Open [miqi.dev](https://miqi.dev) and download the macOS version.
2. Open the downloaded file and drag MiqiPet into the Applications folder.
3. Double-click MiqiPet in Applications.

### Windows

For Windows 10 / 11 (64-bit).

1. Open [miqi.dev](https://miqi.dev) and download the Windows version.
2. Unzip the download into a folder that stays in place, for example in Documents.
3. Double-click MiqiPet.exe in that folder.

If "Windows protected your PC" appears the first time, click "More info", then "Run anyway". If WebView2 is reported missing, install it as prompted and open MiqiPet again.

## First run

The settings window opens by itself. Follow the first-run guide: on the step that connects your tools, click the connect button for each tool you use. Afterwards, the MiqiPet icon in the menu bar (the system tray on Windows) opens the settings and switches styles at any time.

The interface is in Chinese.

## Updates

When a new version is available, the menu shows a notice. One click downloads and installs it.

## Network and privacy

MiqiPet goes online only to check for and download updates. The update check asks the update server for the latest version; the request carries only MiqiPet's version number, the operating system and the processor architecture. No account is needed and no usage data is collected.

The automatic update check can be turned off on the Settings page of the settings window. After that, the server is asked only when you click the check button.

## Development

Running from source, building and contributing are described in [CONTRIBUTING.md](CONTRIBUTING.md) (in Chinese). Reporting security issues is described in [SECURITY.md](SECURITY.md).

## License

Copyright © 2026 MiqiPet

MiqiPet's code, firmware and built-in styles are released under the [GNU General Public License, version 3](LICENSE) (GPL-3.0-only).

- The name "MiqiPet" and its icon are not covered by the GPL: a modified version published from this repository needs another name and icon.
- Claude Code, Codex, Cursor and other third-party names and logos belong to their owners. They appear in MiqiPet only to identify the tools it connects to. MiqiPet is not affiliated with these companies, and these names and logos are not covered by the GPL.
- Third-party components and their licenses are listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
