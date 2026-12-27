# 返工单 P1 测试矩阵与缺陷模板（2026-12-27）

- 负责：代码测试员
- 依据：`docs/rework-order-development-20261227.md` 第 10 节 + PM 13:55 四项契约裁决 + PM 14:16 产测码口径（`^[0-9A-Z]{4,32}$`、可选 `rework_of_test_code`）
- 约束：只本地测试/本地提交，不部署、不动现场、不碰 SE9/SE13/SM13；真板用例只列清单不执行
- 状态：首轮 red 基线已跑（clean HEAD `fc5f4f7` 副本：28 例 → 8 passed / 20 failed / 0 error，见 7.1）；等后端第 1 批 commit hash 后重放 WIP 做 red→green

---

## 1. 测试资产与文件归属

| 文件 | 负责人 | 内容 | 当前状态 |
|---|---|---|---|
| `backend/tests/rework_fixtures.py` | 代码测试员维护（后端只读） | 唯一共享 fixture 模块：常量 + `FakeIdh` + `install_fake_idh` | untracked，待后端随第 1 批提交或由测试员提交 |
| `backend/tests/test_rework_contract.py` | 代码测试员 | 4 组响应 fixture 断言 + 归一化/认领/回填契约用例 | commit `cee8aba`：6 passed（纯 fixture）；契约用例待后端落盘后补（red 基线见第 7 节） |
| `backend/tests/test_rework_integration.py` | 代码测试员 | 四组合 mock 集成、同工位并发 409、outbox 补发 | 待写（依赖后端第 2 批 `interface_loop` 返工分支） |
| `backend/tests/test_rework_core.py` | 后端开发者 | 产测码/归一化/认领/回填/OEM 字段单测 | 未落盘 |
| `docs/rework-test-matrix-20261227.md` | 代码测试员 | 本文件 | 本次交付 |

共享 fixture API 冻结（不得自造不存在的符号）：
`production_payload / rework_se13_payload / rework_sm13_payload / fill_result_sample / FakeIdh / cfg_for / install_fake_idh`。

---

## 2. Fixture 矩阵（IDH 响应）

| # | Fixture | 来源函数 | 关键断言 | 对应用例 |
|---|---|---|---|---|
| F1 | production 旧单（无新字段） | `fx.production_payload(order_type=None)` | 无 `order_type/allow_retest/origin_wo_nos`；items 无 `new_device_sn`；8 位产测码；SE13 device-only 兼容 | `test_fixture_production_is_legacy_order_without_rework_fields` |
| F2 | rework / SE13 device-only | `fx.rework_se13_payload()` | `order_type=rework`、`allow_retest=true`、`sn_required=false`、`items[].sn=""`、`items[].device_sn` 必填、`new_device_sn=""`、11 位无连字符产测码、`origin_wo_nos` 去重且 `inherited_from_wo_no` 在其中 | `test_fixture_rework_se13_is_device_only_sn0_absent` |
| F3 | rework / SM13 SN0 | `fx.rework_sm13_payload()` | `order_type=rework`、`allow_retest=true`、`sn_required=true`、`items[].sn=SN0`、`items[].device_sn=""`（等板端回读） | `test_fixture_rework_sm13_uses_sn0_and_device_sn_empty` |
| F4 | rework / reburn | `fx.rework_se13_payload(reburn=True)`（SM13 reburn 同理填 `NEW_DEV_SM_*`） | 每行 `new_device_sn` 非空且 ≠ 旧 `device_sn`；旧 `device_sn` 保留追溯；`source_wo_no` 非空 | `test_fixture_rework_reburn_carries_new_device_sn` |
| F5 | 产测码长度/格式 | 常量 `fx.PROD_CODE/RW_CODE/RW_CODE_16` + 边界 4/32 位 | `^[0-9A-Z]{4,32}$` 下 4/8/11/16/32 位均合法；4 组 fixture 必备字段形状一致 | `test_test_code_lengths_and_format`、`test_all_fixtures_share_consistent_shapes` |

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

---

## 4. 集成矩阵（`test_rework_integration.py`，待后端第 2 批）

任务创建参数：`order_type`、`identity_policy`（keep/reburn）、`flash_policy`（flash/no_flash）；同工位按 `station_ip` 409。

