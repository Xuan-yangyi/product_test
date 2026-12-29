# SM13 PASS 后预取顺序只读验收（fix/sm13-prefetch-next-sn @ 6bd2119）

- 日期：2026-12-29
- 验收对象：分支 `fix/sm13-prefetch-next-sn`，commit `6bd2119`（基于 `43568fd`，未部署/未 push）
- 说明：worktree `/media/cvitek2/martin.xuan/edge_sdk/product_test/sm13-prefetch-wt` 在验收期间出现**未提交的工作区改动**（`backend/api/production_api.py`、`backend/main.py`、`backend/services/production/flow_manager.py`、`backend/services/production/station_loop.py`、`backend/tests/test_se13_station_loop.py`、`backend/tests/test_station_prefetch_order.py`，以及未跟踪的 `dut_heartbeat.py`、`test_dut_heartbeat.py`、两份 `dut_heartbeat_agent.py`；mtime 16:17–16:22，非 6bd2119 内容）。为避免污染，本轮全部验证用 `git archive 6bd2119` 导出的干净副本执行（临时目录 `/media/.../sm13_6bd_clean*`，已删除）；`git ls-tree 6bd2119` 确认无 heartbeat/identity 文件。
- 改动范围（`git diff --stat 43568fd..6bd2119`）：`backend/services/production/station_loop.py`（+96/-9）、`backend/tests/test_station_prefetch_order.py`（+254）
- 性质：只读验收（未改代码/未部署/未 push/未碰现场；行为验证在临时数据目录与 `git archive` 干净副本）

## 一、结论摘要

| # | 项 | 结论 | 说明 |
|---|----|------|------|
| 1 | PASS 顺序：prefetch → 更新 current_sn/mac → pregenerate OEM → wait_for_board_power_off → 第二轮 flow；预取/OEM 不调 flow.start、不接触旧板 | **PASS** | `_run` 1390 `_prefetch_next_pair` → 1393–1406 `_update(current_sn/current_mac/...)` → 1407 `_prefetched_pair=...` → 1413 `pregenerate_oem()` → 1421 `_wait_for_board_power_off` → 下一轮循环顶 1174 沿用预取对 → 1202 `fm.start`；预取/生成 OEM 只做号池 DB 与本地 `oem_<IP>.bin` 文件写入，不调 `fm.start`、不 SSH 旧板（测试事件顺序断言见 135–165） |
| 2 | 不会用新 SN 测旧板：旧板未断电/未换板不得启动第二轮 flow；超时暂停且下一号/OEM 已就绪 | **PASS（正常等待路径）；附 2 项风险：resume 不复查板、同板重启误判** | `_wait_for_board_power_off`（642–655）等待 SSH 断开；超时返回 False → 1421–1433 暂停，消息含 `下一号 <SN> OEM 已就绪`；测试 188–217 验证暂停前仅 1 次 `fm_start`。**风险见第三节 R1/R2**：超时暂停后点「恢复」不复查旧板是否已断电/换板，直接复用预取对开测；`_ssh_ok` 只看 SSH 断开，同板重启/瞬时网络断也会被判为「已断电换板」 |
| 3 | 号池状态：预取号标记 used；取消/删除/异常释放（未烧回 unused；已烧保持 used）；`_prefetched_pair` 清理 | **PASS（含 1 项 mark_defective 关联风险）** | `_claim_first_pair`/`_claim_first_sn` 先 reserve 再 `mark_pool_used`（临时库实测 SN/MAC → used）；取消/停止（1438–1439 `_prefetched_pair=None` + `_release_claims`）、删除（501 清理 + 508 `_release_claims(force=True)`）都会把未烧的预取号回 unused（实测 cancel/delete：旧通过 SN 保持 used、预取 SN 回 unused；若预取 SN 已有 `oem_bindings` pass 则保持 used）。`mark_defective` 会用 `current_*`（此时=预取下一号）标记 defective，见风险 R3 |
| 4 | 无下一号：暂停、保持旧 SN 显示、不生成空 SN；恢复后重新预取 | **PASS** | `_prefetch_next_pair` 674–684：`_pause.set`、`status=paused/current_step=waiting_pool`，message 保留 `current_sn`，不改 `current_sn` 为空；`_resume.wait()` 唤醒后清 pause 并循环重新 claim；测试 167–186 + 临时库实测（无号→paused 且 current_sn 不变；补号+resume→取到新号） |
| 5 | 失败分支：不预取，仍 `_pick_retry` 同一 SN | **PASS** | 预取仅在 `if result == "pass":`（1387）内；失败路径不触发 prefetch/claim/pregenerate；下一轮 `_prefetched_pair` 为 None → `_pick_retry` 返回当前 SN（734–769）；测试 219–236 断言 `pick_retry` 被调、无 `pick_next`/`claim_pair` |
| 6 | 回归/测试：5 passed、全量 909、SE13 分支 | **PASS** | 干净导出：`test_station_prefetch_order.py` **5 passed**；全量 backend **909 passed, 1 skipped**（4e0d2ee 基线 904 + 5）；SE13 测试 238–254 通过（`_claim_first_sn`、mac=None、第二轮 SN1） |

