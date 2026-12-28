# 平台内嵌 Shell / SSH 调试界面可行性评估（2026-12-28，只评估）

> 结论先行，不写实现、不部署。事实来源均为当前 SE9（10.80.40.34）与 `hf7-wt` 源码只读检查。

## 0. 结论

1. **命令控制台已经存在，够用。** 平台已有 `SshExecDialog` + 后端
   `POST /api/v1/devices/{ip}/exec`（paramiko，白名单/限流/超时/64KB 截断/
   `log/remote_exec.log` 审计），入口目前只在“老化测试”节点行。
   把入口扩到工位/设备页、补 operator 审计和粘贴兜底即可，**2–3 人日**。
2. **不建议新做完整 PTY 终端。** 已有 `SshShellDialog`（`sshpass + ssh -tt`），
   但它把 ANSI 全部剥掉、不能 vim/top 全交互，且无审计、密码在 argv。
   QTermWidget 能补全 VT100，但 **GPL-2.0+**、3–5 人日，且 PTY 加密流
   **无法做逐命令审计**，和产测安全目标冲突。
3. **libssh2 自研终端不划算**：新增依赖、无终端模拟、5–8 人日。
4. **中文输入不值得。** 显示已经支持（Noto CJK + UTF-8，零成本）；
   输入需要 Qt VirtualKeyboard（GPLv3 + ~5MB + QtQuick/LLVMpipe 上机验证）
   或 IBus（镜像更重），对“打 ASCII 命令看状态”的调试场景收益极低。
5. **复制粘贴**：系统剪贴板在 EGLFS 下不存在；应用内 `QClipboard` 实测可用
   （见 §4）。跨应用粘贴需要文件/U 盘/自建缓冲，成本 0.5–1 人日。

## 1. 渲染与输入后端（事实）

| 项 | 事实 | 依据 |
|---|---|---|
| 显示栈 | **EGLFS + eglfs_kms（DRM/KMS）**，不是 X11/Wayland | `product-test-console.service`：`QT_QPA_PLATFORM=eglfs`、`QT_QPA_EGLFS_INTEGRATION=eglfs_kms`、`QT_QPA_EGLFS_KMS_CONFIG=…/cursor.json` |
| 渲染器 | **LLVMpipe 软件光栅**（8 核，7.5GB RAM） | 启动日志 `Running on a software rasterizer (LLVMpipe)`；`MESA_LOADER_DRIVER_OVERRIDE=kms_swrast`、`LIBGL_ALWAYS_SOFTWARE=1` |
| 摄像头 | DRM overlay plane 直出（BMCV dma-buf → `drmPrimeFDToHandle`），不走 Qt 合成 | `video/drm_bmcv_presenter.h/.cpp`、`video/bmcv_video_source.cpp` |
| 显示服务 | 无 Xorg、无 weston；`DISPLAY`/`WAYLAND_DISPLAY` 均未设置 | `dpkg -l` 无 xserver-xorg；`which Xorg/weston` 为空 |
| 输入 | EGLFS 插件链接 **libinput/libudev/libevdev**，服务在 `input` 组 | `ldd libqeglfs.so`；unit `SupplementaryGroups=input` |
| 实际设备 | USB 键盘（LITEON HP 125）+ USB 鼠标 + gpio-keys，共 5 个 `/dev/input/event*`；**无触摸屏** | `/proc/bus/input/devices` |
| 剪贴板 | 无系统剪贴板；应用内可用（见 §4） | Qt EGLFS 无 QPlatformClipboard；实测 offscreen/minimal |
| 输入法 | 无 IBus 守护、无 fcitx、无 QtVirtualKeyboard 插件；`platforminputcontexts` 只有 compose/ibus 插件（无守护等于不可用） | 插件目录、`which ibus-daemon`、`dpkg -l` |
| 中文显示 | 已装 Noto Sans/Serif CJK（36 个字体），`LANG=C.UTF-8` | `fc-list :lang=zh` |

## 2. SSH 方案候选

