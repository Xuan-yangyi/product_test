# 完整 PTY 终端：可行性评估（2026-12-28，只评估；范围变更版）

> 范围：**完整交互终端**（ANSI/VT100、vim/top、窗口缩放），不是单命令控制台。
> 事实来源：SE9（10.80.40.34）现场 + `hf7-wt` 源码只读。不写实现、不部署。

## 0. 两个前置（先答）

### 0.1 许可证结论（★）

| 事实 | 值 |
|---|---|
| 仓库 LICENSE | **无 `LICENSE` / `COPYING`**（实测）→ 默认“保留所有权利”，即闭源 |
| QTermWidget | **GPL-2.0+**（`libqtermwidget5-0`；个别文件另有许可，但含 GPL-2+，整体按 GPL-2+ 处理） |
| libvterm | **MIT**（`libvterm0 0.1.4`，77KB） |
| 其他依赖 | Qt 5.15（LGPLv3/商业）、paramiko（LGPL-2.1）、libssh2（BSD-3）、OpenSSH（BSD）、sshpass（GPL-2+，独立进程） |

**判定（按交付形态）**：

1. **内部自用**（console 只装在自己产线，不把二进制交给客户/外部）：
   QTermWidget **可接受**——GPL 义务触发于“分发”，内部使用不构成分发。
   但需法务书面确认；一旦对外交付就回到第 2 条。
2. **对外交付**（客户现场装机、随设备发运、给合作方）：
   **不可接受**。把 GPL-2+ 库链进 console 会把整个 console 拖成 GPL-2+，
   除非 console 也按 GPL-2+ 开源或取得商业授权（QTermWidget 没有商业授权）。
3. **交付形态未定**：默认按第 2 条处理，选 **B（libvterm, MIT）** 规避传染。
4. 折中 **方案 C**：QTermWidget 放进独立的 GPL 辅助进程，console 通过 IPC 通信；
   法务风险降低但不是零，且 +2–3 人日，需法务签字。

> **已确认（用户 2026-12-28 19:56 / VO_product2 口径）：当前平台是内部工具，不分发。**
> → **方案 A（QTermWidget, GPL-2+）可用**。硬条件：一旦 console 以二进制交付给客户/外部，
> 必须转方案 B（libvterm）或按 GPL-2+ 发布/取得法务书面意见；这条写进发布检查单。

### 0.2 输入设备结论（★）

现场事实（SE9 console 主机，`/proc/bus/input/devices`）：

- **有物理键盘**：LITEON Technology HP 125 Wired Keyboard（event2，含 Consumer/System Control）；
- **有鼠标**：SIGMACHIP Usb Mouse（event1）；另有 gpio-keys（event0）；
- EGLFS 通过 **libinput/libudev/libevdev** 接收（`libqeglfs.so` 链接、服务在 `input` 组）；
- **无触摸屏**；无 X11/Wayland；键盘走内核 keymap（X11 layout=us，ASCII 正常）。

**结论：完整终端“能用”。** 物理键盘满足 Ctrl+C、Esc、vim 组合键、top 交互；
鼠标满足选中复制/滚动。若某个工位只有触摸屏，则“屏上键盘 + 完整终端”为 **勉强/不可用**
（缺 Ctrl/Alt 组合、vim 不可用），不建议在该形态上做完整终端。

### 0.3 两个前置的实测结论（product_test，2026-12-28 20:0x）

**① QTermWidget 在 Qt 5.15 + aarch64 构建环境里：现成，不需要交叉编译。**

```text
# 在现有 arm64 构建镜像 pt-qtbuilder:arm64（Ubuntu 22.04, Qt 5.15.3）内：
$ apt-get install -y libqtermwidget5-0-dev
libqtermwidget5-0:arm64 0.17.0-0ubuntu1
libqtermwidget5-0-dev:arm64 0.17.0-0ubuntu1
$ g++ main.cpp -o qtermtest $(pkg-config --cflags --libs Qt5Widgets) \
      -I/usr/include/qtermwidget5 -lqtermwidget5      # 编译、链接通过
$ QT_QPA_PLATFORM=offscreen ./qtermtest
qterm cols 124 rows 35                                # KPty/PTY 已起来，resize 生效
```

- 包：`libqtermwidget5-0 0.17.0`（universe/jammy arm64），运行库 425KB + data 189KB +
  `libutf8proc2` 363KB ≈ 1.0MB；`fonts-hack` 只是 Recommends，可不装。