## 二、分项证据与行号（`backend/services/production/station_loop.py` @ 6bd2119）

### 1) PASS 顺序 PASS

- 1390 `next_sn, next_mac = self._prefetch_next_pair(line)`；
- 1391–1394：预取失败/停止时 `break`；
- 1395–1406：`_update(current_sn=next_sn["sn0"], current_mac=..., current_sn_id=next_sn["id"], current_mac_id=..., current_flow_id="", current_test_id="", last_result="", ..., current_step="waiting_power_off", message="本轮通过，已预取下一号 ... 等待旧板断电/换板")`；
- 1407 `self._prefetched_pair = (next_sn, next_mac)`；
- 1412–1414 `self.pregenerate_oem()`（异常捕获仅记录“忽略，prepare 会重生成”）；
- 1415–1419 `_update(current_step="waiting_power_off", message="... 下一号 ... OEM 已就绪 ...")`；
- 1420–1421 `wait_timeout=...`；`_wait_for_board_power_off(ip, wait_timeout)`；
- 下一轮循环顶：1174–1179 若 `_prefetched_pair` → 取用并置 None，日志「沿用 PASS 后预取的下一号」；1202 `fm.start(self._flow_params(sn, mac))`。
- 预取/生成 OEM 行为：`_prefetch_next_pair`（657–689）只调用 `_claim_first_pair`/`_claim_first_sn`（号池 DB）、`_update`（station_tasks DB）、`_log`；`pregenerate_oem`（952–1031）只读 `_reserved_sn()`/`_reserved_mac()` 并写本地 `oem_<IP>.bin` 到 `OEM_TFTP_DIR`/`tftp_root`/package_dir —— **无 `fm.start`、无 SSH**。注：PASS 后原有 `_clean_marker(ip)` 在 1385（预取之前，已有行为，SSH 清 SD 标记）。
- 测试 135–165 `test_pass_prefetches_next_then_waits_poweroff_then_starts`：事件序断言 `prefetch < pregenerate < power_off < 第二次 fm_start`，第二轮 `sn0=="SN1"`，且更新显示下一号发生在 power_off 之前。

### 2) 旧板未断电/未换板不启动第二轮 flow PASS（正常路径）

- `_wait_for_board_power_off`（642–655）：`ip` 为空直接 True；否则循环直到 `not self._ssh_ok(ip)`（`_ssh_ok` 545–549 用 `flow_manager._ssh_cmd(ip, "echo station-ready")`）→ 记日志「已检测到设备 SSH 断开，允许进入下一轮」返回 True；超时返回 False。
- 超时路径 1421–1433：`_pause.set()`、`_resume.clear()`、`status="paused", pause_requested=1, current_step="waiting_power_off", message=f"等待断电/换板超时（{timeout}s），下一号 {next_sn['sn0']} OEM 已就绪，请断电后恢复任务"`，然后 `_wait_if_paused()` 阻塞；期间不进入循环顶，不调 `fm.start`。
- 测试 188–217 `test_pass_poweroff_timeout_pauses_with_next_ready`：`power_off=False`，暂停消息含 `SN1` 与 `OEM 已就绪`，`fm_start` 仅 1 次，事件序 prefetch < pregenerate < power_off。

### 3) 号池状态与释放