| 方案 | 现状/体积 | 许可证 | 交互 PTY | 逐命令审计 | 结论 |
|---|---|---|---|---|---|
| **后端 paramiko（已存在）** | backend `paramiko 3.3.1`，**0 新增体积**；`engine/ssh_client.py` 已封装 | LGPL-2.1 | `invoke_shell` 支持 | **可**（命令由平台发出） | **推荐** |
| QProcess + 系统 ssh/sshpass | `/usr/bin/ssh` 785KB、`sshpass` 18KB 已装；现有 `SshShellDialog` 即此方案 | OpenSSH BSD；sshpass GPL-2.0+ | `ssh -tt` 可，但 QProcess 无本地 pty，窗口是“伪终端” | 可记会话，**不能记命令**（加密流） | 仅适合交互 shell，且需整改 |
| 静态链 libssh2 | 设备未装；jammy 有 `libssh2-1-dev 1.10`，运行库 344KB（或静态链） | BSD-3 | 需自己 `request_pty` + 写 VT100 模拟 | 可控 | **不推荐**（5–8 人日） |

补充：现有 `SshShellDialog`（`qt_console/ui/dialogs.cpp`）用
`sshpass -p linaro ssh -tt -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null`，
**密码在 argv（同机 `ps` 可见）**、**无白名单**、**无审计**、输出用正则剥 ANSI。
这是现成资产，但按产测安全口径必须整改或收敛。

## 3. 终端形态与工作量

| 形态 | 能力 | 工作量（人日） | 备注 |
|---|---|---|---|
| **扩展现有命令控制台（推荐）** | 单命令 + stdout/stderr + 退出码 + 快捷命令 + 历史输入；入口扩到工位/设备页 | **2–3** | 后端已有白名单/限流/超时/截断/审计，主要补入口、operator、粘贴、历史 |
| 完整 PTY 终端（QTermWidget 0.17） | VT100/ANSI，vim/top 可交互 | **3–5 + 法务** | apt 有 `libqtermwidget5-0 0.17.0`（Qt5），库 425KB + data 189KB + fonts-hack 2.5MB；**GPL-2.0+**；PTY 无法逐命令审计 |
| libssh2 + 自研终端 | 同上 | **5–8** | 还要终端模拟器，不建议 |
| libvterm（MIT，77KB）+ 自绘 | VT100 解析现成，但选中/滚回/resize/鼠标/CJK 宽字符全要自己做 | **11–16** | 仅当 GPL 不可接受且确需完整终端时考虑 |
| 现有“伪终端” | 基本 shell、简单交互；ANSI 被剥掉，vim 不可用，top 输出可读但会错位 | **0（已有）** | 只适合临时看状态，不适合作为正式能力 |

现有入口：仅“老化测试 → 节点 → SSH 控制台 / Shell”（`aging_page.cpp:1160/1167`）。
工位、设备页没有入口；这也是“看起来没有 shell 界面”的原因。

## 4. 复制粘贴

- **系统剪贴板**：EGLFS 没有平台剪贴板实现，**跨应用/跨进程粘贴不可用**。
- **应用内 QClipboard 实测**：在 SE9 上用 arm64 Qt 小程序实测
  `QT_QPA_PLATFORM=offscreen` 与 `minimal`：`setText("hello-中文")` 后
  `text()` 能读回，`supportsSelection=false`。说明 Qt 在没有系统剪贴板时
  仍有**进程内**存储；EGLFS 预计同样可用（需上机 10 分钟确认，见 §8）。
- 现有 `ShellTerminal` 的 `Ctrl+Shift+V` 走 `QApplication::clipboard()`：
  **只能粘贴本进程内复制过的内容**；从 Web 端/文件里复制过来不行。
- 可行兜底（0.5–1 人日）：命令框/输出框加“内部复制/粘贴缓冲”；
  增加“从文件粘贴”（读 `/data` 或 U 盘文本文件）；软键盘非必需
  （现场已有 USB 键盘鼠标）。

## 5. 中文

