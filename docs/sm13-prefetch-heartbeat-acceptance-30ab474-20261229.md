# SM13 预取 + 心跳 + R1 guard 只读验收（fix/sm13-prefetch-next-sn @ 30ab474）

- 日期：2026-12-29
- 验收对象：分支 `fix/sm13-prefetch-next-sn`，commit `30ab474`（基于 `6bd2119`/`72ce5aa`/`f2bf3fe`；未部署/未 push）
- 说明：验收期间 worktree 被其他流程推进（HEAD 先后为 `30ab474` → `cd6f3b8` → `48da22d`）；本轮全部验证用 `git archive 30ab474` 导出的干净副本执行（临时目录 `/media/.../sm13_30ab_clean*`，已删除），行号均为 `30ab474`。
- 只读核查现场：SE9_2（`172.25.200.244:18082`，只读 SSH）VERSION=`2.2.33`，`station_loop.py`/`flow_manager.py`/`dut_heartbeat.py` sha256 与 `48da22d` 完全一致，UDP 18090 由 uvicorn（pid 156726，`/data/product_test`）监听，17:00:39 启动日志 `dut heartbeat listener: {'enabled': True, 'started': True, 'port': 18090...}`。SE9_1 `127.0.0.1:18080` 连接被关闭、备用 `172.25.200.244:18080` 也连接关闭，未能检查。
- 性质：只读验收（未改代码/未部署/未 push/未碰现场；临时库/临时副本已删）

## 一、结论摘要

| # | 项 | 结论 | 说明 |
|---|----|------|------|
| 1 | R1 预取号启动前/恢复后复查离线 | **FAIL（guard 函数/单测通过，真实 _run 路径可绕过）** | 见第二节 1：`_wait_if_paused` 把 `current_step` 改成 `paused`，resume 后 guard 直接 return True 开测；重启后 `_prefetched_pair=None` 时 `_run` 根本不调 guard；合法换板后 loop 顶 guard 再查 1.0s，同 SN 重启用会被再次暂停 |
| 2 | 心跳（200ms/600ms、Python/shell、TCP 回退、agent 失败） | **FAIL（组件单测 PASS，真实流程未生效）** | 见第二节 2：PASS 后 1739 行先清 `current_test_id=""`，`_wait_for_board_power_off` 825 行用 `current_test_id` 查心跳 → 真实流程心跳永远查不到（实测 store 未被查询）；且 `flow_manager._cleanup` 606 行在流程结束（含 PASS）时立刻 `stop_agent_on_dut` 杀掉 agent，PASS 后不会继续发心跳。组件本身（agent/协议/600ms/TCP 回退/同 SN 在线不前进/离线后同或不同 SN 前进）单测与本地实测通过 |
| 3 | 预取顺序/不接触旧板/无号/失败/取消删除 | **PASS（附 1 项 pause 风险）** | 1728–1755 预取→更新显示→OEM；pregenerate_oem 仅本地文件；无号暂停、失败重测、取消/删除释放预取号（前轮+本轮测试）；风险：`_last_passed_identity` 1678 在预取前 SSH 读旧板、flow `_cleanup` 606 在流程结束后 SSH 杀 agent；waiting_power_off 期间调 `pause()` 会把预取号释放成 unused 但 `_prefetched_pair` 字典仍 used → `pre_reserved=True` 与 DB unused 冲突 |
| 4 | 取号自然序/回退/used 回滚 | **PASS** | `sn_natural_key` 38–45；`_pick_next` SN/MAC/idh_pairs 均按自然序；`_pick_retry` 接受 unused；`_release_unburned_used` 267–305 在 pause 490、recover 2270 调用；测试 303/338/373 通过 |
| 5 | 重点风险：guard 只给 1.0s | **存在（中高）** | 见第二节 5：guard 调 `_wait_for_board_power_off(ip, 1.0)`；心跳离线 600ms 后仅剩 0.4s，TCP 两次 1s 探测超过 1s；旧板刚断电、新板未启动时必然 timeout → 暂停并提示“旧板仍在线，请断电/换板”（误导），需再次 resume；合法换板若在 guard 时新板未上线会被误判超时 |
| 6 | 回归 | **PASS（数量与任务描述不同：10+19=29 passed，非 23）** | 干净副本 `test_station_prefetch_order.py` 10 passed、`test_dut_heartbeat.py` 19 passed（合计 29），全量 backend **933 passed, 1 skipped**；SE13 测试通过；Qt/Web 未改，`waiting_power_off` 显示“等待上电”、`waiting_pool` 未映射；无 confirm-board-swap 按钮/心跳状态 |
| 7 | 低风险复核：mark_defective / 异常清预取 | **均仍存在（30ab474）** | `mark_defective` 550–565 仍用 `current_sn_id/current_mac_id`（预取后=预取号），实测 SN2/M2 被标 defective；外层 `except` 1797–1806 未清 `_prefetched_pair`（仅 stop 分支 1792 清）。注：后续 `48da22d` 已修这两项 |

