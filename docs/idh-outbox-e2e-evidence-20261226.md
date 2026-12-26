# P1-4 IDH outbox 端到端用例与实测证据（2026-12-26）

> 自动化用例：`backend/tests/test_idh_outbox_e2e.py`（9 个，含本地 HTTP stub，无外网依赖）。
> 下方「实测」用 product_test 真实 `idh_service` 代码直连本地 IDH（`http://127.0.0.1:8000`，
> 测试工单 `HQSN20261223001-ZB` / `VTEST234`，100 个 SN）；测完已清理 IDH 侧记录与文件。

## 1. 自动化用例（`pytest backend/tests/test_idh_outbox_e2e.py`）

| 用例矩阵 | 测试函数 | 覆盖点 |
|---|---|---|
| C-07 断网恢复回填 | `test_c07_offline_then_recover_flush` | 指向无监听端口 → `auto_fill_on_complete` 入 outbox pending → 恢复 `flush_outbox` 补发 sent |
| C-09 超 500MB 降级 | `test_c09_oversized_archive_fallback_partial` / `test_c09_fallback_still_over_limit_skips_without_outbox` | 打包超 `idh_file_max_mb` → 精简包 + `archive_state=partial` 上传；精简包仍超 → `file_skipped_size`、不写 outbox 不重试 |
| C-10 同 test_id 重复上报 | `test_c10_same_test_id_dedupe` | 同 test_id 结果重复上报 → IDH 幂等 `deduped`，记录仅 1 条；老化历史同 test_id 重复上传同 history_id |
| E-06 不可达/429/500/超时 | `test_e06_429_deferred_then_recover` / `test_e06_500_backoff_no_dead_then_recover` / `test_e06_timeout_backoff_then_recover` | 429 延后不累计 attempts、冷却期仍延后、冷却后 sent；500 attempts 递增+pending，不阻塞主流程，`dead=0`；超时入队，恢复后 sent |
| P1-3 blocked 处理 | `test_p1_3_discard_blocked_only` / `test_p1_3_blocked_then_unbind_force_retry_still_works` | 丢弃 blocked/dead/superseded（`discarded` 终态，不删除）；pending 批量丢弃被拒（须显式 ids）；解绑后 force 补传 blocked→sent |

全量回归（product_test workspace，2026-12-26 03:46）：`438 passed, 1 skipped`。

## 2. 本地 IDH 实测（真实 HTTP + 真实 PostgreSQL）

### C-07 断网恢复 + C-10 dedupe

- 指向不可达端口 `127.0.0.1:1` 调 `auto_fill_on_complete` → 返回 `None`（不抛错），
  outbox `pending=1, attempts=0, last_error=无法连接 IDH 平台：[Errno 111] Connection refused`。
- 切回 `http://127.0.0.1:8000`，到期后 `flush_outbox(force=False)` → `sent=1`；
  IDH `wo_sn_test_record` 出现 1 条 `test_id=e2e-c07-dedupe-20261226`。
- 再次 `fill_results` 同 test_id → IDH 仍只有 1 条（`deduped` 幂等）。

### C-10 直连重复上报

```
POST /public/test/VTEST234/sn 同 test_id 两次:
第 1 次 → {"code":0,"data":{"updated":1,"deduped":0,...}}
第 2 次 → {"code":0,"data":{"updated":1,"deduped":1,...}}
IDH 侧 wo_sn_test_record 计数 = 1
```

### C-09 超限降级（按比例缩小阈值 0.5MB/0.05MB 模拟 500MB 护栏）

| 场景 | 结果 |
|---|---|
| A：full zip 2MB > 0.5MB 上限 | `ok=True, fallback=True`；IDH 老化历史 `archive_state=partial`、`full_url` 已写入、`full_size>0`；本地 `idh_sync_status=file_summary_fallback`；outbox 为空 |
| B：精简包 0.4MB 仍 > 0.05MB | `ok=False, skipped=True, reason=file_skipped_size`；IDH 只有元数据（`archive_state=partial`、无 URL）；本地 `idh_sync_status=file_skipped_size`；`aging_idh_outbox.json` 为空（不重试） |

### E-06 429 / 500 / 超时（本地 stub）

```
[429] auto_fill → pending attempts=0；flush → deferred=1 attempts=0 next_retry_at 后延
      （冷却期内再 flush 仍 deferred；冷却结束后 sent，attempts 不因 429 累加）
[500] auto_fill 0.00s 返回 None（不阻塞主流程）；flush×2 → attempts=1,2 pending dead=0
[timeout] timeout=1s，stub 睡 2s → auto_fill 1.00s 返回 None，last_error=timed out；
          flush → failed=1 attempts=1 pending dead=0
[恢复] 切回真实 IDH flush → sent=2；最终 pending=0 sent=3 dead=0 blocked=0
```

## 3. 复现

