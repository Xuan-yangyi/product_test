# 返工 B1 修复独立复核证据（2026-12-28）

- 负责：代码测试员
- 复核对象：本地 commit `37c1c2e`（`fix(rework): 修复 B1 旧号遮蔽与跨单串单，收紧返工判定与 fill_history 兜底`），父提交 `4c915f2`；当前 HEAD `ac5ccc5` 已包含该提交
- 复核方式：独立只读复核（导出 `37c1c2e` 干净树到 `/tmp` 临时目录，使用 `/tmp` 临时数据目录；未部署、未碰真板、未改现场、未 push）
- 结论：**PASS**。3 个复现用例全绿，5 套 rework 单测 132 passed / 0 xfailed，全量 backend 816 passed / 1 skipped；7 项新增回归测试齐全；E1–E7 边界通过；代码审阅无阻塞项。

---

## 1. 提交范围

`git show --stat 37c1c2e`：

| 文件 | 变更 |
|---|---|
| `backend/services/idh_service.py` | +107 / −33（`_rework_lookup`、`get_work_order_detail`、新增 `_is_rework_order`、`_save_fill_history`） |
| `backend/tests/test_rework_core.py` | +121（7 个 B1 回归测试） |

仅动上述两个文件；无其它业务代码、无配置、无部署产物混入。

---

## 2. 3 个复现用例（修复前红 / `37c1c2e` 绿）

临时复现脚本：`/tmp/review_probe/repro3.py`（`/tmp` 为临时目录；可复跑要点见第 7 节）。

| # | 场景 | 输入 | 期望 | 修复前 | `37c1c2e` 实际 | 结果 |
|---|---|---|---|---|---|---|
| C1 | 旧号遮蔽（interface） | 生产单 `PROD_CODE` 写入旧号 `DEV_A` 的 stopped 记录 `prod-0200`；返工单 `AATEKHP8RW2`（SE13 reburn）写入新号 `NEW_DEV_A` 的记录 `rw2-reburn-0220`（`params.ref_sn=DEV_A`） | 详情 `items[0].interface.test_id == "rw2-reburn-0220"`（取新号 reburn 结果，不被旧号生产记录遮蔽） | 旧号记录 `prod-0200` 原优先命中（旧号遮蔽） | `rw2-reburn-0220` | PASS |
| C2 | 跨单串单（RW1 keep vs RW2 reburn） | RW1（`AATEKHP8RW1`，keep）写 `rw1-keep-0200`（旧号 `DEV_A`）；RW2（`AATEKHP8RW2`，reburn）写 `rw2-reburn-0220`（新号 `NEW_DEV_A`，`ref_sn=DEV_A`）；同旧号同历史 | RW2 详情取 `rw2-reburn-0220`，RW1 详情取 `rw1-keep-0200`，互不串单 | RW2 串到 RW1 的 keep 记录 | `("rw2-reburn-0220", "rw1-keep-0200")` | PASS |
| C3 | 旧号老化记录遮蔽（aging） | 旧号 `DEV_A` 在生产码 `AATEKHP8` 有 `se13_aging_test` 记录 `aging-old-0200`；RW2 reburn 新号 `NEW_DEV_A` 有 `aging-reburn-0220`（`params.ref_sn=DEV_A`） | 详情 `items[0].aging.test_id == "aging-reburn-0220"` | 旧号老化记录遮蔽新号结果 | `aging-reburn-0220` | PASS |

---

## 3. 测试计数

在 `37c1c2e` 干净树复跑（`python3 -m pytest`）：

| 套件 | 结果 |
|---|---|
| `backend/tests/test_rework_contract.py` | 47 passed |
| `backend/tests/test_rework_core.py` | 44 passed（含 B1 新增 7 项） |
| `backend/tests/test_rework_loop.py` | 23 passed |
| `backend/tests/test_rework_oem_set_sn.py` | 13 passed |
| `backend/tests/test_rework_config.py` | 5 passed |
| **5 套 rework 合计** | **132 passed, 0 xfailed** |
| **全量 `backend/tests`** | **816 passed, 1 skipped** |

---

## 4. 7 项新增回归测试（`backend/tests/test_rework_core.py`）

