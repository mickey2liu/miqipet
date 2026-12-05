# MiqiPet Buddy（硬件说明）

MiqiPet Buddy 是配套的 ESP32-C3 + ST7789 1.54" TFT 桌面小屏摆件，实时显示 **Claude Code** / **Codex CLI** / **OpenCode** / **pi** / **WorkBuddy** / **DeepSeek Harness** / **Cursor** / **Qoder** / **Antigravity**（共 9 个工具）的运行状态。每个会话是一只像素小生物，显示会话标题和当前状态；多个 agent 可以同时用。支持 macOS / Linux / Windows。

> 用 **MiqiPet 桌面 app** 管理：用 `MIQIPET_BUDDY=1` 启动 app 后，设置窗口会多出「Buddy」页，可以查看状态、调方向和亮度、切换样式、从文件烧录固件；在「02 工具接入」页接入各 agent。本目录是接线和手动烧录的说明。

<p align="center">
  <img src="images/hero.png" width="48%" alt="MiqiPet on a coding desk next to a MacBook, its screen showing four sessions as a squad of pixel creatures" />
  <img src="images/with-claude-pandas.jpg" width="48%" alt="MiqiPet showing three sessions, flanked by two panda figurines" />
</p>

## 屏幕样式

当前固件共内置 **11 个主题**（下方展示 01–08 的预览动图，另有 `101 航班屏`、`102 温室`、`103 太空站`）：

<table>
  <tr>
    <td align="center" width="33%"><img src="images/themes/classic.gif" width="240" alt="经典" /><br /><b>01 经典</b>（默认）</td>
    <td align="center" width="33%"><img src="images/themes/noir.gif" width="240" alt="午夜" /><br /><b>02 午夜</b></td>
    <td align="center" width="33%"><img src="images/themes/phosphor.gif" width="240" alt="荧光终端" /><br /><b>03 荧光终端</b></td>
  </tr>
  <tr>
    <td align="center"><img src="images/themes/arcade.gif" width="240" alt="街机" /><br /><b>04 街机</b></td>
    <td align="center"><img src="images/themes/stage.gif" width="240" alt="剧场" /><br /><b>05 剧场</b></td>
    <td align="center"><img src="images/themes/metro.gif" width="240" alt="地铁线路" /><br /><b>06 地铁线路</b></td>
  </tr>
  <tr>
    <td align="center"><img src="images/themes/tower.gif" width="240" alt="深夜公寓" /><br /><b>07 深夜公寓</b></td>
    <td align="center"><img src="images/themes/aquarium.gif" width="240" alt="水族箱" /><br /><b>08 水族箱</b></td>
  </tr>
</table>

## 硬件接线与手动安装（开发者）

需要一块 ESP32-C3 和一块 ST7789 1.54" 240×240 SPI 屏，按下表接线后用数据线插到电脑上。

### 接线（VCC 接 3.3V，**不要接 5V**）

| Display | ESP32-C3 |
| ------- | -------- |
| VCC     | 3V3      |
| GND     | GND      |
| SDA     | GPIO 10  |
| SCL     | GPIO 8   |
| RES     | GPIO 2   |
| DC      | GPIO 1   |
| CS      | GPIO 4   |
| BL      | GPIO 3   |

### 手动安装步骤

在仓库根目录执行以下命令。`<串口>` 换成板子的串口：macOS 用 `ls /dev/cu.usbmodem*` 查，Linux 用 `ls /dev/ttyACM*`（没权限就 `sudo usermod -aG dialout $USER` 后重新登录），Windows 在设备管理器里看 COM 号。

**1. 烧固件**，下面三种方式选一种：

- **方式一：通过 MiqiPet 桌面 app**（推荐）。先拿到 `.bin` 镜像（方式二的 Release，或方式三自己编译），在设置窗口「Buddy」页点「从文件烧录…」选它（app 会释放串口、用 esptool 烧录并恢复设置）。
- **方式二：烧录预编译 `.bin` 镜像**。本仓库的 CI 会在改动 `firmware/miqipet/` 后发布 `fw-<sha7>` Release（`miqipet-esp32c3.bin`）；拿到镜像后直接烧：
  ```bash
  uvx --no-build-package cryptography esptool --chip esp32c3 --port <串口> write-flash 0x0 miqipet-esp32c3.bin
  ```
  合并镜像会清掉板子 NVS 中保存的设置，烧完在 app 的「Buddy」页重新设置样式、方向和亮度。
- **方式三：从源码编译**。改了固件或接线不一样时用，先装 [arduino-cli](https://arduino.github.io/arduino-cli/latest/installation/)，接线不同则改 `firmware/miqipet/miqipet.ino` 里的引脚：
  ```bash
  arduino-cli core update-index --additional-urls https://raw.githubusercontent.com/espressif/arduino-esp32/gh-pages/package_esp32_index.json
  arduino-cli core install esp32:esp32 --additional-urls https://raw.githubusercontent.com/espressif/arduino-esp32/gh-pages/package_esp32_index.json
  arduino-cli lib install "Adafruit GFX Library" "Adafruit ST7735 and ST7789 Library" "ArduinoJson" "U8g2_for_Adafruit_GFX"
  arduino-cli compile -b esp32:esp32:esp32c3:CDCOnBoot=cdc,CPUFreq=160,UploadSpeed=921600 firmware/miqipet
  arduino-cli upload -p <串口> -b esp32:esp32:esp32c3:CDCOnBoot=cdc,CPUFreq=160,UploadSpeed=921600 firmware/miqipet
  ```

烧不进去：先关掉串口监视器并停掉后台 daemon（`pkill -f scripts/daemon.py`）；还不行就按住板子上的 BOOT 键再插 USB 重试。

**2. 接上 agent**：在 MiqiPet 桌面 app「02 工具接入」页一键接入。

**3. 测试**：在 app 的「Buddy」页点「发一个测试小人」，屏幕上会出现测试小人，干一会儿活再离开。然后新开一个 agent 会话发句话，屏幕上就会出现它。

## 换样式

在 MiqiPet 桌面 app 的「01 样式」（切到 Buddy 模式）或「Buddy」页调整。

## 屏幕上显示什么

| 状态 | 经典主题里 | 什么时候 |
| --- | --- | --- |
| Idle | 灰 | 空闲 |
| Thinking | 蓝，齿轮 | 你发了消息，模型在想 |
| Working | 绿，键盘 | 调用工具 |
| Waiting | 黄，问号，闪烁 | 等你批准或回答（Cursor、Antigravity 没有） |
| Done | 白，对勾 | 回答完成，3 秒后回到 Idle |
| Error | 红，叉号 | 回合出错，比如 API 报错 |
| Sleeping | 深灰，Z | 5 分钟没动静 |

每个工具一个由 logo 拟人的小人（共 9 种造型），子代理是它头顶的小跟班。会话多了自动翻页，有会话等你批准或出错时会先翻到它。

## 已知限制

- 实物板子的串口、蓝牙与烧录链路在 Windows 和 Linux 上尚未在真机上完整验证。

## 许可证

和整个仓库一样，GPL-3.0，见仓库根目录的 `LICENSE`。
