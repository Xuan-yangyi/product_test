# I-05 同工位并发 409 隔离实例取证（2026-12-27 23:10–23:12 +0800）

- 目标：验证 `POST /api/v1/interface/loop/tasks/batch` 在同一 `station_ip` 已有
  `running`/`pausing`/`paused` 任务时再次创建返工任务返回 HTTP 409，detail 含占用
  任务 id 与状态，且不替换在跑任务。
- 环境：隔离实例（`/tmp/i05_platform/src`，`git archive HEAD` 干净副本，HEAD
  `e6021d9dfda59f81c5dd9631d10b8ffaeb407a0c`）+ uvicorn `127.0.0.1:8096`
  + 本地 mock IDH `127.0.0.1:18096`（`23_mock_idh.py`）。
- 约束：未打 8099 生产（`/proc/1936691` 仅作只读记录，`22_process_env.txt`），
  未连真 IDH，未碰 SE9/SE13/SM13 真板，未改仓库 config/数据。
- 隔离实例配置（仅位于 `/tmp/i05_platform/src/cfg`）：
  - `station_config.json`：工位 1 `ip=192.0.2.123`（TEST-NET-1 不可达地址，
    SSH 探测超时 → 任务确定性进入 `paused`）；
  - `rework_config.json`：`{"enabled": true}`；
  - `idh_config.json`：`base_url=http://127.0.0.1:18096/api`，`auto_fill=false`；
  - `production_config.json`：`tftp.root=/tmp/i05_platform/tftp_root`，
    `audio.enabled=false`。
- 启动命令（工作目录 `/tmp/i05_platform/src`）：
  ```bash
  ATHENA2_ROOT=/tmp/i05_platform/src \
  PT_API_BASE=http://127.0.0.1:8096/api/v1 \
  PT_OEM_TFTP_DIR=/tmp/i05_platform/oem_tftp \
  python3 -m uvicorn backend.main:app --host 127.0.0.1 --port 8096
  ```
  端口记录：`01_ports_before.txt`（8096/18096 空闲，仅 8099 生产监听）；
  进程环境：`22_process_env.txt`。
- 创建请求体：`req_create.json`（`station_nos=[1]`、`test_code=AATEKHP8RW1`、
  `wo_no=WO-20261227-I05`、`identity_policy=keep`、`flash_policy=no_flash`、
  `max_cycles=1`）；`req_create_running.json` 仅把 `max_cycles` 改为 0。

## 场景与结果

| 步骤 | 操作 | 结果 | 证据 |
|---|---|---|---|
| 1 | 首次 POST 建任务（工位 1） | **200**，任务 `928b43034801`，`status=running`；worker SSH 探测 `192.0.2.123` 超时后 `paused/waiting_sn`（23:11:03） | `02_create1_resp.json`、`03_task1_state_after1s.json`、`04_task1_state_poll.json` |
| 2 | 任务 1 `paused` 时再次 POST 同工位 | **409** `{"detail":"工位 1 已被任务 928b43034801 占用（paused），请先停止或等待"}` | `05_second_post_paused_status.txt`、`05_second_post_paused_resp.json` |
| 3 | 409 后核对任务列表/任务 1 | 列表仅 1 条 `928b43034801 paused hidden=0 updated_at=23:11:03`（未替换、未改状态） | `06_tasks_list_after_409_paused.json`、`07_task1_after_409_paused.json` |
| 4 | 停止任务 1 后新建（`max_cycles=0`） | **200**，任务 2 `ef353a483f10`，`status=running` | `11_stop_task1_resp.json`、`13_create_running_resp.json` |
| 5 | 任务 2 `running` 时立即再次 POST | **409** `{"detail":"工位 1 已被任务 ef353a483f10 占用（running），请先停止或等待"}` | `14_second_post_running_status.txt`、`14_second_post_running_resp.json` |
| 6 | 调 pause 使任务 2 进入 `pausing` 后再次 POST | **409** `{"detail":"工位 1 已被任务 ef353a483f10 占用（pausing），请先停止或等待"}` | `15_pause_task2_resp.json`、`16_second_post_pausing_status.txt`、`16_second_post_pausing_resp.json`、`17_tasks_list_after_409_pausing.json` |
| 7 | 等任务 2 `paused` 后停止；再次 POST（对照） | **200**，任务 3 `7df7fc4574a0`（停止后不永久锁死），随后 stop | `18_task2_state_poll.json`、`19_stop_task2_resp.json`、`27_create_after_stop_resp.json`、`28_stop_task3_resp.json`、`29_tasks_list_after_control.json` |
| 8 | 收尾 | 隔离 uvicorn 与 mock 已停，8096/18096 无监听，仅 8099 生产仍在 | `30_ports_after_stop.txt` |

- 3 次 409 的 detail 均同时包含占用任务 id 与状态（`paused`/`running`/`pausing`），
  与预期一致；3 次 409 均未产生新任务行、未把占用任务置 hidden/改状态。
- 说明：步骤 1 后曾尝试 `POST /tasks/928b43034801/resume`，因该任务 `max_cycles=1`
  且已用 1 轮被预算守卫 409 拒绝（`08_resume_resp.json`，与 I-05 无关），因此另建
  `max_cycles=0` 的任务 2 以覆盖 `running`/`pausing` 状态。
- 数据库快照：`21_db_interface_loop_tasks.json`（收尾时任务 1 `stopped hidden=1`
  为任务 2 创建时被覆盖隐藏，任务 2 `stopped hidden=0`；任务 3 建于快照之后）与
  `26_results.db.snapshot`（隔离库，仅含 `interface_loop_*`/租约等表；仅测试数据）。
- 请求日志：`24_mock_requests.txt`（仅 `GET /api/public/test/...`，mock 仅本机 18096）；
  `25_uvicorn_log_tail.txt`（含 3 次 `POST .../batch 409 Conflict`）。
