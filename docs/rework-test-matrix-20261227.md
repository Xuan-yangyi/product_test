# 返工单 P1 测试矩阵与缺陷模板（2026-12-27）

- 负责：代码测试员
- 依据：`docs/rework-order-development-20261227.md` 第 10 节 + PM 13:55 四项契约裁决 + PM 14:16 产测码口径（`^[0-9A-Z]{4,32}$`、可选 `rework_of_test_code`）+ IDH 最终示例（17:00，IDH 855bd03/857bd03：`items[].identity_key`/`items[].claim_identity`/顶层 `rework_of_test_code_source`）
- 约束：只本地测试/本地提交，不部署、不动现场、不碰 SE9/SE13/SM13；真板用例只列清单不执行（Round 1–3 为 PM 执行，测试员只读验收）
- 状态：第 1 批 `492e4f7`（后端）+ `8a91e08`（边界）；第 2 批 `549b2d4` + `91050a9`；第 3 批 `e9f2f32`（production 400 guard）+ `89f4309` + `6745cc9`（`scripts/oem_clear.py set-device-sn`）+ `041ea4a`（boot1 patch 接线/claim_key）+ `3c12ac9` + `271d732` + `729d2fe`（relabel 置位/提示）+ `ff9c9a9`（版本预检）+ `1157f4a`（主机侧串行锁）+ `493b7df`（DEVICE_SN 最长 17 字节）+ `62b9847`（reburn 自动回填放行 + root 主机锁）+ `58af56b`（主机锁按 uid 隔离可降级 + 平台侧 new_device_sn ≤17 校验）+ `9f5c86b`（Q-01：relabel 仅 SE13 置位）+ `4ba272e`（interface_loop.API_BASE 支持 PT_API_BASE）+ `5befd22`（claim_identity 对齐 IDH 最终示例，C-26 去 xfail 转 green）+ `ac31d2c`（SM13 返工回填 sn 用设备回读 SN0）+ `8b9a322`（identity_item 缺失时从工单快照取 SN0 兜底）+ `822cfe6`（D-REWORK-05/06/07：跨单冲突映射、keep 回填守卫、supersede 键）+ `2c1d097`（跨返工单链式冲突改用身份别名集合、`claim_key` 随接口循环 params 透传并参与回填归属）+ `e593002`（`rework.enabled` 发布开关，默认关闭）+ Qt `0f7de8d`/`42b0b6f`/`f11d76c`/`5a28f83`/`309e553`。
  契约/单测：`test_rework_contract.py` 47 passed + `test_rework_core.py` 30 + `test_rework_loop.py` 23 + `test_rework_oem_set_sn.py` 13 + `test_rework_config.py` 5 → **118 passed, 0 xfailed**（7.9/7.10/7.11/7.12/7.13）；**I-09 真机联调 PASS**（IDH P1 已部署并完成真 IDH 联调与清理，见第 4 节 I-09 与 7.14）；**I-05 隔离实例 API 409 PASS**（见第 4 节 I-05 与 7.15）。
  上板调试：Round 1 PASS（SM13 `set-device-sn` patch→回读→restore）；Round 2 PASS（SM13 keep+no_flash，task `ba054f3fbb2c`）；Round 3 初跑功能通过、回填待复验（task `0c3865e46060`：boot1 0038→9038、SN0/MAC 不变、1/1 PASS、relabel=1 为修复前历史行为；D-REWORK-01/02 已修 `62b9847`，D-REWORK-03 已修 `4ba272e`）；**Round 3 复验 PASS（隔离实例 8098 + `PT_API_BASE` + mock 18097）**：SM13 keep 与 reburn 均 1/1、auto_fill 自动触发（reburn `device_sn=9038`、`ref_sn=0038`、`claim_key=9038`、`relabel_required=0`）；复验发现 reburn 回填 `sn` 误用新号 → 已修 `ac31d2c`（用设备回读 SN0）+ `8b9a322`（identity_item 缺失时快照兜底），**Round 3 真板复验（task `cdf11f44dfd4`）通过**：`sn=0038`、`device_sn=9038`、`ref_sn=0038`；**Round 4 PASS（SM13 flash 路径，2026-12-27 19:14–19:20 SE9 时间）**：R4A keep+flash（task `603b0f0fe8f4` / 复跑 `ce7fad86db57`，run `e3d63473-ab5`/`e23772cc-7dc`）1/1、OEM bin `SN0/MAC` 空 + `DEVICE_SN=0038`、刷机后板端仍 0038、回填 `sn/device_sn/ref_sn=0038`、`relabel=0`；R4B reburn+flash（task `48cb42547ba8`，run `263509e4-5fb`）1/1、OEM bin `DEVICE_SN=9038` + `SN0/MAC` 空、刷机后板端 SN0=0038 / DEVICE_SN=9038 / MAC 不变、`claim_key=9038`、`relabel=0`、回填 `sn=0038`/`device_sn=9038`/`ref_sn=0038`；板子已从备份恢复 0038（raw 确认）；B-02/B-04 **PASS**；**R4C PASS（SE13 keep/reburn + no_flash，独立实例 8096/18096）**：B-01 SE13 keep task `0136927d619c`（回填 `device_sn=ref_sn=0200`、顶层无 `sn`、`relabel=0`、板端未写号）；B-03 SE13 reburn task `19aa0968c1e8`（`0200→0201`、SN0/MAC 不变、`relabel=1`、回填 `device_sn=0201`/`ref_sn=0200`、顶层无 `sn`，板子已恢复 0200）；B-01/B-03/B-02/B-04 全部 **PASS**。
  PM 16:11 裁决：I-10 由后端单测覆盖、I-01 核心由 `test_rework_loop.py` 覆盖（不再强制新建 `test_rework_integration.py`）；I-02 已 PASS（B-02 R4A）；I-05 已 PASS（隔离实例 8096/18096，见 7.15）；I-09 已 PASS（真 IDH，见 7.14）。

---

## 1. 测试资产与文件归属

| 文件 | 负责人 | 内容 | 当前状态 |
|---|---|---|---|
| `backend/tests/rework_fixtures.py` | 代码测试员维护（后端只读） | 唯一共享 fixture 模块：常量 + `FakeIdh` + `install_fake_idh` + `rework_pending_payload` | 已随 `492e4f7` 提交；按 IDH 官方示例（15:03）校准 ready/blocked_count/status/reason/replaced_by/allow_retest/product_model 带括号；本次按 IDH 最终示例（17:00）补 `items[].identity_key`/`items[].claim_identity` 与顶层 `rework_of_test_code_source="explicit"`（SE13 device-only / SM13 / reburn 三组） |
| `backend/tests/test_rework_contract.py` | 代码测试员 | 4 组 fixture 断言 + 归一化/认领/回填契约用例 + 官方示例字段断言 + C-21/C-22/C-23 + C-24/C-25/C-26 + C-27（Q-01 relabel）+ C-28（接口循环 reburn 完成自动调度回填）+ C-29（`PT_API_BASE`）+ C-30/C-31（SM13 reburn 回填 `sn` 快照兜底 / SE13 省略 sn 回归）+ C-32/C-33/C-34（D-REWORK-05/06/07） | **47 passed, 0 xfailed**（C-29 随 `4ba272e` 转 green；C-26 随 `5befd22` 去 xfail 转 green；C-32/33/34 随 `822cfe6` 去 xfail 转 green）；C-28 覆盖 `_start_test` 参数 → TestManager completed → `auto_fill_on_complete` → mock 回填（`sn=SN0`、`device_sn=新号`、`ref_sn=旧号`，`ac31d2c` 后断言）；C-30/C-31 覆盖 identity_item 缺失时快照兜底与 SE13 仍省略 `sn`（`8b9a322`） |
| `backend/tests/test_rework_integration.py` | 代码测试员 | 四组合 mock 集成、同工位并发 409、outbox 补发 | 按 PM 16:11 裁决不再强制新建：I-01 核心由 `test_rework_loop.py` 覆盖、I-10 由后端单测覆盖；I-02 已 PASS（B-02 R4A）、I-05 已 PASS（隔离实例 API 409，7.15） |
| `backend/tests/test_rework_loop.py` | 后端开发者 | 返工 loop 分支单测（no_flash、认领、策略透传、reburn 校验、production guard、boot1 patch、relabel、版本预检、claim_key、`rework.enabled` 关闭拒绝） | `549b2d4` + `e9f2f32` + 第 3 批接线 + `9f5c86b` + `2c1d097` + `e593002`，23 passed（7.12/7.13） |
| `backend/tests/test_rework_oem_set_sn.py` | 后端开发者 | `oem_clear.py set-device-sn` 单测（mock ssh，含主机锁 per-uid/0666/EACCES 降级/竞争超时） | `89f4309` + `493b7df` + `1157f4a` + `58af56b`，13 passed（7.6） |
| `backend/tests/test_rework_core.py` | 后端开发者 | 产测码/归一化/认领/回填/OEM 字段单测 + new_device_sn 17 字节边界 + 跨单链式冲突/claim_key 守卫 | `492e4f7` + `8a91e08` + `91050a9` + `58af56b` + `2c1d097`，30 passed（7.12） |
| `backend/tests/test_rework_config.py` | 后端开发者 | `rework.enabled` 发布开关（`cfg/rework_config.json` fail-closed）5 例 | `e593002`，5 passed（7.13） |
| `docs/rework-test-matrix-20261227.md` | 代码测试员 | 本文件 | 本次交付 |

共享 fixture API 冻结（不得自造不存在的符号）：
`production_payload / rework_se13_payload / rework_sm13_payload / rework_pending_payload / fill_result_sample / FakeIdh / cfg_for / install_fake_idh`。

---

## 2. Fixture 矩阵（IDH 响应）

| # | Fixture | 来源函数 | 关键断言 | 对应用例 |
|---|---|---|---|---|
| F1 | production 旧单（无新字段） | `fx.production_payload(order_type=None)` | 无 `order_type/allow_retest/origin_wo_nos`；items 无 `new_device_sn`；8 位产测码；SE13 device-only 兼容 | `test_fixture_production_is_legacy_order_without_rework_fields` |
| F2 | rework / SE13 device-only（对齐 IDH 最终示例 17:00） | `fx.rework_se13_payload()` | `order_type=rework`、`allow_retest=true`、`sn_required=false`、`rework_of_test_code_source="explicit"`、`product_model="SE13(S64-A0-A3-10)"`、`origin_wo_no=null`、`ready=true`、`blocked_count=0`、`sn_total=sn_count=2`、`items[].sn=""`、`device_sn` 必填、`identity_key=device_sn`（sn 为空）、`claim_identity=identity_key`（keep）、`new_device_sn=""`、`status=ready`、`reason=null`、`replaced_by=null`、`allow_retest=true`、11 位无连字符产测码、`origin_wo_nos` 去重且 `inherited_from_wo_no` 在其中 | `test_fixture_rework_se13_is_device_only_sn0_absent`、`test_fixture_rework_se13_matches_official_idh_example`、C-24、C-25 |
| F3 | rework / SM13 SN0 | `fx.rework_sm13_payload()` | `order_type=rework`、`allow_retest=true`、`sn_required=true`、`rework_of_test_code_source="explicit"`、`items[].sn=SN0`、`items[].device_sn=""`（等板端回读）、`identity_key=sn=SN0`、`claim_identity=identity_key`（keep） | `test_fixture_rework_sm13_uses_sn0_and_device_sn_empty`、C-24、C-25 |
| F4 | rework / reburn | `fx.rework_se13_payload(reburn=True)`（SM13 reburn 同理填 `NEW_DEV_SM_*`） | 每行 `new_device_sn` 非空且 ≠ 旧 `device_sn`；旧 `device_sn` 保留追溯；`source_wo_no` 非空；`identity_policy=reburn`、`action=reburn`、`replaced_by=new_device_sn`、`identity_key` 仍为旧号（SE13=device_sn；SM13=sn）、`claim_identity=new_device_sn` | `test_fixture_rework_reburn_carries_new_device_sn`、`test_fixture_rework_reburn_sets_identity_policy_and_replaced_by`、C-24、C-25 |
| F5 | 产测码长度/格式 | 常量 `fx.PROD_CODE/RW_CODE/RW_CODE_16` + 边界 4/32 位 | `^[0-9A-Z]{4,32}$` 下 4/8/11/16/32 位均合法；4 组 fixture 必备字段形状一致 | `test_test_code_lengths_and_format`、`test_all_fixtures_share_consistent_shapes` |
| F6 | rework / 未下发 SN | `fx.rework_pending_payload()` | HTTP 200：`ready=false`、`reason=rework_sn_not_assigned`、`sn_total=0`、`sn_count=0`、`items=[]`、`sn_list=[]` | `test_fixture_rework_pending_sn_not_assigned` |

---

## 3. 契约用例矩阵（`test_rework_contract.py`，依赖后端第 1 批）