- 头文件提供 `setHistorySize`、`startShellProgram`、`screenColumnsCount/LinesCount`、
  `copyClipboard`、`search` —— MVP 需要的 API 都在。
- SE9 现场可直连 ports.ubuntu.com（实测 `apt-get download` 成功），装包不需要离线打包；
  但生产建议固定版本并本地留 `.deb` 备份。
- 结论：**“现成”**；构建侧只需在 builder 镜像加一条 `apt-get install`，**0 人日打包**。

**② EGLFS 下 QClipboard：应用内可用，系统剪贴板不可用（Qt 源码 + 实测）。**

- Qt 5.15 `qeglfsintegration.cpp` **没有重写 `clipboard()`**；基类
  `QPlatformIntegration::clipboard()` 默认返回一个**进程内**的 `QPlatformClipboard`，
  其 `setMimeData/mimeData` 用 `Q_GLOBAL_STATIC(QClipboardData)` 存数据；
  `supportsMode()` 只支持 `QClipboard::Clipboard`（selection 为 false）。
- 现场实测（SE9，arm64）：`QT_QPA_PLATFORM=offscreen` 与 `minimal` 下
  `setText("hello-中文")` → `text()` 往返成功，`supportsSelection=false`。
- 结论：**应用内复制/粘贴可用**（`Ctrl+Shift+C/V` 直接基于 QClipboard 即可）；
  **跨进程/跨应用不可用**，需要时用“从文件粘贴”兜底（0.5–1 人日）。
  不需要在 EGLFS 上再冒停 console 的风险做专门验证。



| 能力 | 级别 | 说明 |
|---|---|---|
| 本地 PTY + 远端 PTY（`ssh -tt` 或 libssh2 `request_pty`） | **必须** | 没有本地 PTY 就无法 resize，vim/top 会按 80×24 错位 |
| 窗口缩放 `ioctl(TIOCSWINSZ)` → SIGWINCH | **必须** | QTermWidget/KPty 自带；自绘方案要自己做 |
| ANSI/VT100：光标定位、SGR 颜色、清屏/擦除、插入/删除行、滚动区、alternate screen | **必须** | vim/top 的基本盘 |
| UTF-8 + CJK 宽字符对齐 | **必须** | 终端输出含中文路径/日志 |
| 滚动缓冲 5000–10000 行 | **必须** | `dmesg`/编译输出 |
| 鼠标选中 + `Ctrl+Shift+C` 复制、`Ctrl+Shift+V` 粘贴 | **必须** | `Ctrl+C` 永远是 SIGINT，不能占用 |
| 搜索（Ctrl+Shift+F） | 可选 | 调试长日志有用 |
| 鼠标上报（vim/top 鼠标）、bracketed paste | 可选 | 提升体验，非阻塞 |
| 256 色 / truecolor、超链接、视觉响铃 | 可选 | 按需 |
| 会话录制/回放 | 可选 | 安全审计可另做元数据，不必录屏 |

## 2. 方案 A（QTermWidget）vs B（libvterm 自绘）

| 项 | A. QTermWidget 0.17 | B. libvterm 0.1.4 + 自绘 QWidget |
|---|---|---|
| 许可 | **GPL-2.0+**（仅内部自用可接受） | **MIT**（可对外交付） |
| 体积 | 425KB + data 189KB + utf8proc 363KB ≈ **1.0MB**（fonts-hack 2.5MB 只是 Recommends，可省） | 77KB + 自绘代码 |
| PTY/缩放 | KPty 现成，把 `ssh` 作为 shell 程序启动即可；resize/SIGWINCH 自动 | 自己 `openpty+fork/exec ssh` 或 libssh2 `request_pty` + `window-change` |
| VT 覆盖 | Konsole 血统，vim/top 开箱可用 | 解析层够，但渲染/选中/滚回/搜索/宽字符/鼠标全自己做 |
| 工作量 | **5–7 人日**（依赖打包 **0**：apt 包现成，见 §0.3；PTY/ssh/凭据 1.5；resize/滚回/搜索/复制 1；工位入口/白名单/会话审计 1.5；EGLFS 上机与回归 1.5） | **12–18 人日**（解析+网格渲染 4–5；选中/复制/搜索/滚回 2–3；PTY/resize 2–3；CJK/alternate screen/bracketed paste 边界 3–4；入口/审计/测试 2–3） |
| 风险 | GPL 传染；Qt5 0.17 较老但稳定 | 高：边界场景多，长期维护成本高 |