## 二、分项证据与行号（`backend/services/production/station_loop.py` @ 30ab474，除非注明）

### 1) R1（FAIL）

- guard 实现：`_ensure_board_offline_before_next_round` 1316–1355：
  - 1326–1333 `persisted_prefetch = step in (waiting_power_off, waiting_board_swap) and current_cycle>=1`；无 `_prefetched_pair` 且非 persisted 时 return True；
  - 1334–1336 `_board_swap_confirmed` 一次性消费；
  - **1337–1338 `if step not in ("waiting_power_off","waiting_board_swap"): return True`**；
  - 1342–1344 调 `_wait_for_board_power_off(ip, 1.0, old_identity)`；new_board → True；否则 1350–1354 `_pause.set()` + `status=paused, current_step=waiting_power_off, message="旧板仍在线，请断电/换板"` 返回 False。
- 调用点：1498–1506 只在 `if self._prefetched_pair:` 分支内调用 guard；失败后 `_wait_if_paused()` 再 `continue`。
- **绕过 1（resume 后 step 被改）**：`_wait_if_paused` 710–720 在进入暂停时 713 行 `_update(status="paused", message="已暂停", current_step="paused")`；`resume()` 499–514 只清 pause/set resume、`_update(status=running, message=已恢复)`，不改回 `current_step`。于是：
  - guard1 返回 False 且 `current_step=waiting_power_off`；
  - `_wait_if_paused` 进入后 `current_step` 变 `paused`；
  - 点恢复后回到循环顶，guard 看到 `step="paused"`（不在 waiting_*）→ 1337–1338 直接 `return True` → 直接使用 `_prefetched_pair` 开第二轮。
  - 实测（干净副本、真实 `_run` + 模拟旧板在线）：guard 首次阻塞后 `task.resume()`（未断电），事件出现 **第二次 `fm_start(2, 'SN1')`**；`calls=2`、`step=stopped`（随后我停止）。直接调用序列也复现：`guard1=False step=waiting_power_off → _wait_if_paused 后 step=paused → guard2=True`。
  - `test_r1_resume_without_poweroff_does_not_start_next_round`（265–283）用 `seq=iter([True,True,False])` 替换 `_wait_if_paused`，绕过了真实 step 被改写的行为，因此测试通过但真实路径失败。
- **绕过 2（重启持久化 waiting 不复查）**：guard 本身支持 `persisted_prefetch`（1329–1331），但 `_run` 只在 1498 `if self._prefetched_pair:` 内调用它。服务重启后内存 `_prefetched_pair=None`，`current_step=waiting_power_off`、`current_cycle>=1`、`current_sn_id` 指向已预取 used 号、`last_result=""` → 走 else 分支 `_pick_retry()`（1010–1045，接受 used）直接开测，**不经过 guard**。实测（重启状态模拟）：`fm_start=[('fm_start',1,'SN1')]`、`power_off_calls=0`。`test_r1_guard_after_restart_persisted_waiting_step`（325–337）只直接调 guard 函数，不经过 `_run`，未覆盖该路径。
- **confirm-board-swap 只放行一次**：函数 516–526 置 `_board_swap_confirmed=True`、清 pause/set resume；API 路由 `production_api.py:257–264`；直接调用 guard 实测：guard1 False → 置 flag → guard2 True 且 flag 变 False → guard3 False（一次性成立）。但真实流程里：
  - 在 post-pass 超时暂停后调 confirm：post-pass 内层 `while True` 1764–1766 消费 flag 得 `outcome="new_board"`，但此前 `_wait_if_paused` 已把 `current_step` 改成 `paused`，回到 loop 顶 guard 因 step=paused 直接 True → 开测（不再复查）；同时这也意味着“只放行一次”在 post-pass 路径被消费后 loop 顶 guard 不再校验（因绕过）。
  - 若在正常测试中（非暂停）提前调用 confirm，flag 保持 True，会在下一次 PASS 的 post-pass 等待循环 1764 被消费 → 跳过断电等待一次（未做防呆）。