| # | 分组 | 用例 | 输入 / mock | 预期 | 后端落点 |
|---|---|---|---|---|---|
| C-01 | 产测码 | `test_normalize_test_code_boundaries_4_8_11_16_32` | 边界值 4/8/11/16/32 位 + `" aatekhp8rw1 "` / `AATEKHP8-RW1` | 归一化转大写去空白/连字符后按 `^[0-9A-Z]{4,32}$` 接受（PM 14:16） | `idh_service.normalize_test_code` |
| C-02 | 产测码 | `test_normalize_test_code_rejects_out_of_range_and_bad_chars` | 3 位、33 位、带下划线/特殊字符 | `ValueError` | 同上 |
| C-03 | 归一化 | `test_normalize_legacy_production_defaults_order_type` | F1 旧单（缺省字段） | `order_type=production`、`allow_retest=false`、`origin_wo_nos=[]` | `_normalize_order_data` |
| C-04 | 归一化 | `test_normalize_rework_se13_device_only` | F2 | 透传 `order_type/allow_retest/origin_wo_nos/inherited_from_wo_no/rework_of_test_code/sn_required`；item 保留 `source_wo_no/source_status/new_device_sn`，`sn_from_device=true`、`test_key=device_sn` | `_normalize_order_data` / `_canonical_items` |
| C-05 | 归一化 | `test_normalize_rework_sm13_uses_sn0` | F3 | `sn=SN0`、`sn_from_device=false`、`test_key=SN0` | 同上 |
| C-06 | 归一化 | `test_normalize_rework_reburn_keeps_new_device_sn` | F4 | 每行 `new_device_sn` 保留 | 同上 |
| C-06b | 归一化 | `test_normalize_rework_of_test_code_present_passthrough` / `_absent_ignored` / `test_rework_of_test_code_not_used_in_claim` | 可选 `rework_of_test_code`：存在透传、缺失忽略、不参与认领 | 透传展示；不改变返工认领键 | 同上 |
| C-07 | 认领 | `test_claim_rework_se13_by_device_sn` | F2，SE13，DEV_A | `(True, ...)`；claim 状态 `in_progress`；键=DEVICE_SN | `claim_rework_item` |
| C-08 | 认领 | `test_claim_rework_se13_passed_allows_retest` | 先 passed，再 `allow_retest=True` 新 task | 允许重测，新 task claim `in_progress` | 同上 |
| C-09 | 认领 | `test_claim_rework_rejects_in_use_and_defective` | 旧 task in_progress / defective | `in_use` / `defective` 拒绝 | 同上 |
| C-10 | 认领 | `test_claim_rework_rejects_sn_not_in_list` | 清单外 DEVICE_SN | `not_in_work_order` | 同上 |
| C-11 | 认领 | `test_claim_rework_sm13_by_sn0` | F3，`device_sn=""`，`sn0=SN0_A` | 按 SN0 命中，状态 `in_progress` | 同上 |
| C-12 | 认领 | `test_claim_rework_sm13_falls_back_to_device_sn` | F3 行带 `device_sn`，SN0 未知 | SN0 优先、DEVICE_SN 兜底命中 | 同上 |
| C-13 | 认领 | `test_claim_rework_cross_order_conflict_rejected` | 同一 DEV_A 已在另一返工单 claim | 跨单冲突拒绝（返回 False） | 同上 |
| C-14 | 回归 | `test_claim_production_still_rejects_passed_by_default` | 生产单 `claim_work_order_sn_value` 默认 `allow_retest=False` | passed 仍返回 `already_passed`（原生产流程不变） | `claim_work_order_sn_value` |
| C-15 | 回填 | `test_fill_rework_se13_omits_sn_keeps_device_and_ref_sn` | F2，`sn=""`、`device_sn=DEV_A`、`ref_sn=DEV_A` | 请求体 `results[0]` **无 `sn` 键**，带 `device_sn/ref_sn/passed`；`test_type=interface` | `fill_results` |
| C-16 | 回填 | `test_fill_rework_sm13_carries_sn_device_sn_ref_sn` | F3，`sn=SN0_A`、`device_sn=DEV_A`、`ref_sn=SN0_A` | 三项均带 | 同上 |
| C-17 | 回填 | `test_fill_device_only_not_dropped_when_sn_empty` | 仅 `device_sn/ref_sn`，无 `sn` | 不被“sn 为空就跳过”丢弃，仍发出 1 次请求 | 同上 |
| C-18 | 回填 | `test_fill_409_is_idempotent_success` | 本地 HTTP stub 返回 409 | 视为幂等成功：不抛异常，返回 `duplicate=true`、`updated=0` | `fill_results` + `_request` |
| C-19 | 回填 | `test_fill_400_raises_non_retryable_error` | 本地 HTTP stub 返回 400 | 抛异常（不重试，交 outbox/人工核对） | 同上 |
| C-20 | 创建校验 | `test_create_batch_reburn_missing_new_device_sn_rejected`（后端 `test_rework_loop.py`） | reburn 任一 item `new_device_sn` 为空 | 拒绝建任务（400，detail 含 `new_device_sn`），不落任务行 | `interface_loop_api.create_batch`（已实现，green，`549b2d4`） |
| C-21 | 创建校验 | `test_c21_ready_false_rejects_task_creation_with_reason` | `rework_pending_payload()`（ready=false + reason） | `create_batch` 拒绝建任务（400/409，detail 含 `rework_sn_not_assigned`），不落任务行 | `interface_loop_api.create_batch`（已实现，green，`fd01e41`） |
| C-22 | 回填幂等 | `test_c22_fill_200_deduped_is_success` | 本地 HTTP stub 200 + `{updated:0, deduped:1}` | 视为成功不抛异常，返回含 `deduped=1`、`updated=0` | `fill_results`（已实现，green，`fd01e41`） |
| C-23 | 归一化 | `test_c23_product_model_with_parentheses_still_se13` | `product_model="SE13(S64-A0-A3-10)"` | `_order_is_se13` 子串匹配为 True；仍按 device-only 归一化（sn=""、sn_from_device=true、test_key=device_sn） | `_order_is_se13` / `_canonical_items` |
| C-24 | IDH 最终示例 | `test_c24_identity_key_prefers_device_sn` | F2/F3/F4 + SM13 reburn；断言 `rework_of_test_code_source=="explicit"` | `identity_key = device_sn 优先，否则 sn`：SE13 `sn=""` → `identity_key=device_sn`（旧号）；SM13 `device_sn=""` → `identity_key=sn`（SN0） | fixture 对齐 IDH 855bd03/857bd03 |
| C-25 | IDH 最终示例 | `test_c25_claim_identity_reburn_new_sn_keep_identity_key` | F2/F3（keep）与 F4/SM13 reburn | reburn：`claim_identity == new_device_sn == replaced_by` 且 ≠ `identity_key`；keep：`claim_identity == identity_key` | 同上 |
| C-26 | 认领口径 | `test_c26_claim_key_uses_claim_identity` | SM13 reburn（板端 SN0=SN0_A）/ SE13 reburn（板端 DEVICE_SN=DEV_A）/ SM13 keep（各用独立产测码） | `_claim_item` 用 `identity_key` 匹配板子，但 `claim_key` 用 `claim_identity`（reburn=新号、keep=旧号），`ref_device_sn` 记录旧号；claim 表键为新号 | **已修复 `5befd22`**（green；去 xfail）；修复前 `--runxfail` 实测断言红 `claim_key=旧号 != 新号`（非 TypeError） |
| C-27 | relabel 口径（Q-01） | `test_c27_relabel_required_only_se13_reburn` | SE13 reburn / SM13 reburn / SE13 keep / SM13 keep 调 `_mark_relabel_required` | 仅 SE13 reburn 置 `relabel_required=1` 且 message 含“请重贴标签（新 DEVICE_SN=…）”；SM13 reburn（标签=SN0）与所有 keep 保持 0/未置位 | `interface_loop._mark_relabel_required`（已实现，green，`9f5c86b`；矩阵 Q-01 已关闭） |
| C-28 | 自动回填调度 | `test_c28_interface_loop_reburn_completion_schedules_auto_fill` | SM13 reburn；`_start_test` 下发 params → `TestManager.create_test` → `_on_status_change(completed)` → `auto_fill_on_complete` → FakeIdh | `_start_test` params 含 `source=interface_loop`、`serial_number=device_sn=新号`、`ref_sn=旧号`；交 `auto_fill_on_complete` 的 task `status=completed`、`params.source=interface_loop`、`serial_number=新号`、`params.ref_sn=旧号`；mock 收到 `POST .../sn`，`sn=设备回读 SN0`（`ac31d2c`）、`device_sn=新号`、`ref_sn=旧号`、`passed=true` | `interface_loop._start_test` + `test_manager._on_status_change` + `idh_service.auto_fill_on_complete`（green） |
| C-29 | 实例隔离 | `test_c29_interface_loop_api_base_honors_pt_api_base_env` | `PT_API_BASE=http://127.0.0.1:8098/api/v1` 子进程导入 `interface_loop` | `interface_loop.API_BASE` 读 `PT_API_BASE`（与 `flow_manager.py:64`/`ptm_client.py:194` 一致，缺省 8099）；隔离实例子测试打本实例，不再落到 8099 | **已修复 `4ba272e`**（green；去 xfail） |
| C-30 | 回填 `sn` 兜底（D-REWORK-04） | `test_c30_sm13_reburn_fill_sn_falls_back_to_snapshot_sn0` | SM13 reburn，`upload_device_identity` 返回 `item=None`（身份回传缺失），`serial_number=新号`、`params.ref_sn=SN0` | `auto_fill_on_complete` 从工单快照按 `new_device_sn/ref_sn` 匹配取 `sn=SN0_A`；回填 `sn=SN0_A`、`device_sn=NEW_DEV_SM_A`、`ref_sn=SN0_A`、`passed=true` | `idh_service.auto_fill_on_complete`（`8b9a322`；green） |
| C-31 | SE13 回填省略 `sn`（D-REWORK-04 回归） | `test_c31_se13_reburn_fill_omits_sn_even_when_identity_missing` | SE13 reburn，`upload_device_identity` 返回 `item=None`，`serial_number=新号`、`params.ref_sn=旧号` | 快照兜底取到的 `sn` 为 `""`，`fill_results` 仍省略 `sn` 键；只带 `device_sn=NEW_DEV_A`、`ref_sn=DEV_A`、`passed=true` | 同上（`8b9a322`；green） |
| C-32 | 跨返工单冲突（D-REWORK-05） | `test_c32_cross_rework_order_conflict_detected_after_reburn_claim` | A 单 SE13 reburn（`DEV_A→NEW_DEV_A`）claim 落库新号后，B 单同旧号 `DEV_A` 分别 keep / reburn（另一新号 `...0289`） | B 单两次 claim 均 `(False, "in_use")`，不能重复认领同一旧号 | `claim_rework_item`（**已修复 `822cfe6`**，去 xfail 转 green；修复前 `--runxfail` 实测 `(True,'claimed')` 断言真红） |
| C-33 | keep auto_fill 归属（D-REWORK-06） | `test_c33_keep_auto_fill_not_skipped_when_sn0_differs_from_device_sn` | SM13 keep 清单 `sn=SN0_A`、板端 `DEVICE_SN=HQDZTM0BFABBG0038`（≠SN0_A）；claim 命中后 `auto_fill_on_complete(task)` | 不跳过；回填 `sn=SN0_A`、`device_sn=...0038`、`ref_sn=SN0_A` | `auto_fill_on_complete` 归属 guard（**已修复 `822cfe6`**，去 xfail 转 green；修复前 `--runxfail` 实测返回 `None` 断言真红） |
| C-34 | outbox 键一致（D-REWORK-07） | `test_c34_direct_fill_supersedes_pending_outbox_with_same_sn_key` | SM13 reburn 先断网失败入 outbox（`sn=SN0_A, pending`），再恢复直连成功 | 直连成功后该行变 `superseded`，`flush_outbox` 不重复回填 | `auto_fill_on_complete` + `supersede_pending`（**已修复 `822cfe6`**，去 xfail 转 green；修复前 `--runxfail` 实测仍 `pending` 断言真红） |

---

## 4. 集成矩阵（范围按 PM 16:11 裁决调整）

任务创建参数：`order_type`、`identity_policy`（keep/reburn）、`flash_policy`（flash/no_flash）；同工位按 `station_ip` 409。

> PM 16:11 裁决：不再强制新建 `test_rework_integration.py`。I-01 核心行为由 `test_rework_loop.py` 覆盖、真正的端到端归 B-01 真板；I-10（production guard）由后端单测覆盖；I-02 已 PASS（B-02 R4A）；I-05 已 PASS（隔离实例 8096/18096，7.15）；I-09 已 PASS（真 IDH，7.14）。