**现有资产不能直接算数**：`SshShellDialog` 是 `QProcess` 管道 + `ssh -tt`，没有本地 PTY，
输出用正则剥 ANSI、无 resize、无审计、密码在 argv；只能提供 UI 骨架（约省 1 人日），
**必须替换传输/终端层**。

## 3. 复制粘贴

- EGLFS 无系统剪贴板、无 PRIMARY selection；**应用内 `QClipboard` 可用（已从 Qt 源码确认，见 §0.3）**
  （SE9 上 offscreen/minimal：`setText→text` 往返成功，`supportsSelection=false`；
  EGLFS 预计相同，建议上机 10 分钟复核）。
- 完整终端**不需要跨应用剪贴板**；`Ctrl+Shift+C/V` + 鼠标选中即可。
  若要从 Web/文件粘贴命令，增加“从文件粘贴”或内部缓冲面板：**0.5–1 人日**。
- 必须修现有 `ShellTerminal` 的 `Ctrl+Shift+C` 被误发成 `0x03` 的问题（若复用其按键处理）。

## 4. 中文

| 项 | 结论 | 成本/风险 |
|---|---|---|
| 显示 | **能，成本≈0** | Noto CJK + Noto Sans Mono CJK 已装、`LANG=C.UTF-8`；终端用等宽字体 |
| 输入 | **不值得** | QtVirtualKeyboard + pinyin：+5.3MB、**GPL-3+**、2–3 人日；LLVMpipe 下弹出/输入延迟、与物理键盘焦点冲突、QTermWidget preedit 未实测。终端命令几乎全是 ASCII |

## 5. 安全

| 项 | 要求 |
|---|---|
| 白名单 | 只允许 `cfg/station_config.json` 中 `enabled=true` 的工位；后端执行前实时 `station_config.load()`，**不信任前端传 IP**。现有 `_exec_allowed_ips()` 还并入“最近扫描在线 IP”10 分钟缓存，**完整终端必须去掉这一路** |
| 审计 | PTY 是加密字节流，**无法可靠逐命令审计**；只能记会话元数据：`operator / station_no / ip / user / start / end / duration / bytes / resize / exit`，写入 `results.db` 的 `shell_session` 表 + JSONL 镜像（0640）。若需要逐命令审计，只能用命令控制台；不建议记录键盘输入（隐私/凭据泄露） |
| 凭据 | 首选每设备 ed25519：私钥 `/data/product_test/cfg/ssh/id_ed25519`（0600 root），公钥首次用现有密码引导安装；host key 用 known_hosts 校验，**禁止** `StrictHostKeyChecking=no`；禁用 `sshpass -p`（argv 可见），必要时 `sshpass -f <0600 file>`；密码/密钥不得进日志/UI/审计 |
| 权限 | linaro 有 sudo（密码同 SSH 密码），完整终端 = **root 等价**；只给可信人员，页面明确风险，建议默认只读提示 + 危险命令确认 |
| 接口 | 当前 SE9 未强制 `PT_API_TOKEN`；终端入口至少加 token 或限制内网/回环 |

## 6. 推荐

1. **交付形态已确认：内部工具 → 选方案 A（QTermWidget），5–7 人日**；
   留硬条件：对外交付前必须转 B（libvterm，12–18 人日）或按 GPL-2+ 发布。
2. **输入设备**：物理键盘已确认，完整终端“能用”；只有触摸屏的工位不推荐做完整终端。
3. **功能取舍**：v1 不做中文输入；复制粘贴只用应用内 QClipboard；搜索/鼠标上报列为可选；
   滚动缓冲 5000–10000 行；必须实现 resize/SIGWINCH。
4. **安全前置**：白名单收紧为 station_config、会话审计表、密钥/0600 凭据、host key 校验，
   与终端同批上线；否则等于把 root shell 开到局域网。

## 7. 主要风险