- **无预取号首轮**：`test_r1_guard_not_applied_first_round`（340–353）通过；`current_cycle=0`、`_prefetched_pair=None` 时 guard 返回 True（直接实测）。
- **合法换板后 guard 二次检查**：post-pass 等待返回 `new_board` 后，loop 顶仍保留 `_prefetched_pair`，会再进 guard 调 1.0s 等待；若新板 `device_sn` 不同且 TCP 在线 → 立即 `new_board`（实测 0.0s）；若同 `device_sn`（同板重启）或身份读空 → 1.0s timeout → 再次暂停（实测 post-pass new_board 后 guard timeout → paused）。

### 2) 心跳（组件 PASS，真实流程 FAIL）

- 组件/协议（`dut_heartbeat.py`）：
  - `DEFAULT_PORT=18090`（30）、`DEFAULT_INTERVAL_MS=200`（31）、`DEFAULT_GRACE_SECONDS=0.6`（32）；`parse_packet` 58–105；`HeartbeatStore` 107–195（age/online；`get` 按 test_id+可选 device_sn 取最新）；`HeartbeatListener` 197–268（UDP bind/SO_REUSEADDR 216）；`classify_board_change` 270–317；`get_heartbeat_listener` 325–348；`start_listener_if_enabled` 350–358；`start_agent_on_dut` 433–477（python 优先，无 python3 回退 shell `/dev/udp`）；`_has_python3` 479–485；`stop_agent_on_dut` 487–492；`agent_stop_command` 422–425（pkill `.py`+`.sh` + rm）。
  - agent 文件：`data/SM13_test_files/dut_heartbeat_agent.py` 与 `SE13` 相同、`.sh` 与 `SE13` 相同；`bash -n`/`py_compile` 通过。本地 loopback 实测：python `--once` 发合法 JSON 包；shell 0.8s 收到 8 包（约 100ms 间隔参数），JSON magic/字段正确。读取优先级：python `serverip → server_ip → routeip → --server`；shell 相同；600ms 离线单测 95–108 通过；UDP listener 单测 110–131 通过；TCP 回退单测 281–301 通过；同 SN 在线不前进单测 196–212 通过；离线后同/不同 SN 前进单测 214–279/495 通过。
- **真实流程缺陷 1：心跳查询用的 test_id 在 PASS 后被清空**：
  - `_wait_for_board_power_off` 825 行 `test_id = str(self.cfg.get("current_test_id") or "")`；`_hb_now` 844–850 若 `not test_id` 直接返回 None。
  - PASS 预取块 1733–1742 `_update(... current_test_id="" ...)` 在 1758–1768 调用 `_wait_for_board_power_off` **之前**执行。
  - 实测：`current_test_id=""` + 心跳 store 有新鲜包时，`_wait_for_board_power_off` 不查询 store（日志 `等待设备断电/离线超时（1s）`），走 TCP 回退；`current_test_id="tid"` 时才会用心跳。因此“心跳优先 200ms/600ms 快速断电/换板”在真实工位循环的 PASS 后等待与 guard 中**不会生效**。
