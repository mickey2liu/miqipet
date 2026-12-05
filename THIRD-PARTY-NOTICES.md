# 第三方组件声明

MiqiPet 自己的代码、固件和内置样式以 GPL-3.0 发布，见 [LICENSE](LICENSE)。下面列出的第三方组件不属于 MiqiPet，版权归各自的作者，各自按自己的许可证授权。组件的版本见 `uv.lock` 和 `.github/workflows/firmware.yml`。

## 1. 界面字体

设置窗口和副屏看板用的三款字体在 `web/fonts/`，按 SIL Open Font License 1.1 授权，许可全文和版权声明与字体文件放在同一目录。

| 字体 | 版权声明 | 许可全文 |
|---|---|---|
| Space Grotesk | Copyright 2020 The Space Grotesk Project Authors | [web/fonts/OFL-SpaceGrotesk.txt](web/fonts/OFL-SpaceGrotesk.txt) |
| Space Mono | Copyright 2016 The Space Mono Project Authors | [web/fonts/OFL-SpaceMono.txt](web/fonts/OFL-SpaceMono.txt) |
| Press Start 2P | Copyright 2012 The Press Start 2P Project Authors, with Reserved Font Name "Press Start 2P" | [web/fonts/OFL-PressStart2P.txt](web/fonts/OFL-PressStart2P.txt) |

## 2. 编进宠物画面和 Buddy 固件的库

宠物画面（`web/clawd.js`、`site/clawd.js`，由固件源码编成的 WebAssembly）和 Buddy 固件都包含下面这些库。