| # | 组合 | 产品线 | 认领/身份 | 固件 | 预期行为（mock） | 关键校验点 | 状态 |
|---|---|---|---|---|---|---|---|
| I-01 | keep + no_flash | SE13 | `claim_rework_item` 按 DEVICE_SN 命中；**不写 OEM**；读板端 OEM 校验 DEVICE_SN 在清单 | 不重启、不起 reboot 驱动、不清 ATFT、不开 TFTP 刷机 | 直接进入测试（12 步） | claim 状态流转；`flash_policy=no_flash` 时 `_auto_flash()` 不触发；回填省略 `sn` | **由单测覆盖**（`test_rework_loop.py`：`test_auto_flash_false_when_no_flash`、`test_claim_item_rework_claims_by_board_device_sn`、`test_create_batch_dry_run_carries_rework_policies`；端到端归 B-01 真板） |
| I-02 | keep + flash | SM13 | 按 SN0 认领；OEM bin `SN0/MAC` 空、`DEVICE_SN=板上现号`（keep） | 清 ATFT → TFTP root 切 SM13 → 重启 → U-Boot 全量刷 | 刷机后 OEM 校验通过 → 测试（19 步） | OEM bin 解析：`SN=""`、`MAC0/MAC1` 零、`DEVICE_SN` 为原号；`relabel_required=0` | **真板 PASS（B-02 R4A，task `603b0f0fe8f4`/`ce7fad86db57`）**：OEM bin `SN0/MAC` 空 `DEVICE_SN=0038`、刷机成功、1/1、`relabel=0`、回填 `sn/device_sn/ref_sn=0038`；执行前提：平台不自动 reboot，需 reboot 驱动/人工触发 U-Boot TFTP |
| I-03 | reburn + no_flash | SE13（可牺牲板） | 目标 DEVICE_SN = `items[].new_device_sn`；走 `oem_clear.py set-device-sn` 改 boot1（备份→只改 0x20→回读校验→失败 restore） | 不刷机 | 测试键 = 新 DEVICE_SN；旧号保留追溯 | `relabel_required=1`（任务消息提示重贴标签）；回填 `device_sn=新号`、`ref_sn=清单旧号`；`source_wo_no` 透传 | **单测/接线 green + 真板 PASS**：`set-device-sn` 单测 13 例（`89f4309` + `493b7df` + `1157f4a` + `58af56b`）；loop 接线 + relabel 置位（`041ea4a` + `3c12ac9` + `271d732` + `729d2fe` + `9f5c86b`）；真板 SM13 reburn+no_flash 通过（B-03 Round 3 复验 task `cdf11f44dfd4`）+ SE13 reburn+no_flash 通过（B-03 R4C task `19aa0968c1e8`：SSH `burn_oem.sh` 只写 DEVICE_SN、不刷机，实例需备 `data/SE13_test_files`，`relabel=1`，回填 `device_sn=0201`/`ref_sn=0200`、顶层无 `sn`；见 6 节/7.9/7.12） |
| I-04 | reburn + flash | SM13 / SE13 | OEM bin `SN0/MAC` 空、`DEVICE_SN=new_device_sn` | 同 I-02 刷机路径 | 刷机后回读新号 → 测试 | OEM bin 解析 `DEVICE_SN==new_device_sn`；SE13 `relabel_required=1`；SM13 不重贴（Q-01 已裁决 `9f5c86b`：仅 SE13 置位） | **真板 PASS（SM13 B-04 R4B，task `48cb42547ba8`）**：OEM bin `DEVICE_SN=9038`、`SN0/MAC` 空、刷机后板端 SN0=0038/DEVICE_SN=9038/MAC 不变、`relabel=0`、回填 `sn=0038`/`device_sn=9038`/`ref_sn=0038`；SE13 `relabel=1` 由 B-03 SE13 task `19aa0968c1e8` 覆盖（no_flash，R4C）；Q-01 已关闭 |
| I-05 | 并发 409 | 任意 | 同 `station_ip` 已有 running/pausing/paused 任务时再建返工任务 | — | HTTP 409，detail 含占用任务 id 与状态；不替换在跑任务 | 复现现有 `test_station_occupied_guard.py` 路径；返工与生产任务互斥维度均为 `station_ip`（`station_no` 仅展示） | **PASS（隔离实例 8096/18096，2026-12-27 23:10–23:12）**：隔离实例（`git archive HEAD` `e6021d9` 干净副本，`ATHENA2_ROOT=/tmp/i05_platform/src`，`PT_API_BASE=http://127.0.0.1:8096/api/v1`，mock IDH `127.0.0.1:18096`，工位 1 `station_ip=192.0.2.123` 不可达 → 任务确定性 `paused`）；`POST /api/v1/interface/loop/tasks/batch` 三种占用态实测均 **HTTP 409**，detail 分别为「工位 1 已被任务 `928b43034801` 占用（paused）…」「工位 1 已被任务 `ef353a483f10` 占用（running）…」「工位 1 已被任务 `ef353a483f10` 占用（pausing）…」；409 后任务列表仍仅 1 条、占用任务 `hidden=0` 且 `updated_at` 未变（未替换/未改状态）；停止占用任务后新建 200（不永久锁死）。证据 `docs/i05-evidence-20261227/`（README、`05/09/14/16` 响应、`06/10/17/20/21/29` 列表/DB、`30_ports_after_stop.txt`）；未打 8099 生产、未连真 IDH、未碰真板 |
| I-06 | IDH 不可达 | 任意 | `_request` 抛连接错误 | — | 结果入 outbox，任务不阻塞结束；`flush_outbox(force=True)` 补发成功 | `idh_outbox` 行出现且最终 `sent` | 已由 `test_rework_core.py::test_auto_fill_failure_outbox_flush_keeps_device_and_ref_sn` 覆盖（ref_sn/device_sn 保留） |
| I-07 | 创建校验 | reburn 缺 `new_device_sn` | 返工单 reburn 任一 item `new_device_sn` 为空 | — | 创建任务被拒绝（400/ValueError），不落任务行 | 校验在 `create_batch`/`InterfaceLoopTask.create` | **已覆盖**：`test_rework_loop.py::test_create_batch_reburn_missing_new_device_sn_rejected`（green，`549b2d4`） |
| I-08 | 版本预检告警 | no_flash + 版本落后 | 板端 `bm_version` 落后目标版本 | — | 任务告警不阻塞（warning） | 日志/state warning 含版本差异 | **已覆盖**（`ff9c9a9`：`version_warning` 运行期逻辑；`test_rework_loop.py::test_version_precheck_warning_sets_message_without_blocking` + `test_version_precheck_compares_bm_version`，green） |
| I-09 | 跨系统回填（已确认） | 任意 | SE13 返工回填省略 `sn`，只带 `device_sn/ref_sn` | — | IDH 用 `sn`/`device_sn`/`ref_sn` 任一命中返工清单（reburn 可用 `new_device_sn`），不得 400 | 按 IDH 官方示例（15:03）：未知号整批 400；幂等键 `(rework_wo_id, identity_key, test_type, test_id)`，同 test_id 重发返回 200+`deduped=1`；真机联调已实测（见右列） | **真机 PASS（真 IDH，2026-12-27 22:32–22:45 +0800，IDH `127.0.0.1:18021`，alembic `b4c5d6e7f8a9`，VO_product2 口令 `I09-GO-20261227-2232`）**：证据 `IDH_CRM/poe-team/docs/i09-evidence-20261227/exec_20261227/`（README + step1–step21；v2 证据包 `final_evidence_v2_20261227_225852.tar.gz` sha256 `9ec5d69a…`）；3 张测试单：源单 `HQSN20261227001-ZB`/`6E9968ZJ`（SN 0221）、RW-keep `HQSN20261227002-ZB(CG)`/`6E9968ZJRW1`（ref 0200）、RW-reburn `HQSN20261227003-ZB(CG)`/`6E9968ZJRW2`（ref 0200→`new_device_sn` 0220），remarks 均 `I-09 TEST - DO NOT SHIP`。**回填**：keep 平台真实 E2E `d2552a69-07a` completed/t（22:44:24；同单 22:42:52 人工停止过程行 `3229d2ab-944` f/stopped，随清理删除）、reburn `7c977e9c-a52` completed/t（22:45:17）；手工冒烟 RW1/RW2 均 `updated=1,deduped=0` → 重发 `updated=1,deduped=1`；负例 `NOPE-1` → 400「以下 SN 不属于该返工工单: NOPE-1」；AATEKHP8 `6/187/21/6`、records 201、0200 stopped/0201 pending 全程未变。**3 张测试单与 5 行 `rework_test_record` 清理**：5 行 `rework_wo_id` 全属 RW1/RW2（外溢 0）；克隆库预演通过；VO_product2 22:51 批准后生产清理 22:53:33–22:54:15 已执行（`rework_test_record 5`、`wo_sn_reference 2`、`production_test_task 3`、`work_order_audit_log 3`、`wo_line 3`、`wo_sn 1`、`work_order 3`，与预演一致）；step17 复核 `remain_i09=0`、0220/0221 九表 0、表计数回基线（`work_order 29`/`wo_sn_reference 200`/`production_test_task 6`/`work_order_audit_log 73`/`rework_test_record 0` 等）、`973192RW1` 保留；上传日志目录已归档进 v2 证据包并从容器删除（step19–21）；平台两个实例（8094/8095）已停、`idh_outbox=0`；**清理已完成并复核，非待批准** |
| I-10 | 跨接口 guard | 任意 | `POST /api/v1/production/loop/tasks/batch` 带 `order_type=rework` | — | 400「返工单请使用接口循环（interface_loop）」，不落任务、不查工位；不带 `order_type` 的生产单行为不变 | `BatchTasksRequest` 必须接住三个策略字段（防 Pydantic 静默丢弃） | **后端已覆盖**：`test_rework_loop.py::test_production_batch_rejects_rework_order` + `test_production_batch_request_keeps_policy_fields`（green，`e9f2f32`） |

---

## 5. 后端单测补强（`test_rework_core.py` 后端开发者；测试员复核覆盖）

| # | 主题 | 必须覆盖 |
|---|---|---|
| U-01 | 产测码 | 边界 4/8/11/16/32 位接受；3 位/33 位/非法字符拒绝；小写/空白/连字符归一化；`^[0-9A-Z]{4,32}$`（PM 14:16） |
| U-02 | claim | 生产默认 `passed→already_passed`；返工 `allow_retest` 下 `passed→in_progress` 并可 `retest`；`in_use/defective` 拒绝；`failed/stopped/unknown` 允许；同单幂等；跨单冲突拒绝 |
| U-03 | fill | SE13 省略 `sn` 键、带 `device_sn/ref_sn`；SM13 带 `sn/device_sn/ref_sn`；仅 device_sn 不丢弃；409 幂等 `duplicate=true`；400/5xx 仍抛错或入 outbox |
| U-04 | OEM bin | keep：`SN0/MAC` 空、`DEVICE_SN=现号`；reburn：`SN0/MAC` 空、`DEVICE_SN=new_device_sn`；SE13/SM13 两线；`preserve_identity` 参数默认行为不回归原生产流程 |
| U-05 | 批次策略 | 四组合参数落任务行；非法值拒绝；reburn 缺 `new_device_sn` 拒绝 |

---

## 6. 真板用例清单（Round 1–4 已由 PM 执行，测试员只读验收；B-01..B-04 全部 PASS）

> Round 1（SM13 `192.168.1.10`）：`set-device-sn` patch→回读→restore 已通过（DEVICE_SN `HQDZTM0BFABBG0038` → `TESTDEVICE0001`/`...0039` → restore，SN0/MAC 不变）。
> Round 2（SM13 keep+no_flash，task `ba054f3fbb2c`，mock IDH）：**PASS**，1/1；无 OEM 写入、无 TFTP；回填 `sn/device_sn/ref_sn` 均为 `0038`；`claim_key=HQDZTM0BFABBG0038`、`relabel_required=0`；板端 DEVICE_SN/SN0/MAC 未变。
> Round 3（SM13 reburn+no_flash，隔离实例 `a59641ecc01d` / task `0c3865e46060`，mock IDH）：boot1 `0038→9038` 写入成功，SN0=0038、MAC 不变，测试 1/1 PASS，`relabel_required=1` 且 message 带“请重贴标签”（**修复前历史行为**：按 Q-01 裁决 SM13 标签=SN0，reburn 应 `relabel_required=0`，`9f5c86b` 已改）；**自动回填未到达隔离实例 mock**：守卫问题 D-REWORK-02 已修 `62b9847`，且 C-28 验证 TestManager 调度链正确；**D-REWORK-03（R-15）**：`interface_loop.API_BASE` 原硬编码 `8099` 不读 `PT_API_BASE`，隔离实例 `:8098` 的接口循环会把子测试创建/轮询到 `:8099` 生产实例（隔离实例 TestManager 收不到 completed → 不触发 auto_fill）；已修 `4ba272e`（读 `PT_API_BASE`，C-29 转 green）；期间主机锁报 `/tmp/oem_clear_host.lock: Permission denied`（D-REWORK-01，`62b9847` + `58af56b` 已修）。
> Round 3 复验（隔离实例 8098 + `PT_API_BASE=http://127.0.0.1:8098/api/v1` + mock 18097，HEAD 含 `4ba272e`/`5befd22`）：SM13 keep 与 reburn 均 1/1；**auto_fill 自动触发**，mock 收到 `/sn` 回填；keep `claim_key=0038`、`relabel_required=0`、板端仍 0038；reburn `0038→9038`、SN0/MAC 不变、`claim_key=9038`、`relabel_required=0`（Q-01 真板验证）、回填 `device_sn=9038`、`ref_sn=0038`；板子已恢复 `0038`（raw 确认）。复验发现 reburn 回填 `sn` 被写成新 DEVICE_SN（9038），按契约 SM13 应为设备回读 SN0（0038）→ 已修 `ac31d2c`（`auto_fill_on_complete` rework 时 `fill_item.sn` 优先 `identity_item.sn`，C-28 断言同步）+ `8b9a322`（identity_item 缺失时快照兜底）；**真板复验（task `cdf11f44dfd4`）PASS**：`sn=0038`（SN0）、`device_sn=9038`、`ref_sn=0038`，板子恢复 0038（见 7.10）。
> 流程风险（P2）：Round 3 测试期间板端 DEVICE_SN 被另一个非本任务的写操作改成 `FLOWVAL1` 生产号 `0178`，已恢复 `0038`；板上写操作必须单占窗口（同一时间只允许一个会话操作 SE9 代码/config/lease 与板子）。
> Round 4（SM13 flash，生产实例 8099 + mock 18097 + `AATEKHP8RW1/RW2`，SE9 时间 19:14–19:20）：**PASS**。
> - R4A keep+flash：task `603b0f0fe8f4` → 因强制 reboot 复跑 task `ce7fad86db57`；run `e3d63473-ab5`/`e23772cc-7dc` 均 1/1、OEM bin `SN0/MAC` 空 `DEVICE_SN=0038`、刷机后板端 DEVICE_SN 仍 0038、回填 `sn/device_sn/ref_sn=0038`、`relabel_required=0`。
> - R4B reburn+flash：task `48cb42547ba8`，run `263509e4-5fb` 1/1、OEM bin `SN0/MAC` 空 `DEVICE_SN=9038`、刷机后板端 SN0=0038 / DEVICE_SN=9038 / MAC `1227/1327` 不变、`claim_key=9038`、`relabel_required=0`（SM13 标签=SN0）、回填 `sn=0038`（SN0）/`device_sn=9038`/`ref_sn=0038`。
> - 板子已从 `backups/oem/SM13_192.168.1.10_20261227-164634.bin` 恢复（SN0/DEV 0038、MAC 1227/1327，raw 回读确认）。
> - 执行前提：**平台不自动 reboot**（flash 策略下 OEM 生成后停在 `checking_device`，需 reboot 驱动或人工 reboot 触发 U-Boot 全量 TFTP）；本轮在生产实例临时部署最新代码 + mock 18097，进入 `checking_device` 后手动 reboot 完成刷机；完成后已回滚 2.2.27-hf4 并恢复真实 IDH。
> - 收尾：生产 IDH 配置已恢复真实 `http://192.168.1.5:8081/api`（line SE13）；工位 lease 已清。**19:20–19:21（SE9 时间）另一会话将 `/data/product_test` 代码整包替换为 2.2.27-hf4（pre-rework，Dec 26 文件）并重启 product-test**；返工新列保留在 results.db，旧代码不读、不影响生产；本功能尚未发布。
> Round 4C（SE13 keep/reburn + no_flash，独立实例根 `/tmp/rework_platform_r4c`（uvicorn 8096，`PT_API_BASE` 指向本实例）+ 独立 mock 18096；补齐 `data/SE13_test_files`（含 `burn_oem.sh`）、`cfg/rework_config.json={"enabled":true}`；共享 8098/18097 未再使用）：**PASS**。
> - R4C B-01 SE13 keep+no_flash：task `0136927d619c`（WO-20261227-RW03），1/1 PASS；回填 `device_sn=HQDZTE0BFABBF0200`、`ref_sn=0200`、顶层无 `sn`；`relabel_required=0`；板端未写号。
> - R4C B-03 SE13 reburn+no_flash：task `19aa0968c1e8`（WO-20261227-RW04，`AATEKHP8RW4`，reburn + no_flash，max_cycles=1），run `dc1ac171-7a4` 1/1 PASS；`relabel_required=1`；`claim_key=current_device_sn=HQDZTE0BFABBF0201`、`current_ref_sn=HQDZTE0BFABBF0200`；回填报文 `{"device_sn":"HQDZTE0BFABBF0201","ref_sn":"HQDZTE0BFABBF0200"}`、顶层无 `sn`；result 内 identity 回读 `sn=HQDZTM0BFABBG0018`、`device_sn=0201`、MAC 不变。
> - 板端前后：before SN0=0018 / DEVICE_SN=0200 / MAC `1213·1313`；烧后 SN0=0018 / DEVICE_SN=0201 / MAC 不变；已恢复 `DEVICE_SN=0200` 并回读确认。
> - 执行前提：SE13 reburn no_flash 走 SSH `burn_oem.sh` 只写 DEVICE_SN（不刷机）；实例必须备有 `data/SE13_test_files`（含 `burn_oem.sh`）；`relabel=1`。
> Round 1 真板附记：17 位 `HQDZTM0BFABBG0039` 写入/回读/restore 通过；18 位值被板端 read_oem.sh 截断（R-10）；并发写互相 restore 风险已由主机侧串行锁（R-11，`1157f4a`；`58af56b` 改为 per-uid + 可降级）覆盖。