- **真实流程缺陷 2：flow 结束即杀 agent**：`flow_manager.py` 536–565 `_run` 的 `finally: self._cleanup(flow)`；`_cleanup` 606 `self._stop_dut_heartbeat(flow)` 无条件调用 → `stop_agent_on_dut`（1620–1629）执行 `pkill -f /data/pt_heartbeat_agent.py; pkill ...sh; rm -f ...`。flow 在接口测试 PASS 后进入 `status="done"` 仍走 finally → agent 在 PASS 后被立即杀掉并删除，与“PASS 后继续发，随断电消失”的设计相反；PASS 后只能靠 TCP 回退（且 test_id 已空）。`_start_dut_heartbeat` 在 1684（测试启动后）才启动。
- **真实流程缺陷 3（组件级）**：`start_agent_on_dut` 433–477 只把 `"[ssh 失败]"` 当作失败；`flow_manager._ssh_cmd` 1941–1953 在 SSH connect 失败时返回 `""`（不是 `"[ssh 失败]"`）→ install/start 返回空串会被判 `ok=True`（假成功，心跳实际不存在；随后 TCP 回退）。`_has_python3` 对空输出返回 False → 走 shell 分支，同样可能假成功。
- 其他：`HeartbeatListener.start` 216 `SO_REUSEADDR`，实测同一 UDP 端口两个 listener 都 `start()` 成功（无 error）→ 多后端/端口冲突时不会报错，包可能被任一 socket 抢走；与现网服务冲突时需注意。

### 3) 预取顺序/不接触旧板/无号/失败/取消删除（PASS + 风险）

- 1728–1755：`_prefetch_next_pair` → 1733–1742 `_update(current_sn/current_mac/... current_step=waiting_power_off)` → 1745 `_prefetched_pair=(next_sn,next_mac)` → 1751 `pregenerate_oem()` → 1758–1768 等离线；下一轮 1498–1513 使用预取对 → `fm.start`。
- 预取 933–964 只调用 `_claim_first_pair`/`_claim_first_sn`（号池 DB）、`_update`、`_log`；`pregenerate_oem` 1235–1314 只读 `_reserved_sn/_reserved_mac` 并写本地 `oem_<IP>.bin`；该块本身不调 `fm.start`、不 SSH。
- 但 PASS 后仍有两处接触旧板：`_last_passed_identity` 在 1678–1680 调 `_read_board_identity(ip)`（SSH 读 OEM + boot_id）发生在预取前；`flow_manager._cleanup` 606 的 `_stop_dut_heartbeat` SSH 杀 agent 发生在 flow done 后。若要求“PASS 后预取/OEM 期间绝不 SSH 旧板”，需注意这两处。
- 无号暂停：949–963 `waiting_pool`、保留 `current_sn`、`_resume.wait()` 后重试；测试 175–194 通过。
- 失败重测：仅 `if result == "pass"`（1727）预取；失败下一轮 `_pick_retry` 同 SN；测试 227–244 通过。
- 取消/删除释放预取号：stop 分支 1790–1796 `_prefetched_pair=None` + `_release_claims()`；`delete()` 568–595 `_prefetched_pair=None` + 未烧 `_release_claims(force=True)`；`_release_unburned_used` 267–305 按 `oem_bindings`/`last_result` 决定 used/unused；测试与临时库实测（前轮 + 本轮 `test_recover_releases_unburned_used_keeps_burned` 等）通过。
- **风险 P1（pause 与预取号不一致）**：`pause()` 463–497 在 490 调 `_release_unburned_used(con, self.cfg)`；在 `waiting_power_off`（`last_result=""`、未烧）调 pause 会把预取号从 used 改回 unused（临时库实测 SN2/M2 → unused），但 `_prefetched_pair` 内存字典仍 `status="used"`；`resume()` 后 `_flow_params` 998–999 `pre_reserved=True`，`flow_manager._prepare` 669–671 要求 `status in (reserved,burning,retry,used)`，DB 是 unused → `ValueError("SN 预占状态异常：unused")`，第二轮直接失败。守卫暂停（1350）与超时暂停（1775）直接 `_pause.set()` 不调 `pause()`，不触发；只有人工点暂停会触发。

### 4) 取号自然序/回退/used 回滚（PASS）