| # | 用例 | 行号 | 覆盖点 |
|---|---|---|---|
| 1 | `test_reburn_detail_prefers_reburn_record_when_old_device_has_history` | 702 | 旧号有生产历史时，reburn 单显示本次 reburn 新号 interface 结果（旧号遮蔽修复） |
| 2 | `test_rw2_reburn_detail_does_not_show_rw1_keep_record` | 718 | RW1 keep 与 RW2 reburn 同旧号，RW2 不串到 RW1 记录（跨单串单修复） |
| 3 | `test_reburn_aging_detail_prefers_new_device_record` | 739 | aging 同样取新号结果，不被旧号老化历史遮蔽 |
| 4 | `test_reburn_detail_sm13_old_device_has_history` | 755 | SM13 reburn：旧号 SN0 已有生产记录时显示新号结果 |
| 5 | `test_reburn_old_test_key_fallback_is_scoped_to_order` | 771 | 返工单无新号记录时，旧号回退仅认 `test_code=本单`，不串生产/其它返工单；本单旧号记录仍可回退 |
| 6 | `test_production_identity_key_does_not_enable_rework_fallback` | 786 | 生产单即使带 `identity_key` 字段也不启用返工回退（仅 `order_type=='rework'`） |
| 7 | `test_save_fill_history_production_keeps_original_sn` | 802 | `_save_fill_history` 对生产单保持原 sn 口径（`sn=""` 不兜底 `ref_sn/device_sn`） |

独立复跑这 7 项：`7 passed, 37 deselected`（`-k` 指定上述 7 个用例名）。

---

## 5. E1–E7 边界复核

临时脚本：`/tmp/review_probe/probe_edge.py`（只读，临时数据目录，未碰真板/现场）。

| # | 边界场景 | 期望 | 实际 | 结果 |
|---|---|---|---|---|
| E1 | 生产单 item 带 `identity_key`/`claim_identity`，另有记录 `serial=OTHER-DEV, params.ref_sn=DEV_A` | 不启用返工回退，`interface is None` | `None` | PASS |
| E2 | 生产单 `fill_results` 传 `sn=""`, `ref_sn=DEV_A` | `idh_fill_history.sn` 保持 `""`（不兜底） | `''` | PASS |
| E3 | 返工 reburn 单无新号记录；旧号 `DEV_A` 记录挂在其它 `test_code=PROD_CODE` 名下 | 旧号回退限定本单，`interface is None` | `None` | PASS |
| E4 | 返工 reburn 单；`idh_fill_history` 空 sn 记录（`result_json` 含 `device_sn/ref_sn`）挂在其它 `test_code=OTHERCODE` 名下 | 不跨单命中，`interface is None` | `None` | PASS |
| E5 | 返工 reburn 单；`idh_fill_history` 本单 `test_code` 下有 `sn=旧号` 记录 | 本单旧号回退仍命中，`source=idh_fill` | `idh_fill` | PASS |
| E6 | SM13 reburn：旧号 SN0 在生产码有记录；新号 `NEW_DEV_SM_A` 在本单码有记录（`params.ref_sn=SN0`） | 显示新号 `sm13-new` | `sm13-new` | PASS |
| E7 | 返工单记录 `params="{bad"`（非合法 JSON） | 不崩溃（`CASE WHEN json_valid(params)` 保护），`interface is None` | `None` | PASS |

`ALL EDGE OK`。

---

## 6. 代码审阅结论