| # | 板/线 | 组合 | 前置 | 步骤要点 | 通过标准 | 证据留存 | 状态 |
|---|---|---|---|---|---|---|---|
| B-01 | SE13（现网可用板）/ SM13 | keep + no_flash | 工单已建返工码、清单含该板 DEVICE_SN / SN0；板端 OEM 有 SN/MAC | 建任务 → 认领命中 → 不写 OEM → 直接跑 12/19 步 → 回填 | 测试通过；DEVICE_SN/SN0/MAC 不变；IDH 回填含 `device_sn/ref_sn`（SE13 无 `sn`）；`interface_loop_runs` 有记录；`relabel_required=0` | run JSON、IDH 响应、板端 `read_oem.sh` 前后对比 | **PASS（SM13 Round 2，task `ba054f3fbb2c`）**：1/1 PASS、无 OEM 写、无 TFTP、回填 `sn/device_sn/ref_sn=0038`、`claim_key=0038`、`relabel=0`；**SE13 版 PASS（R4C，task `0136927d619c`）**：1/1、回填 `device_sn=ref_sn=0200`、顶层无 `sn`、`relabel=0`、板端未写号 |
| B-02 | SM13（现网可用板） | keep + flash | 工单 `items[].sn`=SN0；固件包已 apply | OEM bin 生成校验 → 清 ATFT → 刷机 → 19 步 → 回填 | OEM bin `SN0/MAC` 全空、`DEVICE_SN` 不变；刷机成功；19/19；`relabel_required=0` | OEM bin 十六进制、U-Boot 日志、run JSON | **PASS（SM13 Round 4 R4A，task `603b0f0fe8f4` / 复跑 `ce7fad86db57`）**：OEM bin `SN0/MAC` 全空、`DEVICE_SN=0038`；平台不自动 reboot，进入 `checking_device` 后人工/驱动 reboot 触发 U-Boot 全量 TFTP 刷机成功；1/1；`relabel_required=0`；回填 `sn/device_sn/ref_sn=0038`；板端 DEVICE_SN 仍 0038 |
| B-03 | 可牺牲板 | reburn + no_flash | 备份当前 boot1 512B 到 `backups/oem/` | `oem_clear.py set-device-sn --value NEW --yes` → 回读校验 → 跑测试 → 验证 restore | 仅 DEVICE_SN(0x20) 变；SN0/MAC 不变；回读==NEW；失败可 restore；SE13 `relabel_required=1`（SM13 按 Q-01 为 0） | 备份文件、前后 512B diff、回读输出、run JSON | **PASS（SM13 Round 3 复验，task `cdf11f44dfd4`）**：Round 1 `set-device-sn` 17 位写入/回读/restore 通过；Round 3 初跑（task `0c3865e46060`）boot1 0038→9038、SN0/MAC 不变、1/1 PASS、relabel=1（修复前历史行为）、自动回填被守卫跳过 → D-REWORK-02 已修 `62b9847`、D-REWORK-03 已修 `4ba272e`；**Round 3 复验（隔离实例 8098）**：keep/reburn 均 1/1、auto_fill 自动触发、`claim_key=9038`、`relabel_required=0`、回填 `device_sn=9038`/`ref_sn=0038`；发现 `sn` 误为新号 → `ac31d2c` + `8b9a322`（回读 SN0/快照兜底）；**真板复验（task `cdf11f44dfd4`）**：1/1 PASS、回填 `sn=0038`（SN0）、`device_sn=9038`、`ref_sn=0038`，板子已恢复 0038（raw 确认）；**SE13 版 PASS（R4C，task `19aa0968c1e8`，WO-20261227-RW04，AATEKHP8RW4）**：`0200→0201`（SSH `burn_oem.sh` 只写 DEVICE_SN、不刷机）、SN0=0018/MAC 不变、1/1 PASS、`relabel_required=1`、`claim_key=0201`、回填 `device_sn=0201`/`ref_sn=0200`、顶层无 `sn`，板子已恢复 0200 |
| B-04 | 可牺牲板 | reburn + flash | reburn 清单每行有 `new_device_sn` | OEM bin 填新号 → 刷机 → 回读新号 → 测试 → 回填 | OEM bin `DEVICE_SN=NEW`；刷机后回读一致；测试键=新号；旧号保留追溯；SE13 `relabel=1`、SM13 `relabel=0`（Q-01） | OEM bin、U-Boot 日志、读回输出、run JSON | **PASS（SM13 Round 4 R4B，task `48cb42547ba8`）**：OEM bin `DEVICE_SN=9038`、`SN0/MAC` 空；平台不自动 reboot，进入 `checking_device` 后人工/驱动 reboot 触发 U-Boot 全量 TFTP 刷机；刷机后板端 SN0=0038 / DEVICE_SN=9038 / MAC 不变；测试键=9038；`relabel_required=0`（Q-01）；回填 `sn=0038`/`device_sn=9038`/`ref_sn=0038`；板子已恢复 0038 |

> 真 IDH 联调 I-09（非真板；真 IDH 生产库 `127.0.0.1:18021`，PM/代码开发执行，测试员只读验收）：**PASS**（2026-12-27 22:32–22:45 +0800）——keep `d2552a69-07a` / reburn `7c977e9c-a52` completed/t、手工冒烟 dedup=1、负例 `NOPE-1` 400、AATEKHP8 `6/187/21/6` 与 0200/0201 未变；3 张测试单（`6E9968ZJ`/`6E9968ZJRW1`/`6E9968ZJRW2`）与 5 行 `rework_test_record`（含人工停止过程行 `3229d2ab-944`）已按 VO_product2 22:51 批准于 22:53:33–22:54:15 清理，step17 复核 `remain_i09=0`、表计数回基线；证据 `IDH_CRM/poe-team/docs/i09-evidence-20261227/exec_20261227/`（README §1–§9、step1–step21、v2 证据包 sha256 `9ec5d69a…`）。

---

## 7. 缺陷清单（red 基线 → 后端第 1 批 `492e4f7` 后回归）

首轮在 HEAD `fc5f4f7` 上观察到 R-01…R-07（以下保留原始文件:行与复现，状态列示后端第 1 批 `492e4f7` 后的回归结果）。