```bash
cd /media/cvitek2/martin.xuan/edge_sdk/product_test/product_test
python3 -m pytest backend/tests/test_idh_outbox_e2e.py -q
```

**未覆盖/待现场**：真实 512MB 归档上限与 nginx 520m 的端到端实测（需要真实 full 老化包，
见 `P0-6`）；本次用配置阈值按比例验证了同一代码路径。测试数据已从本地 IDH 清空
（`wo_sn_test_record=0`、`wo_sn_aging_history=0`、uploads 已清）。

## 4. 工单上下文真实回填（2026-12-26 04:05，SE9 → 本地 IDH 192.168.1.5）

- 测试：`7254f8e4-d9a`，se13_aging_test，`params={aging_time:60, chip_model:cv84x6, test_code:AX4C35AZ, wo_no:HQSN20261225001-ZB}`，SN `HQDZTE0BFABBE0000`（工单内）；04:04:59 完成。
- SE9：`completed`，passed=8/8，skipped=0，ai_level=INCONCLUSIVE，archive_state=complete，temp_samples=26，max/avg=42.7/42.1℃，module_summary={VPU_DECODER:14, TPU:1, VPU_ENCODER:1}，idh_sync_status=ok，idh_log_url=`/uploads/aging_history/AX4C35AZ/HQDZTE0BFABBE0000/7254f8e4-d9a/summary.zip`。
- IDH：`wo_sn_aging_history` +1（history_id `c5695f95-…`，result=risk，ai_level=INCONCLUSIVE，archive_state=complete，summary_size=5207，summary.zip 经 nginx 下载 200）；`wo_sn_test_record` +1（aging completed passed=true，result 含 status/ai_level/archive_state/skipped=0）。
- dedupe：同 test_id 重发 `/aging` → `deduped=1`；重发 `/aging/history` → 同 history_id 原地更新，计数不变。
- **时序观察（product_test 侧待修）**：
  1. 归档/上传在 `monitor_aging` 步骤内（终态落库前）触发，首次 POST `/aging/history` 的 `status=running`、`module_summary={}`、`ai_summary` 为运行态 222 字（“测试仍在运行…”）；约 2s 后 `/aging` 才是 completed。建议上传延后到终态 `save_test_result` 之后。
  2. `summary.zip` 内 `meta.json` 的 `device_sn`/`sn` 为空（归档 task 未带 serial_number/device_sn）。
  3. 该行已由同 test_id 补发正确元数据修正（status=completed、ai_summary 198 字、started/finished、module_summary 3 项），history_id 不变。

## 5. 2.2.8 后复测：首次自动 POST 即终态（2026-12-26 04:45–04:57，SE9 2.2.8→2.2.9）

- 测试：`36cd8d5f-594`，se13_aging_test 60s，`params={aging_time:60, chip_model:cv84x6, test_code:AX4C35AZ, wo_no:HQSN20261225001-ZB, device_sn:HQDZTE0BFABBE0000, source:manual}`，device_ip 192.168.1.9；04:45:01 创建/启动，04:52:58.388 完成。
- **时序修复验证（`_wait_terminal_status`）**：IDH 后端日志仅在 04:57:30 CST 一次 `POST /public/test/HQSN20261225001-ZB/AX4C35AZ/aging`（200），随即 `/aging/history`（200）与 `/aging/history/{id}/file`（200）；**无** running/空 module_summary 的先导 POST，首次 POST 即终态。
- IDH `wo_sn_aging_history`：`c6a824eb-b470-4ecb-ac81-3d8251eaa461`，status=completed，result=risk，ai_level=INCONCLUSIVE，archive_state=complete，module_summary={VPU_DECODER:13, TPU:1, VPU_ENCODER:1}，max/avg=42.3/41.3，summary_size=5190，fail_items=[]，ai_summary 为 60s 冒烟风险提示。
- 文件：`/app/uploads/aging_history/AX4C35AZ/HQDZTE0BFABBE0000/36cd8d5f-594/summary.zip`（5190B，meta.json status=completed，test_code/wo_no/device_sn 齐全，sn 仍为空）。
- IDH `wo_sn_test_record`：`40707f06-4ddc-4a6a-8863-c6750a69453a`，test_type=aging，passed=true；result 含 test_id=36cd8d5f-594/status=completed/archive_state=complete/ai_level=INCONCLUSIVE；同 test_id 仅 1 条（无重复）。
- SE9：status=completed，archive_state=complete，ai_level=INCONCLUSIVE，skipped=0，stop_reason 空，idh_sync_status=ok，idh_log_url 指向 summary.zip；本次无 outbox 行（auto_fill 直发成功）。
- outbox discard 路由实测：no-match blocked → 200 `{discarded:0}`；status=bogus → 400；status=pending 无 ids → 400；GET /outbox 含 `discarded` 计数（当前 0）。
- 保留的 IDH 证据（未清理）：`7254f8e4-d9a`、`fc315ed1-416`、`36cd8d5f-594` 共 3 条 aging history。