- `sn_natural_key` 38–45：正则取尾部数字，`SN2 < SN10`；非数字回退字符串序。
- `_pick_next` 1047–1112：主查询 `min(rows, key=sn_natural_key(sn0))`（1058–1059）；idh_pairs 回退同样按自然序（1064–1071）；MAC 配对与回退按 `sn_natural_key(mac0)`（1090–1106）。测试 303–336 通过（SN10 先入库仍选 SN2；idh_pairs 回退选 SN2）。
- `_pick_retry` 1010–1045：status 含 `unused`（1029/1035），pause 释放后仍可沿用同一 id。
- `_release_unburned_used` 267–305：`last_result=="pass"` 不释放；有 `oem_bindings result='pass'` 不释放；否则 used → unused（SN/MAC）。pause 490、`_recover` 2270 调用；测试 338–409 通过（未烧释放、已烧保持、pause 释放预占）。
- `_recover` 2223–2295：`paused` 任务只释放未烧 used 后 `continue`（不自动启动）；运行中任务释放 reserved/burning/retry + 未烧 used，并重置 `current_step=waiting_power_off` 后 start。

### 5) guard 只给 1.0s 的风险（实测）

- `_ensure_board_offline_before_next_round` 1343–1344 固定 `timeout=1.0`；`_wait_for_board_power_off` 内部 `deadline=now+max(1.0,timeout)`，phase1（等离线）和 phase2（等重新上线）**共用同一个 deadline**（854、906）。
- 实测（干净副本，真实 `_wait_for_board_power_off`，1.0s）：
  - 心跳在线同 SN（test_id 有值）→ 1.8s timeout（心跳 600ms 判离线后 phase2 无时间等上线）；
  - 心跳在线不同 SN（test_id 有值）→ 1.2s timeout（同上：phase1 未先见离线，心跳包 age 到 600ms 后判离线，phase2 超时）；
  - 心跳离线 age=5 + TCP 在线（不同 SN）→ `new_board` 0.2s；
  - 心跳离线 age=5 + TCP 不在线（新板未启动）→ 1.2s timeout；
  - `current_test_id=""`（真实 PASS 后状态）+ TCP 在线不同 SN → `new_board` 0.2s（走 SSH 身份变化）；
  - `current_test_id=""` + TCP 在线同 SN → 1.2s timeout；
  - `current_test_id=""` + TCP 不在线（旧板已断电、新板未启动）→ 1.2s timeout。
- 结论：**旧板刚断电、新板尚未启动时，guard 的 1.0s 必然超时**（TCP 回退需连续 2 次失败、每次 1s 超时，本身 >1s；心跳需 600ms 判离线后仅剩 0.4s 等新板上线），会把合法换板判成 timeout 并暂停，提示“旧板仍在线，请断电/换板”（文案与实际相反），需要再点恢复。即使新板已启动但身份读空（SSH/OEM 读失败）同样 timeout。
- 另外 `_tcp_fail_count` 是任务级持久计数（879/894），phase1 失败一次后未清零（仅 probe 成功清零 881），跨多次 guard/post-pass 调用可能把 `tcp_fail` 累计到 2 提前判离线。

### 6) 回归/测试/Qt

- 干净导出：`PYTHONPATH=. python3 -m pytest backend/tests/test_station_prefetch_order.py -q` → **10 passed**；`test_dut_heartbeat.py` → **19 passed**（合计 **29 passed**；任务描述写 23 passed，实际数量为 29）；全量 `backend/tests` → **933 passed, 1 skipped**。
- SE13 分支：`test_se13_prefetches_via_claim_first_sn`（246–262）通过；`_prefetch_next_pair` 对 SE13 用 `_claim_first_sn`、mac=None；`test_wait_for_board_power_off_detects_tcp_down_fallback`（test_se13_station_loop）通过；agent 脚本 SM13/SE13 逐字节相同。
- Qt/Web：本 commit 未改 `frontend/src`/`qt_console`。`qt_console/pages/production_page.cpp:69` `waiting_power_off` 显示“等待上电”（实际语义是等待断电/换板，文案误导）；`waiting_pool` 未在 Qt `stepText` 或 Web `ProductionTestView.vue`（583–587 只有 waiting_flash/waiting_power_off）映射 → 显示原始英文、`taskStepIndex` 返回 -1；`confirm-board-swap` 无 Qt/Web 按钮（仅 API）；心跳状态/agent 状态无展示。
- 任务要求 1 中“无预取号首轮不受影响”：测试 340–353 + 直接实测 guard 返回 True。
- 任务要求 1 中“confirm-board-swap 只放行一次”：guard 函数直接调用成立（实测），但真实流程中因 step 被改 paused 会在 post-pass 消费后绕过 guard（见上），且提前调用会残留 flag 到下一次 PASS。