| 缺陷号 | 等级 | 文件:行 | 首轮现状（HEAD `fc5f4f7`） | 期望 | 复现 | 状态（HEAD `8a91e08`） |
|---|---|---|---|---|---|---|
| R-01 | P1 | `backend/services/idh_service.py:385-393` | `normalize_test_code` 正则 `[0-9A-Z]{8}`，11/16 位返工码抛 `ValueError("产测码为 8 位字母数字")` | 按 `^[0-9A-Z]{4,32}$` 放宽（PM 14:16；生产码仍 8 位） | `python -c "from backend.services import idh_service; idh_service.normalize_test_code('AATEKHP8RW1')"` | **已修复 `492e4f7`**（`test_normalize_test_code_boundaries_4_8_11_16_32` 等 green） |
| R-02 | P1 | `backend/services/idh_service.py:438-480` | `_canonical_items` 只保留 `sn/device_sn/mac0/mac1`，丢弃 `order_type/allow_retest/origin_wo_nos/new_device_sn/source_wo_no/source_status` | 透传返工字段（文档 6.2） | `_canonical_items({'order_type':'rework','sn_required':False,'items':[{'device_sn':'DEV1','new_device_sn':'NEW1'}]})` 无 `new_device_sn` | **已修复 `492e4f7`**（`test_normalize_rework_se13_device_only` green）；`status/reason/replaced_by` 透传待第 2 批 |
| R-03 | P1 | `backend/services/idh_service.py:1244-1265` | `_normalize_order_data` 不输出 `order_type/allow_retest/origin_wo_nos/inherited_from_wo_no/rework_of_test_code` | 旧单默认 `production`/`false`/`[]`；返工单原样透传 | mock `_request` 返回 F1/F2 后调 `fetch_work_order` | **已修复 `492e4f7`**（C-03…C-06b green） |
| R-04 | P1 | `backend/services/idh_service.py:880-953`（无 `claim_rework_item`） | 仅 `claim_work_order_sn_value`，passed 恒 `already_passed`；无返工认领入口 | 新增 `claim_rework_item(test_code, wo_no, line, device_sn, sn0="", task_id="", allow_retest=True)`；`allow_retest=True` 允许 passed 重测 | `hasattr(idh_service, 'claim_rework_item') is False` | **已修复 `492e4f7`**（C-07…C-14 green） |
| R-05 | P1 | `backend/services/idh_service.py:1625-1640` | `fill_results` 在 `sn` 为空时 `continue` 跳过；payload 只发 `sn/passed/result/fail_items/test_type`，无 `device_sn/ref_sn` | SE13 无 `sn` 时按 `device_sn/ref_sn` 发出；SM13 三项都带（PM 13:55 裁决） | 调 `fill_results([{'device_sn':'DEV1','ref_sn':'DEV1','passed':True}])` 抛「结果中缺少有效 SN」 | **已修复 `492e4f7`**（C-15…C-17 green） |
| R-06 | P1 | `backend/services/idh_service.py:343-360` | `_request` 对所有非 429 HTTP 错误统一 `RuntimeError("IDH 返回错误：...")`；409 未区分 | 409 视为幂等成功返回 `{"updated":0,"duplicate":True,...}`（PM 13:55 裁决） | 本地 HTTP stub 对 `POST .../sn` 返回 409，`fill_results` 抛 `RuntimeError` | **已修复 `492e4f7`**（C-18/C-19 green）；`deduped=1` 返回已实现（C-22 green，`fd01e41`） |
| R-07 | P1 | `backend/services/production/oem_text.py:55-71` | `line_fields` 签名无 `preserve_identity`；SM13 分支 `default_fields(sn, sn1, mac0, mac1)` 写 SN/MAC | 增加 `preserve_identity`：SN0/MAC 留空、`DEVICE_SN` 填目标值（reburn 时填 `new_device_sn`） | `inspect.signature(line_fields)` 无 `preserve_identity` | **已修复 `492e4f7`**（`test_line_fields_preserve_identity_*` green） |
| R-08 | P2 | `backend/services/interface_loop.py:1103-1109`、`1890-1966`；`backend/api/interface_loop_api.py:25-38` | 无 `order_type/identity_policy/flash_policy/relabel_required` 字段；`_claim_item` 固定顺序领号 | 第 2 批：任务表四列 + 返工认领 + no_flash 不重启/不清 ATFT；ready=false 拒绝、deduped=1 成功、items 透传 status/reason/replaced_by | 检查 `InterfaceLoopBatchReq` 与 `ensure_tables` 列 | **已修复 `549b2d4` + `91050a9` + `e9f2f32` + `041ea4a` + `3c12ac9` + `271d732` + `729d2fe` + `ff9c9a9`**（loop 分支 20 例 green，见 7.5/7.6） |
| R-09 | 已关闭 | `docs/rework-order-development-20261227.md` 5.2 / 6.3 / 6.10 | 已由 PM 13:55 裁决、PM 三节已同步（5.2 拆 SM13/SE13 两例，6.10 写 device-only+409，6.3 改 4–32） | — | 无需复现 | **已关闭** |
| R-10 | P1 | `scripts/oem_clear.py`（`DEVICE_SN_VALUE_MAX`）/ 板端 `/usr/sbin/read_oem.sh` 按 `count=17` 读 | 真板 Round 1 发现：`set-device-sn` 写入 18 位 `HQDZTM0BFABBG0039T` 后脚本报回读不一致并自动 restore（raw 实际已写入，回读被 read_oem.sh 截断成 17 字节） | 校验用 raw dd 读 0x20 32B，或限制 value ≤17；超长直接拒绝、不写盘；平台侧 create/claim 同样校验 `new_device_sn ≤17`（PM 17:01 纠正：真实 SN 为 17 字符，上限 17 不是 16） | B-03 真板：value 用 18 位 `...0038T` → 报回读不一致；单测：`patch_device_sn_block` 接受 18 位 | **已修复 `493b7df`**（oem_clear `DEVICE_SN_VALUE_MAX=17`，超长返回 2 不连板；单测 18 字节拒绝；真板 0038→0039 写入/回读/restore 通过）；**平台侧已补 `58af56b`**（create_batch/claim_rework_item 对 reburn `new_device_sn` >17 字节拒绝，单测 17 通过/18 拒绝） |
| R-11 | P1 | `scripts/oem_clear.py:set_device_sn_result`（原无主机侧锁） | 两个会话同时写同一块板 → 一方回读被另一方 restore 覆盖，出现「写入成功但校验失败」并互相 restore | 主机侧串行锁覆盖 backup→write→readback→restore 全程，拿不到锁 60s 内报错不阻塞 | 同机并发跑两次 `set-device-sn` | **已修复 `1157f4a`**（主机侧 flock `/tmp/oem_clear_host.lock` 或 `/data/product_test/data/oem_clear.lock`，60s 超时报错）；**`58af56b` 加固**：锁文件按 uid 隔离（`/run/lock/oem_clear_<uid>.lock`，不可用退回 `/tmp/...`，`0o666`+fchmod），EACCES/不可用时降级 DUT 端 flock（`host_lock=degraded_dut_flock`） |
| R-12 | P2 | `backend/tests/test_firmware_import.py::test_remote_import_success_with_fake_dfss` | 全量 `backend/tests` 跑时该用例曾因工作区他人未提交的 `firmware_import.py` 改动出现测试顺序污染（单跑 22 passed） | 与返工无关的环境/顺序污染；待该改动提交后复跑确认 | `pytest backend/tests -q` → 1 failed（单跑通过） | **环境问题（非返工）**，记录即可 |
| D-REWORK-01（R-14） | P1 | `scripts/oem_clear.py:set_device_sn_result` 主机锁 | 真板 Round 3：平台以 root 运行，`/tmp/oem_clear_host.lock` 属主为 linaro，overlayfs 下 root 打开报 `无法创建主机锁 /tmp/oem_clear_host.lock: Permission denied`，任务在写号前停止 | 锁路径按用户/权限安全：root 改用 `/data/product_test/data/oem_clear.lock`，或 per-uid 锁 + 不可用时降级 DUT flock；不阻塞写号 | B-03 Round 3 真板任务报错；`58af56b` 单测覆盖 per-uid/0666/EACCES 降级/竞争超时 | **已修复 `62b9847`**（root 主机锁改 `data/oem_clear.lock`）；**`58af56b` 加固**（per-uid + EACCES 降级 `degraded_dut_flock`）；待下轮真板复验 |
| D-REWORK-02（R-13） | P1 | `backend/services/idh_service.py:auto_fill_on_complete`（“SN 属于工单”守卫） | 真板 Round 3：reburn 测试通过后，按新号 `9038` 自动回填被 `SN 不属于工单` 守卫拦截跳过，结果未上报 IDH | reburn 新号应被识别为工单条目（旧号→`new_device_sn` 替换放行），自动回填发出 `device_sn=新号`、`ref_sn=旧号` | Round 3 task `0c3865e46060` 自动回填被跳过；手动同数据回填成功；测试员探针（`62b9847` 后）：SM13 reburn 新号 + `ref_sn=SN0_A` 自动回填通过（payload `sn/device_sn=新号`、`ref_sn=旧号`），缺 `ref_sn` 仍跳过；SE13 reburn 新号 + `ref_sn=DEV_A` 通过 | **已修复 `62b9847`**（reburn 新号守卫放行；C-28 覆盖调度链）；Round 3 复验（隔离实例 8098）确认 auto_fill 自动触发、回填到达 mock；后续发现 `sn` 字段偏差 → `ac31d2c`（见 D-REWORK-04） |
| D-REWORK-03（R-15） | P1 | `backend/services/interface_loop.py:30`（原 `API_BASE = "http://127.0.0.1:8099/api/v1"`） | 隔离实例（8098）跑 Round 3：接口循环 `_start_test`/`_wait_test` 用硬编码 8099，子测试创建/轮询打到 8099 生产实例；隔离实例 8098 的 TestManager 收不到 completed → 不调度 `auto_fill_on_complete`（mock 18097 无请求） | `interface_loop.API_BASE` 与 `flow_manager.py:64`/`ptm_client.py:194` 一致读取 `PT_API_BASE`（默认 8099），隔离实例可指定 8098 | `PT_API_BASE=http://127.0.0.1:8098/api/v1 python3 -c "from backend.services import interface_loop as m; print(m.API_BASE)"` 修复前 → 8099；C-29 | **已修复 `4ba272e`**（`API_BASE` 读 `PT_API_BASE`，缺省 8099；C-29 去 xfail 转 green）；Round 3 复验（隔离实例 8098）确认自动回填触发、mock 收到 `/sn` |
| D-REWORK-04（R-16） | P1 | `backend/services/idh_service.py:auto_fill_on_complete`（`fill_item["sn"]`） | Round 3 复验：SM13 reburn 自动回填把 `sn` 写成新 DEVICE_SN（9038），按契约 SM13 的 `sn` 应为设备回读 SN0（0038），`device_sn` 才是新号 | rework 回填 `fill_item.sn` 优先 `identity_item.sn`（设备回读 SN0）；`device_sn` 保持新号、`ref_sn` 旧号 | Round 3 复验 mock 回填报文 `sn=9038`（应为 0038）；C-28 同步断言 `item["sn"] == fx.SN0_A` | **已修复并真板复验**：`ac31d2c`（rework 时 `fill_item.sn` 优先 `identity_item.sn`，C-28 断言更新）+ `8b9a322`（`identity_item` 缺失时从工单快照按 `new_device_sn`/`ref_sn` 取 `sn` 兜底，C-30/C-31 覆盖）；Round 3 真板复验 task `cdf11f44dfd4`：回填 `sn=HQDZTM0BFABBG0038`（SN0）、`device_sn=...9038`、`ref_sn=0038`，1/1 PASS；四套 rework 103 passed / 0 xfailed |
| D-REWORK-05（R-17） | P1 | `backend/services/idh_service.py:claim_rework_item`（跨返工单冲突检查） | 代码 review（后端 18:51）+ 测试员探针复现：claim 按 `claim_identity`（新号）落库后，冲突检查只拿本单的旧号/新号去探；A 单 reburn 落 `NEW_DEV_A` 后，B 单同旧号 `DEV_A` keep 或换另一新号 reburn 都能再次 claim 成功（实测 B keep → `(True,'claimed')`） | 冲突检查把其他返工单 claim 行按其快照 items 映射回 `identity_key`/`new_device_sn`，再与本单 `(identity_key, claim_identity)` 比对；reburn→keep / reburn→reburn 均返回 `in_use` | 探针：A 单 SE13 reburn claim `DEV_A` → 表键 `NEW_DEV_A`；B 单同 `DEV_A` keep claim → 当前返回 `(True,'claimed')`（应为 `(False,'in_use')`） | **已修复 `822cfe6`**（其他返工单 claim 行按快照映射回 identity_key 再比对；C-32 覆盖 reburn→keep / reburn→reburn 均 `in_use`，测试员探针复核） |
| D-REWORK-06（R-18） | P1 | `backend/services/idh_service.py:auto_fill_on_complete`（归属 guard）+ `interface_loop._start_test` params | 代码 review（后端 18:51）+ 测试员探针复现：SM13 keep 且板端 `DEVICE_SN != SN0`（如板端 DEV_A、SN0_A）时，`serial_number=DEV_A`、`ref_sn=SN0_A`、claims 表键 `SN0_A`，三路校验全不命中 → auto_fill 被“SN 不属于工单”跳过（实测返回 None、0 次回填） | `_start_test` params 带 `claim_key`（cfg.claim_key）；guard 接受 `claim_key`/`ref_sn0` 的 claim 行或快照 identity_key 匹配；SN0 != 板端 DEVICE_SN 的 keep 应正常回填（sn=SN0_A、device_sn=DEV_A、ref_sn=SN0_A） | 探针：SM13 keep payload、板端唯 DEV_A≠SN0_A、claim 命中后 `auto_fill_on_complete(task)` → None、`fill_calls()==0` | **已修复 `822cfe6`**（guard 在 keep 时接受 `ref_sn0` 的 claim 行/快照旧号放行；C-33 覆盖 SN0 != 板端 DEVICE_SN 正常回填，测试员探针复核 `updated=1`） |
| D-REWORK-07（R-19） | P1 | `backend/services/idh_service.py:auto_fill_on_complete`（`supersede_pending` 键） | 代码 review（后端 18:51）+ 测试员探针复现：断网失败入 outbox 用 `q_sn=id_sn`（SM13=SN0_A），随后直连成功调用 `supersede_pending(sn)`（SM13 reburn sn=NEW_DEV_SM_A），键不一致 → pending 行不被作废，后续 flush 可能重复回填 | 直连成功改为 `supersede_pending(id_sn or sn, ...)`，与 `_enqueue` 的 `q_sn` 同源；补“offline 入队→online 直连成功→pending 被作废、flush 不重复”单测 | 探针：offline → outbox `(sn=SN0_A, pending)`；online 直连 `updated=1` 后 outbox 仍 `(SN0_A, pending)` | **已修复 `822cfe6`**（`supersede_pending(id_sn or sn, ...)` 与 outbox 入队键一致；C-34 覆盖 pending→superseded，测试员探针复核） |
| P2-流程-01 | P2 | 现场/流程（非代码） | Round 3 真板测试期间板端 DEVICE_SN 被另一个非本任务的写操作改成 `FLOWVAL1` 生产号 `0178`，随后已恢复 `0038`；同期多会话同时改 SE9 代码/config/lease 导致复验反复失败 | 板上写操作与 SE9 平台测试必须单会话独占窗口；任一时刻只允许一个会话操作 SE9/板子 | 真板 Round 3 现场记录；PM 17:00 通报 | **流程风险（已恢复，真板冻结）**：等 PM 给单会话窗口后再做 Round 4 |
| Q-01（已关闭） | P1 | `backend/services/interface_loop.py:_mark_relabel_required` | SM13 reburn 任务显示 `relabel_required=1`（Round 3 真板为修复前历史证据）；口径“标签印什么就重贴什么”：SE13 标签=DEVICE_SN → 置 1；SM13 标签=SN0 → 保持 0 | `_mark_relabel_required` 仅 SE13 置位；SM13 reburn=0；SE13 reburn=1 | `9f5c86b` 单测（SM13 reburn=0、SE13 烧号成功保留置位）；真板 Round 3 的 SM13 relabel=1 记录为历史证据，不作为预期 | **已关闭 `9f5c86b`**（仅 SE13 置位）；B-02/B-04 中 SM13 reburn 预期 `relabel_required=0`、SE13 reburn 预期 1 |

> 当前无 P0：返工功能生产 hf5 开关仍关闭（`rework.enabled=false`）、未对外发布，生产流程路径未被改动。

### 7.1 首轮 red 基线实测（clean HEAD `fc5f4f7` 副本）

为避免以后端未提交工作区为基线，用 `git archive HEAD` 在 `/tmp/rework-red-baseline` 解出干净副本，
放入 `backend/tests/rework_fixtures.py` 与 WIP 版 `tests/test_rework_contract.py`（28 例，仅用冻结符号）后执行：

```
cd /tmp/rework-red-baseline/backend && python -m pytest tests/test_rework_contract.py -q
→ 20 failed, 8 passed, 0 error
```

- 通过 8 例：6 条纯 fixture 断言（F1–F5）+ `test_normalize_test_code_rejects_out_of_range_and_bad_chars` +
  `test_fill_400_raises_non_retryable_error`。
- 失败 20 例（对应 R-01…R-06）：

| 缺陷 | 失败用例 |
|---|---|
| R-01 | `test_normalize_test_code_boundaries_4_8_11_16_32`（normalize 仍 `{8}`，报「产测码为 8 位字母数字」） |
| R-02/R-03 | `test_normalize_legacy_production_defaults_order_type`、`test_normalize_rework_se13_device_only`、`test_normalize_rework_sm13_uses_sn0`、`test_normalize_rework_reburn_keeps_new_device_sn`、`test_normalize_rework_of_test_code_present_passthrough`、`test_normalize_rework_of_test_code_absent_ignored`、`test_rework_of_test_code_not_used_in_claim` |
| R-04 | `test_claim_rework_se13_by_device_sn`、`test_claim_rework_se13_passed_allows_retest`、`test_claim_rework_rejects_in_use_and_defective`、`test_claim_rework_rejects_sn_not_in_list`、`test_claim_rework_sm13_by_sn0`、`test_claim_rework_sm13_falls_back_to_device_sn`、`test_claim_rework_cross_order_conflict_rejected`、`test_claim_production_still_rejects_passed_by_default` |
| R-05 | `test_fill_rework_se13_omits_sn_keeps_device_and_ref_sn`、`test_fill_rework_sm13_carries_sn_device_sn_ref_sn`、`test_fill_device_only_not_dropped_when_sn_empty` |
| R-06 | `test_fill_409_is_idempotent_success`（`_request` 抛 `RuntimeError`，非 `duplicate=true`） |

> 该 20 条失败清单保留为 green 对照；后端第 1 批 commit hash 落地后在同一 HEAD 上重放 WIP 并回填状态。

### 7.2 第 1 批 green 回归（HEAD `8a91e08`，含 `492e4f7` + `7758c83`）

```
pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py -q
→ 51 passed（contract 30 + core 21）
```

- 7.1 的 20 条 red 全部转 green（对应 R-01…R-06 已修复 `492e4f7`）；
- 后端全量 `backend/tests`：714 passed, 1 skipped（后端自报，`492e4f7` 时）；
- 本次（IDH 官方示例对齐后）本地：`test_rework_contract.py + test_rework_core.py` → **55 passed, 2 xfailed**
  （新增官方示例字段断言 + C-23 green；C-21/C-22 strict xfail 待第 2 批）。

### 7.3 C-21/C-22 转 green（HEAD `fd01e41`）

```
pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py -q
→ 57 passed（contract 36 + core 21，0 xfail）
pytest backend/tests/test_rework_contract.py -q --runxfail -k "c21 or c22"
→ 2 passed（复核可用执行到断言）
```

- 后端实现：`interface_loop_api.create_batch` 对 `ready=false` 抛 400「工单未就绪：reason」且不落任务行；
  `idh_service.fill_results` 返回值增加 `deduped`（200+`deduped=1` 视为成功）。
- 测试修正（`fd01e41`）：移除 C-21/C-22 strict xfail；C-21 的 `install_fake_idh(..., wo=...)` 改为 `wo_no=...`
  （此前被 strict xfail 掩盖成 TypeError，断言未执行——已按 PM 15:30 流程规则复核）。
- 流程规则：strict xfail 只用于“断言真红”；提交前用 `pytest --runxfail` 复核 xfail 用例能执行到断言。

### 7.4 第 2/3 批 green 回归（HEAD `42b0b6f`，含 `549b2d4` + `91050a9` + `e9f2f32` + `89f4309`）

```
pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py \
       backend/tests/test_rework_loop.py backend/tests/test_rework_oem_set_sn.py -q
→ 75 passed（contract 36 + core 25 + loop 7 + oem_set_sn 7）
```