| 项 | 能力/成本 | 结论 |
|---|---|---|
| 显示 | UTF-8 + Noto CJK 已装，**0 成本**；终端输出中文可正常显示 | 直接用 |
| 输入（现状） | 无 IME、无 VK、无 fcitx/ibus 守护 | **不能** |
| QtVirtualKeyboard（Pinyin） | apt 有 Qt 5.15.3 包；新增 `libqt5virtualkeyboard5` 2190KB + QML 296KB + plugin 141KB + hunspell 等约 **5MB**；已装 QtQuick/QML（11MB）可复用；**GPLv3（或商业授权）**；EGLFS 下在应用内渲染可行，但 LLVMpipe 软渲染有卡顿风险 | **能，代价 2–3 人日 + 许可/维护风险** |
| IBus + libpinyin | 镜像更重、DBus/守护进程、EGLFS 下弹窗与焦点问题多 | 不建议 |

**判断：中文输入不值得。** 调试 shell 的输入 99% 是 ASCII 命令；需要中文备注时，
用“从文件粘贴/内部缓冲”即可。显示中文已经免费。

## 6. 安全

| 项 | 现状（事实） | 建议 |
|---|---|---|
| 白名单来源 | `backend/api/device.py:_exec_allowed_ips()` = 老化集群节点 **+ `station_config.load()["stations"]` + 最近扫描到的在线 IP（10 分钟缓存）** | “只连工位清单”应改成**仅 station_config 的 enabled 工位**；扫描缓存会扩大攻击面，shell 不应复用 |
| 工位清单 | `cfg/station_config.json`：工位1-SE13 `10.80.40.36`、工位2-SM13 `10.80.40.64`；`GET /production/stations` 已可读 | 后端执行前实时 `load()`，Qt 只展示，不信任前端 |
| 审计（命令控制台） | 已写 `log/remote_exec.log`：client IP、target、exit、duration、`cmd[:200]` | 增加 **operator**（工单/登录人/工位）、完整命令（注意可能含敏感串）、结果摘要；文件权限 0640 |
| 审计（交互 Shell） | **无**（`SshShellDialog` 直连，无后端记录） | 要么下线，要么改成后端 PTY 会话并记录“谁在何时连了哪台、持续多久、输入字节数”；无法记录逐命令 |
| 凭据 | 后端多处硬编码 `linaro/linaro`（`api/device.py`、`device_manager.py`、`oem_service.py` 等）；Qt 用 `sshpass -p linaro`（argv 可见） | 改用平台级 SSH key（ed25519，`/data/product_test/cfg/ssh/id_ed25519` 0600 root），首次部署时把公钥装到 DUT；或至少 `cfg/shell_secrets.json` 0600 + `sshpass -e`，不进 argv/日志/UI |
| 权限风险 | linaro 有 sudo（密码同 SSH 密码），任何 shell **等价 root** | 默认只读命令集/危险命令黑名单（rm/dd/mkfs/reboot/passwd/ssh 外联等）、按工位串行、超时/输出上限；高风险操作二次确认 |
| 接口鉴权 | 当前 SE9 未强制 `PT_API_TOKEN`（无头 curl 可读 `/firmware/state`） | shell 端点至少加 token 或仅回环/内网；不要让 8099 对不可信网段开放 |

## 7. 分档工作量汇总与推荐

| 项 | 人日 | 风险 |
|---|---|---|
| **A. 扩展现有命令控制台（推荐）**：工位/设备页入口、历史、内部粘贴、operator 审计、白名单收紧为 station_config、凭据外置 | **2–3** | 低；复用现成 API/UI |
| B. 完整 PTY 终端（QTermWidget） | 3–5 + 许可 | GPL-2.0+、无法逐命令审计、EGLFS 输入/焦点需调试 |
| C. libssh2 自研终端 | 5–8 | 高；终端模拟自研 |
| D. QtVirtualKeyboard 中文输入 | 2–3 + ~5MB | GPLv3、LLVMpipe 卡顿、QtQuick 依赖维护 |
| E. 软键盘（ASCII 自绘） | 1–2 | 低，但现场已有键盘鼠标，收益低 |
| F. 粘贴兜底（内部缓冲/文件粘贴） | 0.5–1 | 低 |