### 7) 低风险复核

- `mark_defective` 550–565：仍取 `current_sn_id/current_mac_id`；PASS 预取后这两项已指向预取下一号（1733–1738），临时库实测 `mark_defective()` 后 `SN2/M2` 变 `defective`、`SN1/M1` 仍 used → **仍会误标预取号**（后续 `48da22d` 已修：`_last_tested_*`）。
- 异常退出清 `_prefetched_pair`：外层 `except Exception` 1797–1806 未清（仅 stop 分支 1792 清）；`finally` 1811 只 stop agent；**仍存在**（`48da22d` 已修）。`create()` 异常 2150–2155 已清并 `_release_claims(force=True)`（PASS）。

## 三、现场风险清单

| 编号 | 级别 | 风险 | 证据 | 建议 |
|------|------|------|------|------|
| H1 | 高 | 心跳在真实 PASS 后等待/guard 中不生效：`current_test_id` 被清空（1739）后 `_wait_for_board_power_off` 825 取不到 test_id，`_hb_now` 直接 None → 全走 TCP；同时 `flow_manager._cleanup` 606 在 PASS 结束时杀 agent/rm 脚本，PASS 后没有心跳包可发 | 实测 current_test_id="" 时 store 不查询；flow `_run` finally 565 → cleanup 606；`_start_dut_heartbeat` 1684 | PASS 前保留 test_id（例如 `_last_test_id` 供等待使用），flow 完成时（done）不要 stop agent，改由 station_loop 在换板/任务结束时清理 |
| R1-A | 高 | R1 guard 真实路径可绕过：guard 暂停后 `_wait_if_paused` 把 `current_step` 改为 `paused`，resume 后 guard 的 `step not in (waiting_*)` 直接 True → 未断电即开第二轮（实测 `fm_start` 2）；`confirm-board-swap` 在 post-pass 消费后同样因 step=paused 绕过 guard | 710–720、1337–1338、1498–1506；实测 | guard 判断改用独立状态/标志（如 `_prefetched_pending`/等待标志），不要依赖会被 `_wait_if_paused` 改写的 `current_step`；resume 时恢复 waiting 状态 |
| R1-B | 中高 | 服务重启后持久化 waiting 状态不复查：guard 有 `persisted_prefetch` 分支，但 `_run` 只在 `if self._prefetched_pair:` 内调用；重启后内存 pair 丢失走 `_pick_retry` 直接开测（实测 0 次 power_off） | 1329–1333、1498–1501、1010–1045；实测 | 把 guard 调用移到分支外（`48da22d` 已这样做）并用持久化 `prefetched_pending` 标记 |
| G1 | 中高 | guard 只给 1.0s：旧板刚断电、新板未启动/未上线时必 timeout 并提示“旧板仍在线”；心跳 600ms 判离线后仅剩 0.4s；TCP 两次 1s 探测 >1s；身份读空也 timeout；`_tcp_fail_count` 跨调用累计 | 1343–1344、854/906、879/894；实测 | guard 使用较长/可配置等待（如 ≥ wait_down_timeout 或至少 5–10s），或与 post-pass 等待合并、记录“已确认离线”状态避免 loop 顶二次等待；文案按真实原因区分 |
| G2 | 中 | 合法换板后被 loop 顶 guard 二次等待：同 `device_sn` 重启或身份读空 → 1.0s timeout 再暂停，需要再次 resume；`waiting_power_off` 显示“等待上电”（Qt 69）误导 | 实测 post-pass new_board 后 guard timeout paused | 同 G1；Qt/Web 文案改为“等待断电/换板” |
| P1 | 中 | `waiting_power_off` 期间人工 `pause()`：`_release_unburned_used` 把预取号回 unused，但 `_prefetched_pair` 字典仍 `used` → resume 后 `pre_reserved=True` 与 DB unused 冲突，flow `_prepare` 报“预占状态异常：unused”，第二轮失败 | 490、267–305、998、flow_manager 669–671；临时库实测 | pause 时若存在 `_prefetched_pair` 同步其状态/不释放预取号，或 resume 前从 DB 刷新 status；或 `_flow_params` 按 DB 实时状态计算 `pre_reserved` |
| P2 | 中 | `confirm-board-swap` 提前调用会残留 flag，下一次 PASS 的 post-pass 等待循环 1764 会消费它并跳过断电等待；无 Qt/Web 按钮，只能 API 调用；消费后 loop 顶 guard 因 step=paused 绕过 | 516–526、1764–1766；实测 | flag 仅在暂停等待换板时允许设置（否则拒绝/清除），并修复 R1-A |
| M1 | 中 | `mark_defective` 在预取后误标预取下一号（临时库实测 SN2/M2 → defective）；异常 `except` 未清 `_prefetched_pair` | 550–565、1797–1806 | 按上一轮实际测试 SN id 记录（`48da22d` 已修）；异常分支清 pair |
| S1 | 中（现场） | 心跳端口 18090：SE9_2 现网 2.2.33（48da22d）已由 uvicorn 监听 0.0.0.0:18090（只读核实，pid 156726）；SE9_1 18080 连接关闭无法核实。若有其它服务占用 18090，bind 失败回退 TCP；`SO_REUSEADDR` 使重复 bind 不报错（实测两个 listener 同端口均 start True），多后端会分抢 UDP 包 | 216；SE9_2 只读 ss/journal；实测 | 部署前 `ss -lunp | grep 18090` 核对；考虑 `SO_REUSEPORT`/独占或配置端口；多实例不要共用 |
| S2 | 中（现场） | agent 路径 `/data/pt_heartbeat_agent.py`/`.sh`：`remove_test_files` 只删 `/data/<LINE>_test_files`（config_service 约 2065–2074），不会清 agent；正常由 flow cleanup/station_loop finally `stop_agent_on_dut` 删除；若清理时 SSH 失败或板断电前 SSH 不通，agent 文件残留（/data 重启仍在，但不会自启），进程若仍运行会继续发旧 test_id 心跳，listener store 累积记录 | dut_heartbeat 33–34、422–425；config_service 2065–2074；station_loop finally 1811 | 任务开始/结束兜底清理；listener 按 test_id 定期清理旧记录；现场可检查 /data 残留 |
| S3 | 低（现场） | UDP 单播到 config.txt 的 serverip/routeip；跨 VLAN/防火墙阻断 UDP 18090 时无心跳→回退 TCP（1s 探测、无 600ms 快速离线）；agent 读 config 优先 serverip 再 routeip，若 serverip 指向非平台地址心跳会发错 | agent read_server_ip；flow `_wait` TCP 回退 | 现场确认 DUT 到平台 UDP 18090 可达、config serverip/routeip 正确 |
| S4 | 低（现场） | 平台重启 listener 恢复：main 151–153 启动、188–189 关闭重置；SE9_2 2.2.33 journal 17:00:39 显示启动成功；若端口被占/失败会记录 error 并回退 TCP | main 151–153/188–189；SE9_2 日志 | 重启后检查日志 `dut heartbeat listener` started/error |
| S5 | 低 | shell agent `sleep 0.200` 依赖 busybox 小数 sleep；若不支持会快速循环刷包；JSON 字段未转义（device_sn/mac 正常值安全）；`read_server_ip` 正则接受 >255 段；`start_agent_on_dut` 把 SSH connect 失败返回空串误判成功（`[ssh 失败]` 才判失败） | agent.sh 70；dut_heartbeat 433–477；flow_manager `_ssh_cmd` 1945 | 现场实测无 python3 板（或用 `sleep 1` 兜底/检查 busybox）；install/start 校验返回非空或明确成功标记 |
| S6 | 低（既有） | 进程/线程清理：flow cleanup 与 station_loop finally 双重 `stop_agent_on_dut`（各 SSH 一次）；`finally` 在板断电时 SSH 失败被忽略 | flow_manager 606、station_loop 1811 | 可接受 |
| S7 | 低 | Qt/Web：`waiting_pool` 未映射显示原始英文；无 confirm-board-swap/心跳状态展示；`waiting_power_off` 文案“等待上电”易误解 | production_page.cpp 69/206；ProductionTestView.vue 583–587 | 后续补 UI 映射与按钮 |