- 预取标记 used：`_claim_first_pair`（880–910）→ `oem_service.reserve("sn"/"mac")` + `_mark_pool_used`（868–878：`UPDATE ... SET status='used', used_at=...`）；`_claim_first_sn`（831–866）同理（SE13 只 SN）。
- 实测（临时 `Config.DATA_DIR` + sqlite 建表）：SM13 池 `SN1/MAC1` 被 claim 后 status 由 unused → used；SE13 `_claim_first_sn` → used。
- 取消/停止：`cancel()`（448–466）置 stop+resume；线程走 `_run` 1436 `if self._stop.is_set()` → 1438 `self._prefetched_pair = None` + 1439 `self._release_claims()`。`_release_claims`（573–602）按 `current_sn_id/current_mac_id` 释放；PASS 预取后 `current_*` 已更新为预取下一号、`last_result=""`（1398 重置），未烧（无 `oem_bindings` pass）→ `keep_used=False` → `status IN (reserved,burning,retry,used)` 改回 unused。实测 cancel：旧通过 SN1 保持 used、预取 SN2 回 unused、MAC 同步。
- 删除：`delete()`（488–517）置 stop/resume、join 线程、501 `_prefetched_pair=None`、504 `_oem_burned_for_current()`；未烧 → 508 `_release_claims(force=True)`。实测 delete：旧通过 SN1 保持 used、预取 SN2 回 unused。若预取 SN 已有 `oem_bindings` pass（模拟）→ `_oem_burned_for_current()` true → 保持 used。
- 异常路径：`except Exception` 1443–1453 只在 `_stop.is_set()` 时 `_release_claims()`；非 stop 的异常（如接口测试失败）保留当前 SN 供重试（既有语义）；注意此时 `_prefetched_pair` 未显式清空（若异常发生在预取后、进入下一轮前），见 R4。
- 重启恢复：`_recover`（1857 起）只释放 `reserved/burning/retry`，used 不动；`current_*` 已指向预取号且 `last_result=""`，重启后 `_pick_retry` 能取回该 used 号（实测），不会丢号。`_prefetched_pair` 为内存字段，重启后为 None，靠 `current_*`+`_pick_retry` 复用。

### 4) 无下一号 PASS

- `_prefetch_next_pair` 657–689：池无可用 → `_pause.set()`、`_resume.clear()`；`_update(status="paused", pause_requested=1, current_step="waiting_pool", message=f"号池无可用 {need}，任务暂停等待补号（当前显示上一轮 SN={self.cfg.get('current_sn') or ''}）")`；不写 `current_sn`（不产生空 SN）；`self._resume.wait()`；`_stop` 则返回 `(None, None)`；否则 `_pause.clear()`、`_update(status="running", message="已恢复，重新预取下一号")` 并回到 while 重试 claim。
- 测试 167–186 `test_pass_no_next_pair_pauses_and_keeps_current_sn`：`_pause` 置位、`waiting_pool` 消息含「号池无可用」、无 `current_sn=""` 更新、`cfg["current_sn"]=="SN0"`。实测（临时库）：无号 → pause=True、current_sn 不变；补 `SN9/MAC9` + resume → 返回 `SN9`，pause 清。
- 注意：在 `_prefetch_next_pair` 暂停等待时，`_run` 线程阻塞在 `_resume.wait()` 内（不经过 `_wait_if_paused`）；`resume()` 431–446 会清 pause、set resume，线程醒来清 pause 重试。若此时 cancel：`cancel()` 置 stop+resume，`_resume.wait()` 返回，`_stop` 检查后返回 None，pass 块 break，走 stop 分支清理。

### 5) 失败分支 PASS

- 1387 `if result == "pass":` 之前失败直接走 `_clean_marker`、检查 pause/max_cycles，不调用任何预取；下一轮循环顶 `_prefetched_pair` 为 None → `_pick_retry()` 返回同一 SN（`last_result != pass` 且 status ∈ used/reserved/...）。
- 测试 219–236 `test_fail_does_not_prefetch`：`prefetch`/`claim_pair`/`pregenerate` 未出现；`pick_retry` 有调用、`pick_next` 无调用。

### 6) 回归/测试 PASS

- 干净导出（`git archive 6bd2119`）：`PYTHONPATH=. python3 -m pytest backend/tests/test_station_prefetch_order.py -q` → **5 passed**（135/167/188/219/238）；全量 `backend/tests` → **909 passed, 1 skipped**（4e0d2ee 基线 904 + 新增 5）。
- SE13 分支：238–254 `test_se13_prefetches_via_claim_first_sn` 通过；`_prefetch_next_pair` 的 `is_se13` 走 `_claim_first_sn`、mac=None；1391 判定允许 `not next_mac` when SE13；`pregenerate_oem` 对 SE13 只查 SN（952+）。
- 正常创建仍走 `create()`（1579）：1752/1766 首轮 claim、1789 `pregenerate_oem()`、1790 `start()`，未受影响。

## 三、风险清单