- 第 2 批 `549b2d4`：`interface_loop_tasks` 四列 + 策略透传 + `ready=false` 拒绝 + reburn 缺 `new_device_sn` 拒绝 + `_claim_item` 返工认领 + `no_flash` 不刷/不开 TFTP（`test_rework_loop.py` 5 例 → 后扩到 7 例）；
- 第 2 批 `91050a9`：items `status/reason/replaced_by/allow_retest` 透传、`get_work_order_snapshot`、`ready/reason/blocked_count`、`fill_results` 返回 `deduped`（`test_rework_core.py` 25 例）；
- 第 3 批 `e9f2f32`：production 循环显式拒绝 `order_type=rework`（400「返工单请使用接口循环」），`test_rework_loop.py` 2 例（I-10 green）；
- 第 3 批 `89f4309`：`scripts/oem_clear.py set-device-sn`（只改 0x20 DEVICE_SN，备份→写→回读校验→失败自动 restore，`--dry-run` 不连板），`test_rework_oem_set_sn.py` 7 例（I-03 的 boot1 写入单测覆盖）；
- Qt：`0f7de8d`（返工单仅接口循环、relabel 优先 `new_device_sn`、no_flash 提示）+ `42b0b6f`（UI 用例，生产入口禁用断言）；
- （当时）仍 in progress（第 3 批）：loop 接线 `claim_key` / SM13 板端 DEVICE_SN 回读、`relabel_required` 运行期置位、`version_warning` 版本预检运行期逻辑 → 已在 7.5 收尾（`041ea4a`/`3c12ac9`/`271d732`/`729d2fe`/`ff9c9a9`）。

### 7.5 第 3 批收尾 green 回归（HEAD `493b7df`，含 `041ea4a` + `3c12ac9` + `271d732` + `729d2fe` + `ff9c9a9` + `1157f4a` + `493b7df`）

```
pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py \
       backend/tests/test_rework_loop.py backend/tests/test_rework_oem_set_sn.py -q
→ 87 passed（contract 36 + core 25 + loop 19 + oem_set_sn 7）
```

- `041ea4a`：`interface_loop` 接 boot1 patch（SM13 reburn+no_flash）、`claim_key`/`current_ref_sn` 列、返工 keep 不烧板、测试结果参数带 `device_sn/ref_sn`、`claim_rework_item` 支持 reburn 写后新号回读命中旧键；
- `3c12ac9` + `271d732` + `729d2fe`：`relabel_required=1` 改为写号成功后**立即置位**（不依赖测试通过），失败/暂停/达轮次消息带“请重贴标签（新 DEVICE_SN=…）”，skipped/keep 不置位；`test_rework_loop.py` 补 4 例；
- `ff9c9a9`：no_flash 版本预检告警（`version_warning`，只告警不阻塞），2 例；
- `1157f4a`：`set-device-sn` 主机侧串行锁（防同机并发写 boot1）；
- `493b7df`：`set-device-sn` 限制 DEVICE_SN 最长 17 字节（板端 `read_oem.sh` 按 count=17 读，写 18 字节会回读截断造成假失败并自动 restore）；单测补 18 字节拒绝，真板验证 `0038→0039` 写入/回读/restore 通过；
- 测试员只读复核（模拟任务详情 JSON，**修复前口径**）：SE13 reburn keep/flash 与 SM13 reburn+no_flash 均 `relabel_required=1`、`claim_key`/`current_ref_sn` 正确、`current_device_sn`=新 DEVICE_SN、消息含“请重贴标签”；SE13 keep+no_flash `relabel_required=0`、无 OEM/无 TFTP；
  > Q-01 裁决（`9f5c86b`）后口径变更：仅 SE13 reburn 置 `relabel_required=1`，SM13 reburn 保持 0；以 C-27 与 `test_rework_loop.py::test_sm13_reburn_no_flash_boot1_patch_instead_of_flash` 为准。
- R-10/R-11：`493b7df` 限制 DEVICE_SN ≤17 字节；`1157f4a` 主机侧串行锁；
- 环境问题 P2（非返工，R-12）：全量跑时 `test_firmware_import.py::test_remote_import_success_with_fake_dfss` 曾因工作区他人未提交的 `firmware_import.py` 改动出现顺序污染；单跑 22 passed，待该改动提交后复跑确认。

### 7.6 IDH 最终示例对齐 + Q-01 + 真板 Round 2/3 后回归（HEAD `dd996bb` 之后，含 `62b9847` + `58af56b` + `9f5c86b`）

```
pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py \
       backend/tests/test_rework_loop.py backend/tests/test_rework_oem_set_sn.py -q
→ 98 passed, 1 xfailed（contract 39 + 1 xfailed + core 26 + loop 20 + oem_set_sn 13）
pytest backend/tests/test_rework_contract.py -q --runxfail -k "c24 or c25 or c26"
→ 2 passed, 1 failed（C-26 断言红：claim_key='HQDZTM0BFABBB0181' != 'HQDZTM0BFABBB0281'，确认真红而非 TypeError）
```

- **fixture 更新（IDH 最终示例 17:00，IDH 855bd03/857bd03）**：`rework_fixtures.py` 的 SE13 device-only / SM13 / reburn 三组均补
  `items[].identity_key`（device_sn 优先否则 sn：SE13=`device_sn`、SM13=`sn`）、
  `items[].claim_identity`（reburn=`new_device_sn`、keep=`identity_key`）、
  顶层 `rework_of_test_code_source="explicit"`；生产单 fixture 不变。
- **新增契约用例**：C-24 `identity_key` 优先级（SE13 `sn=""` → device_sn；SM13 → SN0）；C-25 reburn `claim_identity=new_device_sn` / keep `claim_identity=identity_key`（SE13 + SM13 各一例）；C-26 平台 `_claim_item` 的 `claim_key` 用 `claim_identity`、板子匹配仍用 `identity_key`、`ref_device_sn` 记旧号（当时 strict xfail；已随 `5befd22` 去 xfail 转 green，见 7.8）；C-27（Q-01）`_mark_relabel_required` 仅 SE13 reburn 置 `relabel_required=1`，SM13 reburn 与 keep 不置位。
- **`62b9847`**：reburn 新号自动回填放行（D-REWORK-02）+ root 主机锁路径（D-REWORK-01）；测试员探针确认 SM13/SE13 reburn 新号 + `ref_sn` 旧号自动回填通过、payload `device_sn=新号`/`ref_sn=旧号`；该 commit 未附单测。
- **`58af56b`**：主机锁按 uid 隔离 + EACCES 降级 DUT flock；平台侧 create_batch/claim_rework_item 校验 reburn `new_device_sn ≤17` 字节（17 通过 / 18 拒绝；纠正此前 16 字节误判）。
- **`9f5c86b`（Q-01）**：`_mark_relabel_required` 仅 SE13 置位；SM13 reburn 保持 0；Round 3 真板 SM13 `relabel_required=1` 记录为修复前历史证据（矩阵 C-27 覆盖新口径；Qt fixture 已标历史样本 `5a28f83`/`309e553`）。
- **真板 Round 2/3**：见第 6 节；B-01 SM13 keep+no_flash PASS（task `ba054f3fbb2c`）；B-03 SM13 reburn+no_flash 初跑 task `0c3865e46060` 功能通过，Round 3 复验 task `cdf11f44dfd4` PASS（`sn=0038`、`device_sn=9038`、`ref_sn=0038`，见 7.10）；D-REWORK-01/02/03/04 与 P2 流程风险已记入第 7 节。
- **claim_identity 对齐**：已由后端 `5befd22` 完成（items 透传 `identity_key`/`claim_identity`；匹配旧号、claim/burn/claim_key 用 `claim_identity`；SE13 只按 DEVICE_SN 匹配）；C-26 去 xfail 转 green，见 7.8。
- **待测**：flash 路径（B-02/B-04，Round 4 独占窗口）、SE13 真板、IDH 部署后的真机联调（I-09）、`rework.enabled` 开关用例。

### 7.7 自动回填调度调查 + 实例隔离缺陷（HEAD `208c3ef` + `4ba272e`）

```
pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py \
       backend/tests/test_rework_loop.py backend/tests/test_rework_oem_set_sn.py -q
→ 100 passed, 1 xfailed（contract 41 + 1 xfailed + core 26 + loop 20 + oem_set_sn 13）
pytest backend/tests/test_rework_contract.py -q --runxfail -k "c26"
→ 1 failed（C-26：claim_key=旧号 != 新号；断言真红，非 TypeError；C-29 已随 4ba272e 转 green）
```

- **PM 17:07 调查「接口循环 reburn 完成后自动调度回填」结论**：
  - `InterfaceLoopTask._start_test` 下发的 params 含 `source=interface_loop`、`serial_number=device_sn=新号`、`device_sn=新号`、`ref_sn=current_ref_sn=旧号`（C-28 断言）；
  - `TestManager.create_test` 把 `params.serial_number` 落到 `task["serial_number"]`；`_on_status_change(..., "completed")` 时 `task["status"]="completed"`、`params.source=interface_loop`，随后 `asyncio.create_task(asyncio.to_thread(auto_fill_on_complete, task))`；
  - 用 FakeIdh 走完整链路（`create_test` → `_on_status_change` → `auto_fill_on_complete` → `fill_results`）确认 mock 收到 `POST .../sn`，`sn/device_sn=新号`、`ref_sn=旧号`、`passed=true`；**单 instance 内调度路径正确**（C-28 green）。
  - **隔离实例（8098）未触发的根因候选**：`backend/services/interface_loop.py:30` 的 `API_BASE` 硬编码 `http://127.0.0.1:8099/api/v1`，不像 `flow_manager.py:64`/`ptm_client.py:194` 读取 `PT_API_BASE`。隔离实例的循环线程把子测试创建/轮询打到 `8099` 生产实例，子测试完成回调落在 8099 进程（旧代码/真实 IDH 配置），隔离实例 8098 的 TestManager 与 mock (18097) 收不到任何请求，与「手工在同实例调用 auto_fill_on_complete 成功」现象一致；新缺陷 **D-REWORK-03（R-15）**，C-29 已由后端 `4ba272e` 修复（去 xfail 转 green）。
  - 修复：`4ba272e` 已改 `API_BASE = os.environ.get("PT_API_BASE", "http://127.0.0.1:8099/api/v1").rstrip("/")`（与 `flow_manager.API_BASE` 同款）；C-29 去 xfail 转 green；待隔离实例 Round 4 复验 auto_fill。
- **C-29**：修复前 `PT_API_BASE=http://127.0.0.1:8098/api/v1` 时 `interface_loop.API_BASE` 为 8099（`--runxfail` 断言红）；`4ba272e` 后读取 env，转 green。
- 说明：C-28 用 `rework_sm13_payload(reburn=True)`；`fetch_work_order` 会就地归一化 payload（`items` 被替换，不再含 `identity_key/claim_identity`），故 `_loop_start_task` 回退用 `sn/device_sn` 取旧号；`_on_status_change` 依赖的 SSH/导出已 mock（`_restore_netplan_backup=AsyncMock`、`result_export.save_test_result`、`upload_device_identity`、`upload_test_log`），不连真板/不发网络。

### 7.8 claim_identity 对齐 green 回归（HEAD `5befd22`）

```
pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py \
       backend/tests/test_rework_loop.py backend/tests/test_rework_oem_set_sn.py -q
→ 101 passed, 0 xfailed（contract 42 + core 26 + loop 20 + oem_set_sn 13）
pytest backend/tests/test_rework_contract.py -q
→ 42 passed（C-26 去 xfail 转 green）
```

- **`5befd22`（claim_identity 对齐 IDH 最终示例）**：
  - `_canonical_items` 与 `_work_order_claim_items` 透传 `identity_key` / `claim_identity`；
  - `claim_work_order_sn_value` 增加 `claim_key`：成员校验用旧 `identity_key`，claim 表用 `claim_identity`；
  - `claim_rework_item`：匹配板子用旧号 `identity_key`，claim/burn 用 `claim_identity`（reburn=新号）；跨返工单冲突同时检查旧号/新号；
  - `interface_loop._claim_item`：`claim_key=claim_identity`、`ref_device_sn=identity_key`、`device_sn=新号`（reburn）；SE13 只按 DEVICE_SN 匹配（避免同库 SM13 快照按 sn0 误命中）；
  - C-26 去 strict xfail，SE13/SM13 keep/reburn 单测覆盖（`test_rework_core.py` / `test_rework_loop.py` 同步调整）。
- **C-26 测试隔离修正**：SE13 reburn 与 SM13 keep 子用例改用独立产测码（`AATEKHP8RW2`/`AATEKHP8RW3`），避免同一 `results.db` 里同 `test_code` 快照合并后按 `sn0` 误命中 SM13 条目（真实环境一码一单）。
- **验证**：四套 rework 101 passed / 0 xfailed；后端全量自报 778 passed / 1 skipped（`5befd22`）。
- **下一步**：隔离实例复跑 Round 3（确认 SM13 reburn `relabel=0` + 自动回填）→ 独占窗口下 Round 4 / flash 路径（B-02/B-04）→ IDH 部署后真机联调（I-09）。

### 7.9 Round 3 隔离实例复验 + SM13 回填 `sn` 修复（HEAD `ac31d2c`）

```
pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py \
       backend/tests/test_rework_loop.py backend/tests/test_rework_oem_set_sn.py -q
→ 101 passed, 0 xfailed（contract 42 + core 26 + loop 20 + oem_set_sn 13）
```

- **真板复验（隔离实例 8098 + `PT_API_BASE` 指向本实例 + mock 18097，PM 执行，测试员只读）**：
  - SM13 keep + no_flash：1/1；`claim_key=0038`、`relabel_required=0`；**auto_fill 自动触发**，mock 收到 `/sn`；板子仍 0038；
  - SM13 reburn + no_flash：1/1；`0038→9038`、SN0/MAC 不变、`claim_key=9038`、`relabel_required=0`（Q-01 真板验证）；**auto_fill 自动触发**，mock 收到回填 `device_sn=9038`、`ref_sn=0038`；板子已恢复 0038（raw 确认）。