| # | 组合 | 产品线 | 认领/身份 | 固件 | 预期行为（mock） | 关键校验点 |
|---|---|---|---|---|---|---|
| I-01 | keep + no_flash | SE13 | `claim_rework_item` 按 DEVICE_SN 命中；**不写 OEM**；读板端 OEM 校验 DEVICE_SN 在清单 | 不重启、不起 reboot 驱动、不清 ATFT、不开 TFTP 刷机 | 直接进入测试（12 步） | claim 状态流转；无 `_burn_device_sn_on_board` 调用；`flash_policy=no_flash` 时 `_auto_flash()` 不触发；回填省略 `sn` |
| I-02 | keep + flash | SM13 | 按 SN0 认领；OEM bin `SN0/MAC` 空、`DEVICE_SN=板上现号`（keep） | 清 ATFT → TFTP root 切 SM13 → 重启 → U-Boot 全量刷 | 刷机后 OEM 校验通过 → 测试（19 步） | OEM bin 解析：`SN=""`、`MAC0/MAC1` 零、`DEVICE_SN` 为原号；`relabel_required=0` |
| I-03 | reburn + no_flash | SE13（可牺牲板） | 目标 DEVICE_SN = `items[].new_device_sn`；走 `oem_clear.py set-device-sn` 改 boot1（备份→只改 0x20→回读校验→失败 restore） | 不刷机 | 测试键 = 新 DEVICE_SN；旧号保留追溯 | `relabel_required=1`（任务消息提示重贴标签）；回填 `device_sn=新号`、`ref_sn=清单旧号`（以 PM 口径为准）；`source_wo_no` 透传 |
| I-04 | reburn + flash | SM13 / SE13 | OEM bin `SN0/MAC` 空、`DEVICE_SN=new_device_sn` | 同 I-02 刷机路径 | 刷机后回读新号 → 测试 | OEM bin 解析 `DEVICE_SN==new_device_sn`；SE13 `relabel_required=1`；SM13 不重贴 |
| I-05 | 并发 409 | 任意 | 同 `station_ip` 已有 running/pausing/paused 任务时再建返工任务 | — | HTTP 409，detail 含占用任务 id 与状态；不替换在跑任务 | 复现现有 `test_station_occupied_guard.py` 路径；返工与生产任务互斥维度均为 `station_ip`（`station_no` 仅展示） |
| I-06 | IDH 不可达 | 任意 | `_request` 抛连接错误 | — | 结果入 outbox，任务不阻塞结束；`flush_outbox(force=True)` 补发成功 | `idh_outbox` 行出现且最终 `sent` |
| I-07 | 创建校验 | reburn 缺 `new_device_sn` | 返工单 reburn 任一 item `new_device_sn` 为空 | — | 创建任务被拒绝（400/ValueError），不落任务行 | 校验在 `create_batch`/`InterfaceLoopTask.create` |
| I-08 | 版本预检告警 | no_flash + 版本落后 | 板端 `bm_version` 落后目标版本 | — | 任务告警不阻塞（warning） | 日志/state warning 含版本差异 |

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

## 6. 真板用例清单（只列不执行，现场冻结）

> 以下仅登记，等 PM 解冻并指定可牺牲板后执行；本阶段不访问 SE13/SM13/SE9。

| # | 板/线 | 组合 | 前置 | 步骤要点 | 通过标准 | 证据留存 |
|---|---|---|---|---|---|---|
| B-01 | SE13（现网可用板） | keep + no_flash | 工单已建返工码、清单含该板 DEVICE_SN；板端 OEM 有 SN/MAC | 建任务 → 认领命中 → 不写 OEM → 直接跑 12 步 → 回填 | 12 步通过；DEVICE_SN/SN0/MAC 不变；IDH 回填含 `device_sn/ref_sn` 无 `sn`；`interface_loop_runs` 有记录 | run JSON、IDH 响应、板端 `read_oem.sh` 前后对比 |
| B-02 | SM13（现网可用板） | keep + flash | 工单 `items[].sn`=SN0；固件包已 apply | OEM bin 生成校验 → 清 ATFT → 刷机 → 19 步 → 回填 | OEM bin `SN0/MAC` 全空、`DEVICE_SN` 不变；刷机成功；19/19；`relabel_required=0` | OEM bin 十六进制、U-Boot 日志、run JSON |
| B-03 | 可牺牲板 | reburn + no_flash | 备份当前 boot1 512B 到 `backups/oem/` | `oem_clear.py set-device-sn --value NEW --yes` → 回读校验 → 跑测试 → 验证 restore | 仅 DEVICE_SN(0x20) 变；SN0/MAC 不变；回读==NEW；失败可 restore；SE13 `relabel_required=1` 提示重贴标签 | 备份文件、前后 512B diff、回读输出、run JSON |
| B-04 | 可牺牲板 | reburn + flash | reburn 清单每行有 `new_device_sn` | OEM bin 填新号 → 刷机 → 回读新号 → 测试 → 回填 | OEM bin `DEVICE_SN=NEW`；刷机后回读一致；测试键=新号；旧号保留追溯 | OEM bin、U-Boot 日志、读回输出、run JSON |

---

## 7. 首轮 red 基线（commit `cee8aba`，后端第 1 批未落盘）

在本地 probe 与契约用例草稿上观察到的当前缺口（均为「待实现」类，非生产回归）：