**推荐：A + F（3 人日左右）。** 交互式 shell 先保留给老化调试，但要么加后端会话审计
+ 白名单，要么明确标注“研发调试、非产测操作”；不建议再投入 PTY 终端和中文输入。

## 8. 与另一份并发评估的差异（2026-12-28 19:59）

同目录还有一份并发产出的 `docs/qt-shell-debug-feasibility-20261228.md`。结论方向一致
（v1 命令控制台、中文输入不做），差异在：

- 该文按“从零实现”估算命令控制台 **4–6 人日**；本评估发现
  `SshExecDialog` + `POST /devices/{ip}/exec` **已经存在**，因此扩展现有实现
  **2–3 人日** 即可；
- 该文补充的 **libvterm（MIT，77KB）** 已纳入上表，作为 GPL 不可接受时的完整终端备选；
- 该文强调的 **resize/SIGWINCH** 必须项成立：QTermWidget/KPty 已处理，自绘方案必须自己做；
- 两份都认可：完整 PTY 无法逐命令审计，这是 v1 选命令控制台的主要理由。

建议以本文件为口径（计入现有实现），另一份保留作细节参考。

## 9. 上机待验证（各 10 分钟，不改代码）

1. EGLFS 下应用内 `QClipboard::setText/text` 是否与 offscreen/minimal 一致（复制一段输出再粘贴回命令框）。
2. 现有“SSH 控制台”对 `10.80.40.64:22`（SM13 工位）能否连通；`10.80.40.36:22` 当前从 SE9 访问是 **closed**，需要确认 DUT 是否开 sshd。
3. 若考虑 QTermWidget/VK，先在独立 rootfs 或测试板验证包依赖与 LLVMpipe 性能，不直接装到产测机。

---

## 9. 补充（product_test，2026-12-28 20:05）：键鼠确认 + 三处设计约束

### 9.1 输入设备已确认，不构成阻塞

工位已确认有 USB 键盘 + 鼠标（`/dev/input` 实测 LITEON HP 125 Keyboard、SIGMACHIP Usb Mouse），
EGLFS 经 libinput/evdev 接收；完整终端在输入侧可行。**唯一的输入缺口是中文输入法**（见 9.3）。

### 9.2 复制粘贴快捷键（必须按此实现）

| 操作 | 键位 | 说明 |
|---|---|---|
| 中断当前命令 | **`Ctrl+C`** | 必须保持发送 `0x03`（SIGINT），**不能**被复制占用 |
| 复制 | **`Ctrl+Shift+C`** | 现有 `ShellTerminal` 未实现；且其 `ControlModifier` 分支会把 `Ctrl+Shift+C` 误发成 `0x03`，**必须修** |
| 粘贴 | **`Ctrl+Shift+V`** | 现有实现走 `QKeySequence::Paste` + `QApplication::clipboard()`，EGLFS 下仅能粘贴本进程内复制的内容 |
| 选中即复制 | 可选（默认关） | EGLFS 无 PRIMARY selection（实测 `supportsSelection=false`），需要自己把选中文本写入 `QClipboard` |
| 中键 / `Shift+Insert` 粘贴 | 建议支持 | 映射为“读应用内剪贴板 → 写入 PTY” |

EGLFS 下 **QClipboard 可用性**：无系统剪贴板；Qt 在无平台剪贴板时走**进程内回退**，
已在 offscreen/minimal 实测 `setText→text` 往返成功，`supportsSelection=false`。
结论：**应用内复制/粘贴不需要自建缓冲**；只有“从 Web/文件/别的应用复制进来”才需要
“从文件粘贴”（读 `/data` 或 U 盘文本）或内部缓冲，0.5–1 人日。

### 9.3 中文：显示做，输入不做（与本文 §5 一致）