1. GPL-2+ 传染（A）——对外交付前必须定口径；B 可规避但工作量约翻倍。
2. LLVMpipe 软渲染：1080p 全屏终端长输出（dmesg/编译日志）会明显卡顿；需限帧/限制回滚。
3. PTY 审计缺口：完整终端无法逐命令审计，只能记会话；与产测合规目标可能冲突。
4. 凭据现状：`linaro/linaro` 多处硬编码，先外置再上终端。
5. 工位可达性：`.64:22` 可达，`.36:22` 当前不通；UI 必须 3–5s 超时并明确报错。
6. 中文输入链路未验证（若未来要做，需先验证 QTermWidget preedit）。

## 8. 上机待验证（各 10 分钟）

1. ~~EGLFS 下应用内 `QClipboard` 是否可用~~ —— 已由 Qt 源码 + offscreen/minimal 实测确认（§0.3），无需再验。
2. QTermWidget + ssh 在 LLVMpipe/EGLFS 下跑 `vim`、`top`、窗口缩放是否可用。
3. CJK 宽字符在终端网格中的对齐（Noto Sans Mono CJK）。
4. 工位 sshd：`.64:22` 当前可达、`.36:22` 不可达，需确认现场是否应开启。

## 9. 第 0 步验证结果（product_test，2026-12-28 20:1x，只读/一次性容器）

### 9.1 QTermWidget 在 Qt5.15 aarch64 构建环境：**现成（apt 包）**

| 检查 | 结果 |
|---|---|
| jammy arm64 包 | `libqtermwidget5-0` / `libqtermwidget5-0-dev` **0.17.0-0ubuntu1**（universe） |
| 构建镜像 `pt-qtbuilder:arm64` 初始状态 | 未安装（`dpkg -l`/`pkg-config` 均无） |
| 镜像内安装 | `apt-get install libqtermwidget5-0-dev libutf8proc-dev` **成功**（需加 `libutf8proc-dev`，pkg-config 依赖） |
| 版本匹配 | `pkg-config --modversion qtermwidget5` = **0.17.0**；`Qt5Widgets` = **5.15.3** |
| 编译/链接/运行 | 一次性容器内用 `g++ $(pkg-config --cflags --libs qtermwidget5 Qt5Widgets)` 编译最小程序，offscreen 启动成功；`ldd` 显示 `libqtermwidget5.so.0` |
| 关键 API | `setHistorySize(5000)`、`setShellProgram("/usr/bin/ssh")`、`setArgs({"-tt","linaro@IP"})` 均可用（ssh 作为 KPty 子进程） |
| 设备运行库 | SE9 **未安装**；需补 `libqtermwidget5-0` + `qtermwidget5-data` + `libutf8proc2`（约 **1.0 MB**）；`fonts-hack` 是 Recommends，可不装（已有 DejaVu Sans Mono / Noto Sans Mono CJK） |

**判定：现成，不需要交叉编译 QTermWidget。** 只需：
1) 在 `pt-qtbuilder:arm64` 镜像/Dockerfile 增加 `libqtermwidget5-0-dev libutf8proc-dev`；
2) 在 SE9 增加运行库三个包（apt 或离线 `.deb`）；
3) CMake 里 `pkg_check_modules(QTERMWIDGET5 qtermwidget5)` 并链接。

风险：包绑定 Ubuntu 22.04/jammy（0.17 是 Qt5 老版本），后续换基座需重新验证；GPL 条款不变。

### 9.2 EGLFS 下 QClipboard：**应用内可用，跨应用不可用**

结论有两条独立证据：

1. **Qt 5.15 源码**：`qeglfsintegration.cpp` **没有**覆盖 `QPlatformIntegration::clipboard()`；
   基类默认返回进程内的 `QPlatformClipboard`（`qplatformclipboard.cpp`：`setMimeData`
   写入全局 `q_clipboardData`，`mimeData` 读回；`supportsMode` 只支持 `Clipboard`）。
   因此 EGLFS 与 offscreen/minimal 一样，**同一进程内 setText→text 有效**，没有系统级 owner。
2. **SE9 上 arm64 实测**：小程序 `QT_QPA_PLATFORM=offscreen` / `minimal` 下
   `setText("hello-中文")` 后 `text()` 读回成功，`supportsSelection=false`。

**判定**：
- 应用内复制/粘贴（选中文本 → `Ctrl+Shift+C` → `Ctrl+Shift+V`）**可用，不需要自建缓冲**；
- 跨应用/系统剪贴板、PRIMARY selection、中键粘贴**不可用**；
- 从 Web/文件粘贴命令需要“从文件粘贴”或内部缓冲（0.5–1 人日，可选）；
- 直接 EGLFS 实例测试需要独占 DRM（console 正在占用），未在不停机的情况下强测；
  实现后上机 5 分钟复核即可（源码结论已足够支撑设计）。