| 组件 | 版权声明 | 许可证 |
|---|---|---|
| [Adafruit GFX Library](https://github.com/adafruit/Adafruit-GFX-Library) | Copyright (c) 2012 Adafruit Industries. All rights reserved. | BSD，全文见下 |
| [U8g2_for_Adafruit_GFX](https://github.com/olikraus/U8g2_for_Adafruit_GFX) | Copyright (c) 2018, olikraus. All rights reserved. | BSD 2-Clause，全文见下 |
| 文泉驿点阵宋体（随 U8g2 提供的 `u8g2_font_wqy12_t_gb2312b`） | (C)2004-2010, WenQuanYi Project Board of Trustees and Qianqian Fang | GPL v2 (with font embedding exception) |
| [ArduinoJson](https://github.com/bblanchon/ArduinoJson) | Copyright © 2014-2026, Benoit BLANCHON | MIT，全文见下 |

只在 WebAssembly 里的（来自构建工具 Emscripten）：

| 组件 | 版权声明 | 许可证 |
|---|---|---|
| [Emscripten](https://github.com/emscripten-core/emscripten) 的运行时 | Copyright (c) 2010-2014 Emscripten authors, see AUTHORS file. | MIT 或 University of Illinois/NCSA，二选一；MIT 全文见下 |
| [musl libc](https://musl.libc.org/) | Copyright © 2005-2020 Rich Felker, et al. | MIT，全文见下 |
| LLVM 的 libc++、libc++abi、compiler-rt | Copyright (c) LLVM Project contributors | Apache-2.0 WITH LLVM-exception |

只在 Buddy 固件里的（固件镜像由 CI 编译，发布在本仓库的 Release）：

| 组件 | 版权声明 | 许可证 |
|---|---|---|
| [Adafruit ST7735 and ST7789 Library](https://github.com/adafruit/Adafruit-ST7735-Library) | Written by Limor Fried/Ladyada for Adafruit Industries. | MIT，全文见下 |
| [Adafruit BusIO](https://github.com/adafruit/Adafruit_BusIO) | Copyright (c) 2017 Adafruit Industries | MIT，全文见下 |
| [Arduino core for the ESP32](https://github.com/espressif/arduino-esp32) | Copyright (c) Espressif Systems and contributors | LGPL-2.1；其中的 ESP-IDF 和 Apache NimBLE 是 Apache-2.0，FreeRTOS 是 MIT |

## 3. 桌面 app 用到的 Python 运行时和库

安装包里带一份 Python 运行时和下面这些库（`uv.lock` 里的全部依赖；按平台只带用得到的那部分）。各库的版权声明和许可全文见各自的项目。

| 组件 | 许可证 | 用在 |
|---|---|---|
| [CPython](https://www.python.org/) | PSF-2.0 | 全部平台 |
| [PyInstaller](https://pyinstaller.org) 的启动器 | GPL-2.0-or-later，附带允许打包任意许可证程序的例外条款 | 全部平台 |
| [pywebview](https://pywebview.flowrl.com/) | BSD-3-Clause | 全部平台 |
| [bottle](http://bottlepy.org/)、[proxy-tools](http://github.com/jtushman/proxy_tools) | MIT | 全部平台 |
| [typing-extensions](https://github.com/python/typing_extensions) | PSF-2.0 | 全部平台 |
| [pyserial](https://github.com/pyserial/pyserial) | BSD-3-Clause | 全部平台 |
| [bleak](https://github.com/hbldh/bleak) | MIT | 全部平台 |
| [cryptography](https://github.com/pyca/cryptography) | Apache-2.0 或 BSD-3-Clause，二选一 | 全部平台 |
| [cffi](https://github.com/python-cffi/cffi) | MIT-0 | 全部平台 |
| [pycparser](https://github.com/eliben/pycparser) | BSD-3-Clause | 全部平台 |
| [esptool](https://github.com/espressif/esptool/) | GPL-2.0-or-later | 全部平台 |
| [esp-pylib](https://github.com/espressif/esp-pylib) | Apache-2.0 | 全部平台 |
| [click](https://github.com/pallets/click/)、[websockets](https://github.com/python-websockets/websockets) | BSD-3-Clause | 全部平台 |
| [rich](https://github.com/Textualize/rich)、[rich-click](https://github.com/ewels/rich-click)、[markdown-it-py](https://github.com/executablebooks/markdown-it-py)、[mdurl](https://github.com/executablebooks/mdurl)、[PyYAML](https://pyyaml.org/) | MIT | 全部平台 |
| [Pygments](https://pygments.org) | BSD-2-Clause | 全部平台 |
| [intelhex](https://github.com/python-intelhex/intelhex) | BSD | 全部平台 |
| [reedsolo](https://github.com/tomerfiliba/reedsolomon) | Unlicense 或 MIT-0，二选一 | 全部平台 |
| [PyObjC](https://github.com/ronaldoussoren/pyobjc)（pyobjc-core 和各 pyobjc-framework-*） | MIT | macOS |
| [pystray](https://github.com/moses-palmer/pystray) | LGPL-3.0 | Windows |
| [Pillow](https://python-pillow.org) | MIT-CMU | Windows |
| [pythonnet](https://pythonnet.github.io/)、[clr-loader](https://pythonnet.github.io/clr-loader/)、[PyWinRT](https://github.com/pywinrt/pywinrt)（winrt-*）、[six](https://github.com/benjaminp/six) | MIT | Windows |
| [colorama](https://github.com/tartley/colorama) | BSD-3-Clause | Windows |
| [PySide6 和 Shiboken6](https://pyside.org)（含 Qt 和 Qt WebEngine，后者含 Chromium） | LGPL-3.0-only、GPL-2.0-only 或 GPL-3.0-only，三选一；Chromium 等内含组件各有自己的许可证 | Linux |
| [QtPy](https://github.com/spyder-ide/qtpy)、[dbus-fast](https://github.com/bluetooth-devices/dbus-fast) | MIT | Linux |

只在打包时用、不进安装包的：PyInstaller 本体和 pyinstaller-hooks-contrib、altgraph、macholib、pefile、pywin32-ctypes、setuptools、packaging。

## 4. 第三方名称和标志

Claude、Claude Code、Codex、OpenAI、Cursor、DeepSeek、OpenCode、pi、Qoder、Antigravity、WorkBuddy、CodeBuddy 等名称和标志是各自所有者的商标。MiqiPet 里出现它们（工具图标 `web/icons/`、样式里各工具的小人、文档和图片）只是为了标明接入的是哪个工具，不表示这些公司与 MiqiPet 有关联，也不表示它们认可或赞助 MiqiPet。这些名称和标志不在 GPL-3.0 的授权范围内。

## 许可证全文

### BSD（Adafruit GFX Library）

```
Software License Agreement (BSD License)

Copyright (c) 2012 Adafruit Industries.  All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

- Redistributions of source code must retain the above copyright notice,
  this list of conditions and the following disclaimer.
- Redistributions in binary form must reproduce the above copyright notice,
  this list of conditions and the following disclaimer in the documentation
  and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
```

### BSD 2-Clause（U8g2_for_Adafruit_GFX）

```
BSD 2-Clause License

Copyright (c) 2018, olikraus
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

* Redistributions of source code must retain the above copyright notice, this
  list of conditions and the following disclaimer.

* Redistributions in binary form must reproduce the above copyright notice,
  this list of conditions and the following disclaimer in the documentation
  and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

### MIT

适用于上面标注 MIT 的组件，版权声明以各组件所列为准。

```
Permission is hereby granted, free of charge, to any person obtaining
a copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be
included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```

### 其他许可证

- SIL Open Font License 1.1：见 `web/fonts/OFL-*.txt`
- GPL v2（文泉驿点阵宋体、esptool、PyInstaller 的启动器）：https://www.gnu.org/licenses/old-licenses/gpl-2.0.html 。文泉驿字体附带字体嵌入例外：把字体嵌进文档或程序，不会让该文档或程序因此受 GPL 约束
- LGPL-2.1：https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html
- LGPL-3.0：https://www.gnu.org/licenses/lgpl-3.0.html
- Apache-2.0：https://www.apache.org/licenses/LICENSE-2.0 ，LLVM 例外条款：https://llvm.org/LICENSE.txt
- PSF-2.0：https://docs.python.org/3/license.html