| 缺陷号 | 等级 | 文件:行 | 现状 | 期望 | 复现 |
|---|---|---|---|---|---|
| R-01 | P1 | `backend/services/idh_service.py:385-393` | `normalize_test_code` 正则 `[0-9A-Z]{8}`，11/16 位返工码抛 `ValueError("产测码为 8 位字母数字")` | 按 `^[0-9A-Z]{4,32}$` 放宽（PM 14:16；生产码仍 8 位） | `python -c "from backend.services import idh_service; idh_service.normalize_test_code('AATEKHP8RW1')"` |
| R-02 | P1 | `backend/services/idh_service.py:438-480` | `_canonical_items` 只保留 `sn/device_sn/mac0/mac1`，丢弃 `order_type/allow_retest/origin_wo_nos/new_device_sn/source_wo_no/source_status` | 透传返工字段（文档 6.2） | `_canonical_items({'order_type':'rework','sn_required':False,'items':[{'device_sn':'DEV1','new_device_sn':'NEW1'}]})` 无 `new_device_sn` |
| R-03 | P1 | `backend/services/idh_service.py:1244-1265` | `_normalize_order_data` 不输出 `order_type/allow_retest/origin_wo_nos/inherited_from_wo_no/rework_of_test_code` | 旧单默认 `production`/`false`/`[]`；返工单原样透传 | mock `_request` 返回 F1/F2 后调 `fetch_work_order` |
| R-04 | P1 | `backend/services/idh_service.py:880-953`（无 `claim_rework_item`） | 仅 `claim_work_order_sn_value`，passed 恒 `already_passed`；无返工认领入口 | 新增 `claim_rework_item(test_code, wo_no, line, device_sn, sn0="", task_id="", allow_retest=True)`；`allow_retest=True` 允许 passed 重测 | `hasattr(idh_service, 'claim_rework_item') is False` |
| R-05 | P1 | `backend/services/idh_service.py:1625-1640` | `fill_results` 在 `sn` 为空时 `continue` 跳过；payload 只发 `sn/passed/result/fail_items/test_type`，无 `device_sn/ref_sn` | SE13 无 `sn` 时按 `device_sn/ref_sn` 发出；SM13 三项都带（PM 13:55 裁决） | 调 `fill_results([{'device_sn':'DEV1','ref_sn':'DEV1','passed':True}])` 抛「结果中缺少有效 SN」 |
| R-06 | P1 | `backend/services/idh_service.py:343-360` | `_request` 对所有非 429 HTTP 错误统一 `RuntimeError("IDH 返回错误：...")`；409 未区分 | 409 视为幂等成功返回 `{"updated":0,"duplicate":True,...}`（PM 13:55 裁决） | 本地 HTTP stub 对 `POST .../sn` 返回 409，`fill_results` 抛 `RuntimeError` |
| R-07 | P1 | `backend/services/production/oem_text.py:55-71` | `line_fields` 签名无 `preserve_identity`；SM13 分支 `default_fields(sn, sn1, mac0, mac1)` 写 SN/MAC | 增加 `preserve_identity`：SN0/MAC 留空、`DEVICE_SN` 填目标值（reburn 时填 `new_device_sn`） | `inspect.signature(line_fields)` 无 `preserve_identity` |
| R-08 | P2 | `backend/services/interface_loop.py:1103-1109`、`1890-1966`；`backend/api/interface_loop_api.py:25-38` | 无 `order_type/identity_policy/flash_policy/relabel_required` 字段；`_claim_item` 固定顺序领号 | 第 2 批：任务表四列 + 返工认领 + no_flash 不重启/不清 ATFT | 检查 `InterfaceLoopBatchReq` 与 `ensure_tables` 列 |
| R-09 | 已关闭 | `docs/rework-order-development-20261227.md` 5.2 / 6.3 / 6.10 | 已由 PM 13:55 裁决、PM 三节已同步（5.2 拆 SM13/SE13 两例，6.10 写 device-only+409，6.3 改 4–32） | — | 无需复现 |

> 当前无 P0：返工功能未部署、开关未开，生产流程路径未被改动。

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

1. **后端未落盘**：R-01…R-07 全部待第 1 批 commit；契约用例 C-01…C-19 当前预期 red，待 commit hash 后转 green 并留证据；产测码口径已由 PM 14:16 统一为 `^[0-9A-Z]{4,32}$`。
2. **第 2 批未开始**：集成矩阵 I-01…I-08 依赖任务表四列 + `interface_loop` 返工分支，暂无法执行。
3. **IDH 真机未联调**：代码开发端响应示例未到（429 中断），当前全部按文档 + PM 裁决 mock；真机联调需部署后另开窗口。
4. **真板冻结**：B-01…B-04 只登记不执行；reburn 依赖可牺牲板（PM 协调）。
5. **`rework.enabled` 开关**：文档 11 节要求默认关闭；测试需加「开关关闭时返工任务被拒/不生效」用例（待后端确认开关落点后补）。
6. **并发 409 维度**：按 PM 裁决只按 `station_ip`；`station_no` 不参与，矩阵 I-05 已按此写。