### 9.3 实施计划（MVP，待放行；不写实现）

| 阶段 | 内容 | 估时 |
|---|---|---|
| P0 构建/终端内核 | builder 镜像加 apt 依赖；CMake 链接 qtermwidget5；新 `SshTerminalDialog`（QTermWidget + `ssh -tt` + 密钥 + known_hosts）；PTY/resize/SIGWINCH；字体；`Ctrl+Shift+C/V`、`Shift+Insert`；`Ctrl+C` 保持 0x03 | 1.5 pd |
| P1 入口/白名单/凭据 | 工位入口（Device/Production 工位行）；后端 `GET /shell/stations`（仅 `station_config` enabled + 管理员临时白名单，带过期）；ed25519 密钥生成/首装 runbook；不可达 3–5s 报错、重连 | 1.5 pd |
| P2 审计 | 会话元数据（operator/工位/IP/user/start/end/duration/bytes/exit）写本地 JSONL + 后端 `POST /shell/audit`（平台日志 0640）；不记录键盘输入（见风险 2） | 1 pd |
| P3 验收/文档 | SE9 EGLFS 上机（vim/top/resize/复制粘贴/中文显示/滚回 5000）；验收清单、部署与回滚 runbook、包安装说明 | 1 pd |
| 合计 | | **5 pd**（含 0.5–1 pd 缓冲 → 5–6 pd） |

改动文件（计划，不含实现）：
- `qt_console/CMakeLists.txt`（qtermwidget5 链接）
- `qt_console/ui/shell_terminal_dialog.h/.cpp`（新增，QTermWidget 终端）
- `qt_console/pages/device_page.cpp` / `production_page.cpp`（工位行入口，复用 `GET /production/stations`）
- `qt_console/ui/dialogs.cpp`（现有 `SshShellDialog` 保留给研发临时用或后续下线）
- `backend/api/shell_api.py`（新增：`GET /shell/stations`、`POST /shell/audit`）
- `backend/services/shell_allowlist.py` + `cfg/shell_allowlist.json`（临时白名单，expires_at）
- `Dockerfile`（arm64 builder 镜像加依赖）；部署 runbook（SE9 三个运行库包）
- 不改 `cfg/station_config.json` 结构；不动现有 command console 接口

验收标准（硬）：
1. 仅 station_config enabled 工位可连；非白名单 IP 前端不可选、后端审计拒绝；
2. 密钥登录，`ps`/日志/审计无明文密码；host key 走 known_hosts，禁止 `StrictHostKeyChecking=no`；
3. EGLFS 下 vim/top 可用，窗口缩放后 `vim` 布局正确（SIGWINCH）；
4. `Ctrl+C` 中断、`Ctrl+Shift+C/V` 复制粘贴、滚回 ≥5000 行；
5. 中文文件名/日志正常显示，无方块；无中文输入；
6. 连接/断开/时长/流量写入本地 JSONL + 平台日志；审计 0640；
7. `.36` 不可达时 5s 内明确报错，不卡 UI；console `NRestarts=0`。

风险/待决策：
1. **GPL 硬条件**：内部工具可用；一旦对外交付/售卖，必须换 libvterm 或取得商业授权（QTermWidget 无商业授权）——写进文档与发布检查单。
2. **逐命令审计不可行**：PTY 是加密流；MVP 写的“命令”只能落 **会话元数据**，或额外录原始输入（含密码风险，不建议）。若必须逐命令，应回到命令控制台。请群主确认按“会话级审计”验收。
3. **sudo**：密钥只解决 SSH 登录；linaro 的 sudo 仍需密码。若在终端里输入 sudo 密码，任何输入录制都会泄露；建议默认非 root，sudo 密码由人手动输入且不做输入录制，或对只读命令配 NOPASSWD（需设备侧改动）。
4. **密钥首装**：每台工位需一次性把公钥装到 `~linaro/.ssh/authorized_keys`（用现有密码引导）；`.36:22` 当前不可达，需现场确认 sshd。
5. **性能**：LLVMpipe 全屏终端长输出会卡顿；滚动/重绘需限帧，回滚上限 5000。