1. **`test_code` 限定**：`_rework_lookup` 的 `web_test_records` 与 `idh_fill_history` 查询全部带 `test_code=?`（绑定 `code`），候选键（`new_device_sn/claim_identity/identity_key`）与 `params.ref_sn`/`result_json.device_sn|ref_sn` 先在 `test_code=code` 内查；旧号 `test_key` 回退同为 `test_code=? AND serial_number=?` / `test_code=? AND sn=?`，杜绝跨单串单；`new_keys` 排除 `test_key` 避免旧号混进候选键优先查询。
2. **生产单零影响**：`get_work_order_detail` 中 `rework` 收紧为仅 `str(data.get("order_type") or "").strip().lower() == "rework"`；非返工单走原 `serial_number=?` 查询（interface/aging 均原逻辑）。`_save_fill_history` 通过 `_is_rework_order`（查 `idh_work_orders` 快照，查不到/异常返回 `False`）决定是否启用 sn 兜底，生产单保持原 `item.get("sn", "")` 口径。
3. **SQL 绑定**：所有查询参数均使用 `?` 占位符绑定（`marks`/`new_marks` 动态占位符数量与参数列表对齐），无字符串拼接用户输入。
4. **`json_valid` 保护**：`params`/`result_json` 提取均包 `CASE WHEN json_valid(...) THEN json_extract(...) END`，非法 JSON 不抛错（E7 验证）。
5. **性能**：新增回退查询仅在返工单、且候选键首查未命中时执行；主查询按 `test_code` + 候选键集合 + `ORDER BY id DESC LIMIT 1`，与原查询形态一致，无额外全表扫描或循环查询。
6. **测试覆盖**：7 个新增回归测试与 3 个复现脚本一一对应，覆盖旧号遮蔽（interface/aging/SM13）、跨单（RW1/RW2）、旧号回退限定、生产单 `identity_key` 不触发、生产单 fill_history sn 口径。

---

## 7. 可复跑命令与脚本路径说明

> 说明：复核时的干净树副本与探针脚本均放在 `/tmp`（临时目录，可能被清理，不作为交付物）。以下给出复跑要点。

1) 在 `37c1c2e` 干净树上复跑（不要在当前工作区带未提交改动直接跑）：

```bash
rm -rf /tmp/b1_verify_tree && mkdir -p /tmp/b1_verify_tree
git archive 37c1c2e | tar -x -C /tmp/b1_verify_tree
cd /tmp/b1_verify_tree
python3 -m pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py \
  backend/tests/test_rework_loop.py backend/tests/test_rework_oem_set_sn.py \
  backend/tests/test_rework_config.py -q          # 期望 132 passed, 0 xfailed
python3 -m pytest backend/tests -q                 # 期望 816 passed, 1 skipped
```

2) 复现脚本要点（`/tmp/review_probe/repro3.py`、`/tmp/review_probe/probe_edge.py`）：
- 使用 `backend.tests.rework_fixtures`（`FakeIdh`、`cfg_for`、`production_payload`、`rework_se13_payload(reburn=...)`、`rework_sm13_payload` 等），把 `Config.DATA_DIR`/`Config.LOG_DIR` 指向 `tempfile.mkdtemp()` 临时目录，并 monkeypatch `idh_service._load` / `idh_service._request`，不连真 IDH/不碰板；
- 直接向临时 `results.db` 的 `web_test_records` 插入旧号/新号记录（字段：`test_id,test_type,serial_number,status,passed,failed,skipped,duration_seconds,created_at,finished_at,params,test_code`），或向 `idh_fill_history` 插入兜底记录，再调用 `idh_service.fetch_work_order` → `idh_service.get_work_order_detail` 断言 `items[0].interface/aging`；
- C1/C2/C3 分别断言：旧号生产记录不遮蔽 reburn 新号记录、RW1 keep 与 RW2 reburn 互不串单、aging 取新号记录；
- E1–E7 分别断言：生产单 `identity_key` 不回退、生产单 fill_history sn 保持空、跨 `test_code` 旧号记录/fill_history 不命中、本单旧号 fill_history 仍命中、SM13 reburn 旧号历史不被遮蔽、非法 `params` JSON 不崩溃。

3) 7 项新增回归单独复跑：

```bash
cd /tmp/b1_verify_tree
python3 -m pytest backend/tests/test_rework_core.py -q -k \
  'reburn_detail_prefers_reburn_record_when_old_device_has_history or rw2_reburn_detail_does_not_show_rw1_keep_record or reburn_aging_detail_prefers_new_device_record or reburn_detail_sm13_old_device_has_history or reburn_old_test_key_fallback_is_scoped_to_order or production_identity_key_does_not_enable_rework_fallback or save_fill_history_production_keeps_original_sn'
# 期望 7 passed, 37 deselected
```

---

## 8. 约束确认

- 本次仅新增本证据文档（本地 commit，仅 docs），不部署、不碰板、不改配置、不 push。
- 复核前后未在生产/真板环境执行任何写操作。