- 显示：Noto CJK 已装、`LANG=C.UTF-8`，成本≈0。
- 输入：即使有物理键盘，EGLFS 无系统输入法框架；仍需 **QtVirtualKeyboard + pinyin**
  （EGLFS 可在应用内渲染），代价 **+5.3 MB、GPL-3+、2–3 人日**，且 LLVMpipe 软渲染下
  弹出/输入延迟、与物理键盘焦点冲突、QTermWidget preedit 未实测。
- **结论：不值得做输入，只做显示。** 命令都是 ASCII；需要中文备注时用“从文件粘贴”。

### 9.4 选中 / 滚回 / resize（必须项）

1. **鼠标选中复制**：拖选 + `Ctrl+Shift+C`；终端里 `Ctrl+C` 永远是 SIGINT。
2. **滚轮回看**：完整终端建议 scrollback **5000–10000 行**；现有 `ShellTerminal`
   是 `QPlainTextEdit` + `setMaximumBlockCount(5000)`，只能算“输出留底”，不是终端 scrollback。
3. **resize / SIGWINCH**：PTY 会话在窗口尺寸变化时必须对 pty 做 `ioctl(TIOCSWINSZ)`，
   内核才会给 `ssh` 子进程发 `SIGWINCH`；QTermWidget/KPty 已处理。
   **现有 `SshShellDialog` 没有本地 PTY、也没有 resize 传播**，`vim/top` 会按默认 80×24 错位。

### 9.5 许可证：方案 A（QTermWidget）vs B（libvterm 自绘）

| 项 | A. QTermWidget 0.17 | B. libvterm 0.1.4 + 自绘 |
|---|---|---|
| 许可 | **GPL-2+**（Debian copyright 个别文件 LGPL-2+/BSD/public-domain，但含 GPL-2+ 文件，整体按 GPL-2+ 处理） | **MIT**（已核对 Debian copyright：License: MIT） |
| 体积 | 425 KB + data 189 KB + utf8proc 363 KB ≈ **1.0 MB**（fonts-hack 是 Recommends，可省 2.5 MB） | **77 KB** + 自绘代码 |
| 交互终端 | 开箱即用（VT100/ANSI、vim/top、选中、滚回、SIGWINCH） | 解析有，**渲染/选中/滚回/resize 全自己做** |
| 工作量（估） | **3–5 人日**（含打包/快捷键/审计入口） | **6–10 人日**（约为 A 的 2 倍） |
| 对外交付 | **不可直接链接**（会把 console 整体拖成 GPL-2+；除非 GPL 发布或换商业授权） | 可用（MIT 无传染） |
| 维护 | 上游 Konsole 血统，成熟；但 Qt5 0.17 版本较老 | 自研终端模拟，长期维护成本高 |

**B 的 VT100 覆盖风险（写清楚）**：libvterm 的解析层覆盖 VT220/xterm 大部分序列，
但**宽字符/CJK 对齐、组合字符、bracketed paste、鼠标上报、alternate screen、scrollback、
选中模型、窗口 resize** 都在自绘层；这些正是“看起来能用、边界场景崩”的高发区，
回归面约为 A 的 2 倍。**只有“对外交付且不能 GPL”时才选 B。**

### 9.6 对本文 §3/§7 工作量表的修正

- §3 的 “libssh2 + 自研终端 5–8 人日” 是“传输 + 终端”合在一起的粗估；
  按终端组件拆开：**QTermWidget 3–5 人日**，**libvterm 自绘 6–10 人日**（不含 SSH 传输）。
- 现有 `SshShellDialog` 是“伪终端”（ANSI 被剥离、无 resize、密码在 argv、无白名单/审计），
  **不能算完整终端资产**；要么整改，要么只保留给研发临时用。

### 9.7 结论（不变）

- **首选**：扩展现有命令控制台（`SshExecDialog` + `/devices/{ip}/exec`）到工位/设备页，
  白名单收紧为 `station_config` 的 enabled 工位，补 operator 审计与文件粘贴兜底：**2–3 人日**。
- 完整终端：**内部工具**可选 A（QTermWidget，3–5 人日）；**对外交付**只能选 B（libvterm，6–10 人日）。
- 中文输入：**不做**。