- **D-REWORK-04（R-16，P1）**：复验发现 reburn 回填 `sn` 被写成新 DEVICE_SN（9038），按契约 SM13 的 `sn` 应为设备回读 SN0（0038），`device_sn` 才是新号；已修 `ac31d2c`（`auto_fill_on_complete` rework 时 `fill_item.sn` 优先 `identity_item.sn`；失败入 outbox 时 `q_sn` 同步用 `id_sn`；C-28 断言 `item["sn"] == fx.SN0_A`）。真板复验见 7.10（`cdf11f44dfd4` PASS）。
- **验证**：四套 rework 101 passed / 0 xfailed；后端全量自报 778 passed / 1 skipped（`ac31d2c`）。
- **真板复验（`8b9a322`，隔离实例 8098 + mock 18097，SM13 reburn+no_flash，task `cdf11f44dfd4`）**：1/1 PASS、`claim_key=9038`、`relabel_required=0`；回填 `sn=HQDZTM0BFABBG0038`（SN0）、`device_sn=HQDZTM0BFABBG9038`、`ref_sn=0038`；板子已恢复 0038（raw 确认）。`8b9a322` 在 `identity_item` 缺失时从工单快照按 `new_device_sn`/`ref_sn` 取 `sn` 兜底；测试员补 C-30（`--runxfail` 在 `ac31d2c` 上实测 `sn=新号` 真红，`8b9a322` 后 green）。
- **剩余**：Round 4（flash 路径 B-02/B-04）；SE13 真板；IDH 部署后真机联调（I-09）；`rework.enabled` 开关用例。


### 7.10 D-REWORK-04 真板复验 green 回归（HEAD `8b9a322`）

```
pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py \
       backend/tests/test_rework_loop.py backend/tests/test_rework_oem_set_sn.py -q
→ 103 passed, 0 xfailed（contract 44 + core 26 + loop 20 + oem_set_sn 13）
```

- **新增 C-30/C-31**：C-30 `test_c30_sm13_reburn_fill_sn_falls_back_to_snapshot_sn0` 覆盖 `8b9a322` 快照兜底（identity_item 缺失时 `sn` 取快照 SN0，`device_sn=新号`、`ref_sn=旧号`）；在 `ac31d2c` 副本上 `--runxfail` 实测 `sn=HQDZTM0BFABBB0281`（新号）≠ SN0 真红，`8b9a322` 后 green；C-31 `test_c31_se13_reburn_fill_omits_sn_even_when_identity_missing` 覆盖 SE13 device-only reburn 身份回传缺失时仍省略 `sn` 键、只带 `device_sn=新号`/`ref_sn=旧号`。
- **真板复验**：task `cdf11f44dfd4`（隔离实例 8098，SM13 reburn+no_flash）1/1 PASS、`claim_key=9038`、`relabel_required=0`；回填 `sn=0038`、`device_sn=9038`、`ref_sn=0038`；板子恢复 0038。
- **状态**：D-REWORK-04 关闭（已修并真板复验）；B-03 PASS；D-REWORK-01/02/03/04 全部关闭；Q-01 关闭；四套 rework 103 passed / 0 xfailed。

### 7.11 code review 三缺陷（D-REWORK-05/06/07）修复 green 回归（HEAD `822cfe6`）

```
pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py \
       backend/tests/test_rework_loop.py backend/tests/test_rework_oem_set_sn.py -q
→ 106 passed, 0 xfailed（contract 47 + core 26 + loop 20 + oem_set_sn 13）
```

- **红基线（`8504566`）**：C-32/C-33/C-34 为 strict xfail；`--runxfail` 实测 3 failed（均为断言真红，非 TypeError）：C-32 B keep 返回 `(True,'claimed')`、C-33 `auto_fill_on_complete` 返回 `None`、C-34 outbox 仍 `pending`。
- **修复 `822cfe6`（后端）**：跨返工单冲突按其他返工单快照把 claim 行映射回 `identity_key` 再比对；keep 的 auto_fill 归属 guard 在 `ref_sn0` 命中 claim 行/快照旧号时放行；`supersede_pending(id_sn or sn, ...)` 与 outbox 入队键同源；`claim_work_order_sn_value` docstring 补 `claim_key` 说明。
- **去 xfail 转 green**：C-32（reburn→keep / reburn→reburn 均 `in_use`）、C-33（SN0 != 板端 DEVICE_SN 的 keep 正常回填 `sn=SN0_A`、`device_sn=...0038`、`ref_sn=SN0_A`）、C-34（offline 入队 → online 直连后 pending 行变 `superseded`）。
- **测试员探针复核**：D-REWORK-05 RW1 reburn claim 后 RW3 keep / RW2 reburn 同旧号均 `(False,'in_use')`，claims 表只剩 RW1 新号行；D-REWORK-06 `auto_fill_on_complete` 返回 `updated=1`、1 次回填；D-REWORK-07 outbox `(SN0_A, pending)` → `(SN0_A, superseded)`。
- **C-26 子用例隔离**：`822cfe6` 在 C-26 的 keep 子用例前清 claim 表，避免被 C-32 新跨单冲突规则误伤（真实环境一码一单）。
- **状态**：D-REWORK-05/06/07 均关闭；D-REWORK-01…07 与 Q-01 全部关闭；四套 rework 106 passed / 0 xfailed。Round 4 前置门已清（等 PM 独占窗口）。

### 7.12 跨单链式冲突 + claim_key 归属守卫（`2c1d097`）与 Round 4 真板收尾

```
pytest backend/tests/test_rework_contract.py backend/tests/test_rework_core.py \
       backend/tests/test_rework_loop.py backend/tests/test_rework_oem_set_sn.py \
       backend/tests/test_rework_config.py -q
→ 118 passed, 0 xfailed（contract 47 + core 30 + loop 23 + oem_set_sn 13 + config 5）
```

- **`2c1d097` 变更**：跨返工单冲突改用 `_rework_claim_identity_aliases` 把其他返工单 claim 行映射为该条目全部身份键（旧号/新号），覆盖「A 单 reburn 新号被 B 单当旧号」的链式场景；`auto_fill_on_complete` 接受接口循环 `_start_test` params 透传的 `claim_key`，keep 且板端 DEVICE_SN != SN0 时不再被归属守卫跳过；外部 claim_key（不属于本工单 claim/清单）仍跳过。
- **新增单测**：`test_rework_core.py` +4（链式/跨线跨单冲突、claim_key 放行/外部拒绝）→ 30 passed；`test_rework_loop.py` +2（返工 `_start_test` 带 claim_key、生产不带）→ 22 passed（`e593002` 再 +1 关闭开关拒绝 → 23 passed）。
- **Round 4 真板（B-02/B-04，SM13 flash）**：R4A keep+flash（task `603b0f0fe8f4` / 复跑 `ce7fad86db57`，run `e3d63473-ab5`/`e23772cc-7dc`）：1/1、OEM bin `SN0/MAC` 空 `DEVICE_SN=0038`、刷机成功、板端 0038、回填 `sn/device_sn/ref_sn=0038`、`relabel=0`；R4B reburn+flash（task `48cb42547ba8`，run `263509e4-5fb`）：1/1、OEM bin `DEVICE_SN=9038`、`SN0/MAC` 空、板端 SN0=0038/DEVICE_SN=9038/MAC 不变、`claim_key=9038`、`relabel=0`、回填 `sn=0038`/`device_sn=9038`/`ref_sn=0038`；板子已从备份恢复 0038。
- **执行前提**：平台 flash 路径不自动 reboot（任务进入 `checking_device` 后需 reboot 驱动或人工 reboot 触发 U-Boot 全量 TFTP）；本轮生产实例临时部署最新代码 + mock 18097，手动 reboot 完成，结束后回滚 2.2.27-hf4 并恢复真实 IDH 配置。
- **环境事实**：Round 4 后（19:20–19:21 SE9 时间）另一会话把 `/data/product_test` 整包替换为 2.2.27-hf4（pre-rework）并重启 8099；生产 IDH 已恢复真实地址，lease 已清，返工 DB 新列保留但旧代码不读；功能尚未发布，不影响现网。**R4C（SE13 keep/reburn + no_flash）已于独立实例 8096/18096 完成 PASS**（B-01 keep task `0136927d619c`、B-03 reburn task `19aa0968c1e8`；SE13 reburn no_flash 走 SSH `burn_oem.sh` 只写 DEVICE_SN、不刷机，实例需备 `data/SE13_test_files`；板子已恢复 `DEVICE_SN=0200`）。

### 7.13 `rework.enabled` 发布开关（设计文档 11 节）

- **落点**：`backend/services/rework_config.py::rework_enabled()` 读 `cfg/rework_config.json`；文件缺失、JSON 非法、读失败、非布尔 `true` 一律按关闭（fail-closed）。示例见 `cfg/rework_config.json.example`。
- **生效点**：`POST /api/v1/interface/loop/tasks/batch` 在判定 `order_type=rework` 后先查开关，关闭返回 400「返工功能未开启（rework.enabled=false）」；生产单不查。已存在的返工任务不因关开关而中断（回滚先停任务再关）。
- **用例**：`test_rework_config.py` 5 例（缺失/true/false/非布尔/非法 JSON）；`test_rework_loop.py::test_create_batch_rework_rejected_when_switch_off` 覆盖关闭时返工 400 + 生产单照常建计划；模块级 autouse fixture 在其余建任务用例中开启开关。
- **开启方式**：`echo '{"enabled": true}' > cfg/rework_config.json`（现场部署后由 PM/现场确认再开启）。

### 7.14 I-09 真 IDH 联调 PASS 与清理收口（2026-12-27 22:32–22:59 +0800）

- **环境**：真 IDH `127.0.0.1:18021`（linaro，库 `idh_crm`，alembic `b4c5d6e7f8a9`，IDH P1 `650432a` 已部署）；经 `http://127.0.0.1:8081/api`（nginx→backend）；VO_product2 口令 `I09-GO-20261227-2232`。平台真实实例经 nginx 对三码发起 `/task`、`/identity`、`/sn`、`/log`；代码开发执行手工冒烟与清理；测试员只读验收证据。
- **建单**：源单 `HQSN20261227001-ZB`/`6E9968ZJ`（SN 0221）、RW-keep `HQSN20261227002-ZB(CG)`/`6E9968ZJRW1`（reference 0200 keep）、RW-reburn `HQSN20261227003-ZB(CG)`/`6E9968ZJRW2`（reference 0200 reburn `new_device_sn=0220`）；三单 remarks 均 `I-09 TEST - DO NOT SHIP`；`rework_of_test_code=6E9968ZJ`、`rework_of_test_code_source=explicit`、`allow_retest=true`；RW1 item `identity_key=0200/claim_identity=0200/keep/retest`，RW2 item `identity_key=0200/claim_identity=0220/reburn/reburn`。
- **回填与幂等**（step6）：RW1/RW2 手工冒烟（test_id `i09-prod-keep-20261227-1`/`i09-prod-reburn-20261227-1`）均 `200 updated=1,deduped=0` → 重发 `200 updated=1,deduped=1`；负例 `NOPE-1` → `400 {"detail":{"code":1001,"message":"以下 SN 不属于该返工工单: NOPE-1"}}`。
- **平台真实 E2E**（22:42:12–22:45:17）：keep `6E9968ZJRW1` → 22:42:52 人工停止过程行 `3229d2ab-944`（stopped/f，随清理删除）+ 22:44:24 重跑 `d2552a69-07a`（completed/t）；reburn `6E9968ZJRW2` → 22:45:17 `7c977e9c-a52`（completed/t）；`rework_test_record` 共 5 行（手工冒烟 2 + 平台 3），`rework_wo_id` 全属 RW1/RW2（外溢 0）。
- **未变基线**：AATEKHP8 `6/187/21/6`、records 201、0200 stopped seq 201、0201 pending seq 202、AATEKHP8 task `58cb94d6` pending 22、`973192RW1` 保留；全程无 500。
- **清理**：克隆库预演（step11–step13，`idh_crm_i09_exec`）通过；VO_product2 22:51 批准后生产单事务清理 22:53:33–22:54:15（step16）：`rework_test_record 5`、`wo_sn_reference 2`、`production_test_task 3`、`work_order_audit_log 3`、`wo_line 3`、`wo_sn 1`、`work_order 3`，其余表 0，与预演一致；step17 复核 `remain_i09=0`、0220/0221 九表 0、表计数回基线（`work_order 29`/`wo_line 11`/`wo_sn 3463`/`wo_sn_reference 200`/`wo_sn_test_record 398`/`production_test_task 6`/`work_order_audit_log 73`/`wo_timeline_event 13`/`work_order_changes 4`/`wo_sn_aging_history 5`/`notification 250`/`approval_requests 33`/`rework_test_record 0`）、`973192RW1` 仅剩的 RW 码、I-09 三码/单/任务/记录 = 0。
- **上传日志与收尾**：容器 `/app/uploads/production_logs/` 下 `6E9968ZJRW1`（2 文件）与 `6E9968ZJRW2`（1 文件）已归档 `i09_upload_logs_6E9968ZJRW1_RW2.tar.gz`（sha256 `16fb505b…`）并从容器删除（step19–step21）；平台两个实例（8094/8095）已停、`idh_outbox=0`、无 active task/lease；生产 hf5 返工开关仍关闭（`rework.enabled=false`）。
- **证据**：`IDH_CRM/poe-team/docs/i09-evidence-20261227/exec_20261227/`（README、step1–step21；`final_evidence_20261227_225328.tar.gz` sha256 `eb665ece…`；`final_evidence_v2_20261227_225852.tar.gz` sha256 `9ec5d69a…`，含日志归档）。**I-09 PASS，已收口。**

### 7.15 I-05 同工位并发 409 隔离实例补跑 PASS（2026-12-27 23:10–23:12 +0800）

```
隔离实例：/tmp/i05_platform/src（git archive HEAD e6021d9 干净副本）+ uvicorn 127.0.0.1:8096
          + mock IDH 127.0.0.1:18096；ATHENA2_ROOT=/tmp/i05_platform/src
          PT_API_BASE=http://127.0.0.1:8096/api/v1 PT_OEM_TFTP_DIR=/tmp/i05_platform/oem_tftp
```

