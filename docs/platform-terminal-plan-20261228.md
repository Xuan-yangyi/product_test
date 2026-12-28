# 平台终端（SE9 本机 Shell）· 功能开发计划

- 日期：2026-12-28
- 状态：**待开发**（方案已定，等开工）
- 基线：`hotfix/hf8-usb-select` @ `8ffd3df`（= `release/hf8-20261228` 的 `ec94e20` + U 盘勾选热修）
- 分支：`feature/platform-terminal`

> 为什么基线是 hotfix 而不是 release：U 盘勾选热修已经上线，新功能必须建立在**线上实际跑的代码**上。若基于 `release/hf8-20261228` 开发，部署时会把这行修复覆盖回去——同类事故当天已发生过一次。

---

## 1. 范围

| 做 | 不做 |
|---|---|
| 在 native console 内打开**平台本机** bash（初始目录 `/data/product_test`） | 不做 SSH 连 DUT（B1 已有，本次不部署） |
| 完整 PTY：`vim`/`top`/颜色/`Ctrl+C` | 不做中文输入（仅保留中文显示） |
| 复制粘贴（`Ctrl+Shift+C/V`）、窗口 resize | 不做 SFTP / 文件传输 |
| 命令审计 + 红色警示横幅 | 不做命令拦截 / 命令白名单 |
| 可选「以 root 打开」（默认关闭） | 不做 Web 端入口 |

**明确不在本次范围**：`feature/shell-terminal` 里已完成的 SSH-to-DUT 终端（B1，`db1db70`）。保留代码，不部署，不与本功能合并入口。

---

## 2. 技术方案

```
菜单「工具 → 平台终端」
  → PlatformShellDialog
  → QProcess 启动 /bin/bash -i（forkpty 取真 PTY）
       env: TERM=xterm-256color
       cwd: /data/product_test
  → 输出接 QTermWidget（scrollback 5000，深色主题）
  → 键盘输入回写 PTY；resize → SIGWINCH
  → 输入逐行追加 /data/product_test/log/shell/<YYYYMMDD>.log
```

复用 B1 已实现的终端层（QTermWidget 初始化、快捷键、resize、字符集），仅将"ssh 传输"替换为"本地 bash"。

### 关键行为

- `Ctrl+C` **始终是 SIGINT**，复制用 `Ctrl+Shift+C` / 选中即复制，粘贴用 `Ctrl+Shift+V` / `Shift+Insert`；
- 多行粘贴（≥3 行）先确认："将粘贴 N 行命令，可能立即执行，继续？"；
- 关闭窗口时若 shell 仍在运行，二次确认；
- 审计写入失败**不得阻断**终端（降级为仅平台日志）。

---

## 3. 任务拆解

| # | 任务 | 主要文件 | 估时 |
|---|---|---|---|
| T1 | 对话框：QProcess + bash + PTY、QTermWidget、深色主题、滚动缓冲 | `qt_console/ui/platform_shell_dialog.h/.cpp`（新） | 4h |
| T2 | 入口：菜单「工具 → 平台终端」，标题显示 IP/用户 | `qt_console/main_window.cpp` | 1h |
| T3 | 红色警示横幅 + 状态栏（已连接 / 退出码） | T1 内 | 1h |
| T4 | 审计：输入逐行落盘（时间/操作员/命令），敏感关键字打码 | `qt_console/ui/shell_audit.h/.cpp`（新） | 2h |
| T5 | 快捷键与粘贴保护 | T1 内 | 1h |
| T6 | 「以 root 打开」：弹密码 → `sudo -i`，默认不勾 | T1 内 | 1h |
| T7 | CMake 链接 `qtermwidget5`；x86 构建 + 单测 | `qt_console/CMakeLists.txt`、`qt_console/tests/` | 2h |
| T8 | arm64 构建 + 依赖前置 | 构建机 / builder 镜像 | 1h |

合计约 **1.5 人日**。

---

## 4. 部署

- 方式：Qt-only 窗口，只替换 `/data/product_test/qt_console/build/product-test-console`，**不动 backend**；
- **前置（硬门）**：`.34` 需存在 `libqtermwidget5-0`、`qtermwidget5-data`、`libutf8proc2`；`ldd` 无 `not found` 才允许替换 binary；apt 不可用则从构建机拷 `.deb` 安装，不得跳步；
- 备份：`.bak-<ts>` + sha256 记录；
- 回滚：还原备份 + 只重启 `product-test-console`，秒级。

---

## 5. 验收标准

1. 菜单点开 → 3 秒内出 shell，`pwd` = `/data/product_test`；
2. `systemctl status product-test`、`journalctl -u product-test -n 20` 正常显示、可翻页；
3. `vim` 打开不花屏；拖动窗口后 `stty size` 数值变化；
4. `Ctrl+C` 中断、`Ctrl+Shift+V` 粘贴、≥3 行粘贴有确认；
5. 退出后审计文件含对应记录（时间/操作员/命令）；
6. 红色横幅可见；关闭窗口有二次确认；
7. 未勾选 root 时，`sudo` 需输入密码。

---

## 6. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 误删平台数据（如 `rm -rf /data/product_test/data`） | 默认非 root + 横幅 + 全量审计；**残余风险明确接受**（要调试就得给权限） |
| QTermWidget 为 GPL-2.0+ | 仅内部工具；对外交付/售卖前必须重评（换 libvterm 或按 GPL 发布），届时为阻塞项 |
| 审计记录含敏感信息 | 写入前对 `password/token/secret` 关键字打码 |
| 被当作日常操作入口 | 文案标注"调试/售后专用"，仅在 native 端提供 |

---

## 7. 排期

| 时间 | 内容 |
|---|---|
| D1 上午 | T1–T3（对话框、入口、横幅） |
| D1 下午 | T4–T6（审计、快捷键、root 开关）+ x86 构建 |
| D2 上午 | T7–T8（单测、arm64）+ 评审 |
| D2 下午 | Qt-only 部署窗口 + 现场验收 |

---

## 8. 待确认（默认值）

| 项 | 默认 |
|---|---|
| 入口位置 | 菜单「工具 → 平台终端」（不放页面按钮，避免误点） |
| 「以 root 打开」 | 保留，默认关闭 |
