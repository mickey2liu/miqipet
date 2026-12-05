# 设置窗口用的字体

和官网一样的三款，都是 SIL OFL 1.1 授权，从 Google Fonts 下载的 latin 子集（woff2），中文回落到系统字体：

| 文件 | 字体 | 用途 |
|---|---|---|
| `space-grotesk.woff2` | Space Grotesk（可变字重 300–700） | 标题、正文里的英文和数字 |
| `space-mono-400.woff2`、`space-mono-700.woff2` | Space Mono | 机台标签、编号、路径、验证码 |
| `press-start-2p-400.woff2` | Press Start 2P | 极少数像素字点睛（INSERT COIN、[ 0 % ]） |

## 授权

三款字体不属于本仓库的 GPL-3.0 范围，各自按 SIL Open Font License 1.1 授权，许可全文和版权声明在同目录，随字体文件一起分发（打包时整个 `web/` 都进 app）：

| 字体 | 版权声明 | 许可全文 |
|---|---|---|
| Space Grotesk | Copyright 2020 The Space Grotesk Project Authors | `OFL-SpaceGrotesk.txt` |
| Space Mono | Copyright 2016 The Space Mono Project Authors | `OFL-SpaceMono.txt` |
| Press Start 2P | Copyright 2012 The Press Start 2P Project Authors，保留字体名 "Press Start 2P" | `OFL-PressStart2P.txt` |

字体文件是 Google Fonts 提供的子集，没有改过字形。以后要自己改字形，改过的 Press Start 2P 不能再用这个名字。

## 接入

`settings.css` 里 `@font-face` 引用它们。webserve.py 的本机文件服务只放行 `CONTENT_TYPES` 里有的后缀（`.woff2` 和标志的 `.svg` 已加进去），换别的格式要在那里加一行。