- **前置**：端口 8096/18096 先确认空闲（仅 8099 生产监听）；隔离配置仅写在 `/tmp/i05_platform/src/cfg`：工位 1 `ip=192.0.2.123`（TEST-NET-1 不可达，SSH 探测超时 → 任务确定性 `paused`）、`rework_config.json={"enabled": true}`、`idh_config.json` 指向 mock 18096、`production_config.json` `tftp.root=/tmp/i05_platform/tftp_root`、`audio.enabled=false`。**未打 8099 生产、未连真 IDH、未碰真板、未改仓库 config/数据**。
- **请求**：`POST http://127.0.0.1:8096/api/v1/interface/loop/tasks/batch`，body `req_create.json`（`station_nos=[1]`、`test_code=AATEKHP8RW1`、`wo_no=WO-20261227-I05`、`identity_policy=keep`、`flash_policy=no_flash`、`max_cycles=1`）；mock 返回返工单 `ready=true`、item `device_sn=HQDZTE0BFABBF0200`、`test_items` 带 `enabled=true`（test_options `{"chip_type_check": true}`）。
- **结果**：

| 占用态 | 首次 POST | 再次 POST 同工位 | detail（原样） | 409 后占用任务 |
|---|---|---|---|---|
| `paused` | 200 → 任务 `928b43034801`（SSH 超时后 23:11:03 `paused/waiting_sn`） | **409** | `工位 1 已被任务 928b43034801 占用（paused），请先停止或等待` | 列表仅 1 条，`hidden=0`、`updated_at=23:11:03` 未变 |
| `running` | 200 → 任务 `ef353a483f10`（`max_cycles=0`，`status=running`） | **409** | `工位 1 已被任务 ef353a483f10 占用（running），请先停止或等待` | 同上未替换/未改状态 |
| `pausing` | 调 `POST /tasks/ef353a483f10/pause` → `status=pausing` | **409** | `工位 1 已被任务 ef353a483f10 占用（pausing），请先停止或等待` | 同上未替换/未改状态 |

- **对照**：停止占用任务后再次 POST 返回 200（新任务 `7df7fc4574a0`，随后 stop），不永久锁死；3 次 409 均未产生新任务行、未把占用任务 `hidden`/状态改掉。
- **备注**：任务 1（`max_cycles=1`）`paused` 后 `POST /resume` 被预算守卫 409 拒绝（`08_resume_resp.json`，与 I-05 无关），故另建 `max_cycles=0` 任务 2 覆盖 `running`/`pausing`；任务 2 创建时按 `_replace_station_tasks` 把已停止的任务 1 置 `hidden=1`（`21_db_interface_loop_tasks.json`）。
- **收尾**：隔离 uvicorn 与 mock 已停，8096/18096 无监听，8099 生产仍在（`30_ports_after_stop.txt`）。
- **证据**：`docs/i05-evidence-20261227/`（`README.md`；请求 `req_create.json`/`req_create_running.json`；响应 `02_create1_resp.json`、`05_second_post_paused_resp.json`、`14_second_post_running_resp.json`、`16_second_post_pausing_resp.json`；列表/DB `06/07/10/17/20/21/29`；日志 `24_mock_requests.txt`、`25_uvicorn_log_tail.txt`；环境 `22_process_env.txt`、`30_ports_after_stop.txt`）。**I-05 PASS。**

---

## 8. 缺陷模板

```markdown
### [等级 P0/P1/P2] R-xx 标题
- 文件:行: backend/services/xxx.py:NNN
- 发现来源: 契约 / 单测 / 集成 / 真板用例编号
- 复现步骤:
  1. 环境/fixture: fx.xxx_payload(...)
  2. 调用: xxx(...)
  3. 观察: 实际输出/异常（贴 pytest 断言或日志）
- 期望: 依据文档章节 / PM 裁决原话
- 影响: 哪条矩阵用例失败、是否阻塞后续
- 证据: pytest 命令 + 摘要、或请求体/响应 JSON
- 状态: 待后端修复 / 已修复(commit) / 回归通过
```

分级口径：
- **P0**：生产流程回归、数据/身份写错（如 OEM 写错 DEVICE_SN、生产单被当返工单）、安全隐患；
- **P1**：返工 P1 功能未实现或契约不符，阻塞验收用例；
- **P2**：文档不一致、边界/展示问题、非阻塞增强。

---

## 9. 覆盖缺口与风险（当前）

0. **全部缺陷已修（D-REWORK-05/06/07 随 `822cfe6` 关闭；D-REWORK-04 已真板复验）**：R-10 `493b7df` + `58af56b`（DEVICE_SN ≤17 字节，oem_clear 与平台 create/claim 双侧校验）；R-11 `1157f4a` + `58af56b`（主机侧串行锁，per-uid + 可降级）；D-REWORK-01 `62b9847` + `58af56b`（root 主机锁路径）；D-REWORK-02 `62b9847`（reburn 新号自动回填放行，测试员 C-28 覆盖调度链）；D-REWORK-03 `4ba272e`（`interface_loop.API_BASE` 读 `PT_API_BASE`，隔离实例子测试不再落到 8099；C-29 已转 green）；D-REWORK-04 `ac31d2c` + `8b9a322`（SM13 reburn 回填 `sn` 用设备回读 SN0 / 快照兜底、`device_sn` 才是新号；C-28/C-30/C-31 覆盖；真板复验 task `cdf11f44dfd4` 通过）；D-REWORK-05 `822cfe6`（跨返工单冲突按其他单快照映射回 identity_key 再比对；C-32 覆盖 reburn→keep / reburn→reburn）；D-REWORK-06 `822cfe6`（keep 的 auto_fill guard 接受 `ref_sn0` claim/快照旧号，SN0 != DEVICE_SN 不再跳过；C-33 覆盖）；D-REWORK-07 `822cfe6`（`supersede_pending(id_sn or sn, ...)` 与 outbox 入队键一致；C-34 覆盖）；Q-01 `9f5c86b`（relabel 仅 SE13）；R-12 P2 环境/顺序污染（非返工）；P2-流程-01 单会话窗口（流程）。
1. **第 1/2 批已落盘并回归**：第 1 批 `492e4f7` + `8a91e08` + 契约 `7758c83`/`b2e75cb`/`fd01e41`；第 2 批 `549b2d4` + `91050a9`；R-01…R-08 已修复；C-20/C-21/C-22 green；四套 rework 测试第 2 批末 **75 passed**（7.4），第 3 批收尾后 **87 passed**（7.5），IDH 最终示例对齐 + Q-01 后 **98 passed + 1 xfailed**（7.6），自动回填调度调查 + C-28/C-29 后 **100 passed + 1 xfailed**（7.7，C-29 已随 `4ba272e` 转 green），`claim_identity` 对齐后 **101 passed / 0 xfailed**（7.8），D-REWORK-04 真板复验 + C-30/C-31 + `8b9a322` 后 **103 passed / 0 xfailed**（7.10），D-REWORK-05/06/07 修复 + C-32/C-33/C-34 去 xfail 后 **106 passed / 0 xfailed**（7.11，contract 47 + core 26 + loop 20 + oem 13），`2c1d097` + `e593002` 后 **118 passed / 0 xfailed**（7.12/7.13，contract 47 + core 30 + loop 23 + oem 13 + config 5）。产测码口径 `^[0-9A-Z]{4,32}$`。
2. **第 3 批 + 真板修复已落盘并回归**：`e9f2f32`（production 400 guard，I-10 green）、`89f4309` + `6745cc9` + `1157f4a` + `493b7df`（`set-device-sn` 单测 13 例 green；串行锁；DEVICE_SN 最长 17 字节）、`041ea4a`（boot1 patch 接线/claim_key）、`3c12ac9` + `271d732` + `729d2fe` + `9f5c86b`（relabel 置位时机/提示/Q-01）、`ff9c9a9`（版本预检告警）、`62b9847`（reburn 自动回填放行 + root 主机锁）、`58af56b`（主机锁按 uid 可降级 + 平台侧 new_device_sn ≤17）、Qt `0f7de8d`/`42b0b6f`/`f11d76c`/`5a28f83`/`309e553`、`4ba272e`（API_BASE 支持 `PT_API_BASE`）、`5befd22`（claim_identity 对齐）、`ac31d2c` + `8b9a322`（SM13 回填 sn 用 SN0/快照兜底，C-30）；四套 rework 测试 **98 passed + 1 xfailed**（7.6）；自动回填调度调查 + C-28/C-29 + `4ba272e` 后 **100 passed + 1 xfailed**（7.7）；`claim_identity` 对齐 + `5befd22` 后 **101 passed / 0 xfailed**（7.8），Round 3 隔离实例复验 + `ac31d2c` 后 **101 passed / 0 xfailed**（7.9），D-REWORK-04 真板复验 + C-30/C-31 + `8b9a322` 后 **103 passed / 0 xfailed**（7.10），D-REWORK-05/06/07 修复 `822cfe6` + C-32/C-33/C-34 去 xfail 后 **106 passed / 0 xfailed**（7.11）。
3. **上板调试**：Round 1 PASS（SM13 `set-device-sn`）；Round 2 PASS（SM13 keep+no_flash，task `ba054f3fbb2c`，B-01 green）；Round 3 初跑功能通过、回填被守卫跳过（D-REWORK-02/03 已修）；**Round 3 复验 PASS**（隔离实例 8098：keep/reburn 均 1/1、auto_fill 自动触发、reburn `claim_key=9038`/`relabel_required=0`、回填 `device_sn=9038`/`ref_sn=0038`），复验发现 reburn 回填 `sn` 误用新号 → 已修 `ac31d2c` + `8b9a322`，**真板复验（task `cdf11f44dfd4`）通过**：`sn=0038`、`device_sn=9038`、`ref_sn=0038`；**Round 4 PASS（2026-12-27 19:14–19:20）**：R4A keep+flash（task `603b0f0fe8f4`/`ce7fad86db57`）与 R4B reburn+flash（task `48cb42547ba8`）均 1/1、flash 成功、OEM bin 身份字段正确、SM13 `relabel=0`、回填字段正确，B-02/B-04 **PASS**；板子已恢复 0038。**R4C PASS（独立实例 8096/18096）**：B-01 SE13 keep（task `0136927d619c`，`device_sn=ref_sn=0200`、无 `sn`、`relabel=0`）与 B-03 SE13 reburn（task `19aa0968c1e8`，`0200→0201`、SN0/MAC 不变、`relabel=1`、回填 `device_sn=0201`/`ref_sn=0200`、无 `sn`，板子恢复 0200）均 1/1 PASS；B-01..B-04 全部 PASS。
4. **IDH 最终示例已部署并完成 I-09 真机联调（PASS，见 7.14）**：代码开发 15:03 最小示例 + 17:00 最终示例（IDH 855bd03/857bd03：`items[].identity_key`/`items[].claim_identity`/顶层 `rework_of_test_code_source`）已随 IDH P1（`650432a` → 迁移 `b4c5d6e7f8a9`）部署到真 IDH `127.0.0.1:18021`；2026-12-27 22:32–22:45 完成真 IDH 联调：keep `d2552a69-07a` / reburn `7c977e9c-a52` 均 completed/t、dedup=1、负例 400、AATEKHP8 `6/187/21/6` 与 0200/0201 未变；3 张测试单与 5 行 `rework_test_record` 已按 VO_product2 22:51 批准在 22:53:33–22:54:15 清理并复核 `remain_i09=0`（证据 `IDH_CRM/poe-team/docs/i09-evidence-20261227/exec_20261227/`，v2 包 sha256 `9ec5d69a…`）；fixture 已按最终示例更新（F2/F3/F4 + C-24/C-25），平台侧 claim_identity 对齐已由 `5befd22` 完成（C-26 转 green，见 7.8）；Q-01 relabel 口径见 C-27。
5. **真板状态**：B-01 PASS（SM13 Round 2 task `ba054f3fbb2c` + SE13 R4C task `0136927d619c`）、B-02 PASS（SM13 Round 4 R4A task `ce7fad86db57`）、B-03 PASS（SM13 Round 3 复验 task `cdf11f44dfd4` + SE13 R4C task `19aa0968c1e8`）、B-04 PASS（SM13 Round 4 R4B task `48cb42547ba8`）；B-01..B-04 全部 PASS；I-02/I-04（flash 组合级）随 B-02/B-04 覆盖；I-05（同工位 API 409）**PASS**（隔离实例 8096/18096，`paused`/`running`/`pausing` 三态均 409，见 7.15）；I-09（真 IDH 跨系统回填）**PASS**（见 7.14）。
6. **`rework.enabled` 开关已实现（`7.13`）**：`cfg/rework_config.json` 缺失/非法即关闭（默认）；关闭时返工单建任务 400、生产单不受影响；`test_rework_config.py` + 关闭用例覆盖。现场开启：`{"enabled": true}`。
7. **并发 409 维度**：按 PM 裁决只按 `station_ip`；`station_no` 不参与，矩阵 I-05 已按此写。
8. **IDH 官方示例新增字段的平台透传**（`items[].status/reason/replaced_by`、order `ready/reason/blocked_count`）已在 `91050a9` 落地并由 `test_rework_core.py` 覆盖；**最终示例新增 `identity_key`/`claim_identity`/`rework_of_test_code_source`** 的 fixture 断言见 C-24/C-25；平台侧 claim/burn/claim_key 改用 `claim_identity` 已由 `5befd22` 实现（C-26 转 green）。
9. **缺口**：`auto_fill_on_complete` reburn 放行（`62b9847`）无后端单测（测试员 C-28 已覆盖接口循环 reburn 完成→自动调度→回填链）；D-REWORK-03 已修 `4ba272e`（C-29 green）且隔离实例 Round 3 复验确认自动回填；D-REWORK-04 已修 `ac31d2c` + `8b9a322` 且真板复验通过（C-30/C-31 覆盖快照兜底与 SE13 省略 sn）；flash 路径 SM13 已测（B-02/B-04 **PASS**），SE13 真板路径已测（B-01 SE13 keep task `0136927d619c`、B-03 SE13 reburn task `19aa0968c1e8`，R4C **PASS**）；IDH 部署后真机联调（I-09）**已 PASS**（真 IDH 回填/dedup/负例/清理复核，见 7.14）；I-05（同工位 API 409）**已 PASS**（隔离实例 8096/18096，见 7.15）；`rework.enabled` 已实现并有用例（7.13）。C-26 已随 `5befd22` 转 green（见 7.8）；D-REWORK-05/06/07 已随 `822cfe6` 修复（C-32/C-33/C-34 转 green，见 7.11）；五套 rework 测试 **118 passed / 0 xfailed**（contract 47 + core 30 + loop 23 + oem_set_sn 13 + config 5）。
