# 分支规矩（2026-12-28 定稿）

> 适用仓库：`product_test`（Qt native console 源码所在仓库）。IDH 仓库另见 poe-team。

## 1. 落点矩阵

| 改动 | 分支 | 说明 |
|---|---|---|
| Qt 控制台（`qt_console/`） | `hf7-20261228` 或新开 `feature/xxx` | **不进 `main`**；新功能从 `hf7-20261228` 切出 |
| IDH Web / 后端 | `poe-team` 的 `main` | 由 IDH 侧维护 |
| `main` | 只做发布合流 | 不承接日常开发提交 |

已验证：`git log refs/heads/main -- qt_console` 为空（main 上没有任何 Qt console 提交）；
B1/B2/B3/dc4213c 全在 `hf7-20261228`。

## 2. main 与 hf7 的分叉（合流时必须注意）

截至 2026-12-28：

- `refs/heads/main` = `d19c6a1`；`refs/remotes/origin/main` = `b9ab003`（本地 main 落后远端）。
- `main` 上有 **6 个 hf7 没有的提交**：
  - `d19c6a1` fix(cam): cam_screen 转码加 RTSP 超时
  - `0e316ea` chore(sn): 去掉大板/小板档位与旧服务名
  - `23b0667` chore(sn): 清理相机流旧路径默认值
  - `a7128d5` fix(sn): 前后相机改用 Vatilon 路径
  - `28e7727` fix(sn): 预览服务单元启用现场相机 IP
  - `c1eeb2c` feat(sn): 二维码优先识别、OCR 兜底

**规矩：将来合回 main 必须 rebase/挑单，不能快进（ff-only），也不能顺手 `git merge main`。**
合并单独开一次窗口：先 `git fetch origin`，以 `origin/main` 为基线核对差异，再决定 rebase 顺序；
合并前跑构建与 Qt 测试，确认 `qt_console` 历史不被覆盖。

## 3. shell 调试终端（QTermWidget）

- 分支：`feature/shell-terminal`，**从 `hf7-20261228` 切出**；
- 不直接改 `hf7-20261228`；
- 当前已建分支指针（未切换 HEAD，避免影响同仓库的其他执行方）；
  开始写实现前再 `git switch feature/shell-terminal` 或使用独立 worktree。

## 4. 常用检查

```bash
git log --oneline refs/heads/main -- qt_console        # 应为空
git log --oneline refs/heads/main ^hf7-20261228        # main 独有提交
git log --oneline hf7-20261228 ^refs/heads/main        # hf7 独有提交
git rev-parse --short refs/heads/main refs/remotes/origin/main hf7-20261228
```

## 5. 提交噪音（2026-12-28 复盘）

本分支有两次“加了又撤”的历史：

- `d2a9e4a`（pool `line_default`）→ `a921651` revert；
- `ee7dfc9` / `a978759`（Qt 默认刷机提示）→ `55f8fbe` / `ffd4107` revert。

历史保留，不回写。今后同类反复（方案被否/口径改动）**先在一个提交里做完**，
或在本地 squash 后再推送；已经推出去的用 revert 留痕，不 force、不改写历史。

## 6. shell 调试终端：文档与代码的落点

- 9 个 shell 评估/补充文档已随 `hf7-20261228` 推送（`docs/shell-debug-feasibility-20261228.md`、
  `docs/full-pty-terminal-assessment-20261228.md`、`docs/branch-rules-20261228.md` 等）；
- **代码**仍按第 1 节：新开 `feature/shell-terminal`，从 `hf7-20261228` 切出，
  不直接改 `hf7-20261228`。