## 四、只读边界声明

- 未改任何业务代码、未部署、未 push、未重启、未碰板卡/IDH；仅只读 SSH 查 SE9_2（`172.25.200.244:18082`）VERSION/ss/journal/sha256；
- 验证使用 `git archive 30ab474` 干净副本（`/media/.../sm13_30ab_clean*`、`sm13_30ab_c*`，已删除）与临时 `Config.DATA_DIR/CFG_DIR`（已删除）；pytest 夹具隔离；
- 注：验收期间 worktree 被推进到 `48da22d`（SE9_2 现网 2.2.33 的 station_loop/flow_manager hash 与 48da22d 一致）；本报告结论仅针对 `30ab474`，`48da22d` 修复了 R3/R4 并统一 guard 位置，但 H1（test_id 清空/flow cleanup 杀 agent）与 R1-A（step=paused 绕过）仍存在（仅静态核对）。

## 五、补充复验（同日二次，针对 VO 最终验收更新）

- 环境：再次 `git archive 30ab474` 导出干净副本（临时目录 `sm13_30ab_v`，已删除）；worktree HEAD 仍为 `48da22d`（未触碰）。
- 复跑测试：`test_station_prefetch_order.py` 10 + `test_dut_heartbeat.py` 19 = **29 passed**（任务描述“23 passed”与实测不符）；全量 backend 首跑 1 failed（`test_firmware_import.py::test_remote_import_success_with_fake_dfss`，1/3 单测重跑失败），全量复跑 **933 passed, 1 skipped**，判为与本次无关的 flaky（30ab474 未改 firmware_import）。
- 逐项复核结论与首轮一致：
  1. R1 **FAIL**：再次实测 `guard1=False step=waiting_power_off` → 真实 `_wait_if_paused` 后 `step=paused` → `guard2=True`；真实 `_run` 模拟（旧板在线）`task.resume()` 后出现第二次 `fm_start(2,'SN1')`。重启持久化 waiting（`_prefetched_pair=None`、cycle=3、step=waiting_power_off）实测 `fm_start` 直接 1 次、`power_off=0`。`confirm-board-swap` 一次性成立（guard 直接调用），但 post-pass 消费后 loop 顶 guard 因 step=paused 绕过；`test_r1_resume_without_poweroff_does_not_start_next_round`（265–283）用 `seq` 替换 `_wait_if_paused`，未覆盖真实 step 改写。
  2. 心跳 **FAIL（真实流程）**：`current_test_id` 在 1739 清空后 `_wait_for_board_power_off` 825 取不到 test_id；`flow_manager._cleanup` 606 在 flow `_run` finally（565，done 后仍执行）杀 agent。agent 脚本语法/一致性/loopback 发包正常。
  3. 预取/取消删除释放 **PASS**：cancel/delete 临时库实测 SN2/M2 回 unused、SN1/M1 保持 used。
  4. 取号 **PASS**：自然序/idh_pairs 回退/used 回滚与首轮一致。
  5. G1（guard 1.0s）中高风险、P1（pause 释放预取号与 pre_reserved 冲突）与首轮一致。
  6. 低风险复核：`mark_defective` 在 30ab474 实测仍把预取号 SN2/M2 标 defective；外层 `except` 仍未清 `_prefetched_pair`（`48da22d` 已修，不在 30ab474）。
  7. 资源/清理：SE9_2 2.2.33（48da22d 同 hash）只读确认 UDP 18090 由 uvicorn 监听；`remove_test_files` 仅 `rm -rf /data/<LINE>_test_files`（config_service 2064–2075），不清 `/data/pt_heartbeat_agent.py|.sh`；`agent_stop_command` 422–425 pkill+rm；`SO_REUSEADDR` 重复 bind 不报错；`start_agent_on_dut` 把 `_ssh_cmd` 空串当成功。