| 编号 | 级别 | 风险 | 证据/说明 | 建议 |
|------|------|------|-----------|------|
| R1 | **中** | **超时暂停后点「恢复」不复查旧板是否已断电/换板**：`_wait_for_board_power_off` 超时→暂停；`resume()` 只清 pause/set resume；线程从 `_wait_if_paused()` 返回后直接到循环顶 1174 用 `_prefetched_pair` → 1202 `fm.start` 开第二轮，不再检查 SSH 断开/板身份。若操作员未换板直接点恢复，会用新 SN 开测旧板（auto_tftp 模式下随后 1217 `_clear_atft_for_flash(ip)` 清旧板 ATFT 标记并等重启刷机；若旧板被重启会被烧入新 OEM=新 SN；手动 u-boot 模式会在 `_ensure_oem_sn` 比对失败）。另：实测模拟 `poweroff=False` + 恢复，出现第二次 `fm_start(SN1)`（未断电也开测）。 | 1421–1433、431–446、1174–1202；测试 188–217 只覆盖暂停不恢复 | 恢复时（`resume()` 或 `_wait_if_paused` 返回后）复查 `_wait_for_board_power_off`/板身份；至少在恢复前强制再等一次 SSH 断开/换板确认 |
| R2 | **中** | **同板重启/瞬时 SSH 断开会被当作“旧板已断电换板”**：`_wait_for_board_power_off` 只判断 `not _ssh_ok(ip)`（单次 SSH 失败即 True），`6bd2119` 无 heartbeat/identity/device_sn 校验（`git ls-tree 6bd2119` 无 `dut_heartbeat`；grep 无 `device_sn/identity/heartbeat` 相关换板判定）；旧板 reboot 或网络抖动即放行下一轮，新 SN 在新一轮被烧到同一块板/或用新 SN 测旧板（同板重启 device_sn 不变场景当前无法识别）。task 要求 7 中“heartbeat/identity 还没交付”现已确认：6bd2119 不含该能力（worktree 未提交 WIP 才有 `dut_heartbeat.py`，非本 commit）。 | 642–655、545–549；`git ls-tree 6bd2119` 无 heartbeat | 待 heartbeat/identity 交付后接入换板判定；在此之前现场需人工确认换板并在暂停后确认新板 |
| R3 | 低 | **`mark_defective` 在预取后用错号**：预取后 `current_sn_id/current_mac_id` 已被 1399–1400 改为预取下一号（未测）；若此时调 `POST /loop/tasks/{id}/failure-action {action:"defective"}`，`mark_defective`（470–486）会把**预取下一号**标 defective，而非旧板/刚测过的号。UI「不良品」按钮仅 `status=='failed' && oem_burned` 时显示（预取后状态 running/paused，正常不显示），但 API 直调可触发。 | 470–486、1399–1400；临时库实测：预取 SN2 后 mark_defective → SN2=defective、SN1=used | 预取后 `mark_defective` 需明确目标（保留旧轮 SN id 或拒绝在 waiting_power_off 调用） |
| R4 | 低 | `_prefetched_pair` 在 `except Exception`（1443–1453）未清空；若异常发生在预取成功后、进入下一轮前，内存仍持有预取对；`_release_claims` 仅在 stop 时调用。且 `resume()`/`_recover` 时 `_prefetched_pair` 丢失但 `current_*` 指向预取号+`last_result=""`，靠 `_pick_retry` 复用（实测可行）。 | 1443–1453、573–602、1885–1915 | 异常分支清 `_prefetched_pair` 并明确是否释放（未烧按取消语义回 unused） |
| R5 | 低 | **预取后旧板迟迟不换，号被长期占用**：预取即把下一组 SN/MAC 标 used（`_claim_first_pair`）；超时暂停后若一直不操作，号保持 used 且任务状态 paused（`_recover` 不恢复 paused），直到 cancel/delete 才回 unused。旧通过 SN 同样保持 used。 | 831–910、1421–1433；临时库实测 cancel/delete 前 SN2 持续 used | 现场需及时换板/取消；或超时暂停时提供“释放预取号”选项/提示占用数 |
| R6 | 低 | `_wait_for_board_power_off` 轮询间隔 3s、超时默认 600s；等待期间不检查 pause（点暂停不会中断等待，只有 stop 会） | 642–655 | 可接受，仅记录 |
| R7 | 低（既有） | 预取/生成 OEM 阶段覆盖 `oem_<IP>.bin` / TFTP root 的下一号 OEM 文件（写本地），若旧板在等待断电期间被误重启且 auto_tftp 使能，可能拉取下一号 OEM（与 R2 同根）；等待期间 `_clear_atft_for_flash` 尚未清旧板 ATFT（在下一轮 1217 才清），旧板已刷过的 ATFT 标记会阻止自动 TFTP。 | 1011–1031、1217 | 随 R2 一起由 heartbeat/identity 收口 |

## 四、只读边界声明

- 未改任何业务代码、未部署、未 push、未重启、未碰板卡/IDH；worktree 未改动（验收期间检测到其他流程的未提交改动，未触碰）；
- 行为/DB 验证使用临时 `Config.DATA_DIR/CFG_DIR`（`/media/.../prefetch_verify*`，已删除）和 `git archive 6bd2119` 干净副本（`/media/.../sm13_6bd_clean*`，已删除）；pytest 使用夹具隔离；
- 过程中有一次 `git archive | tar -x -C /tmp/` 误落到 `/tmp` 根目录（24 个顶层条目，ctime 16:25–16:26），已按 ctime 精确清理本次创建的条目并确认无旧文件被删。
