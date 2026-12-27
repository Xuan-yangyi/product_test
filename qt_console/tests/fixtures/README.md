# 返工任务详情真样本（只读走查用）

- `rework_task_detail_real.json`：Round 2 平台任务 `0c3865e46060`
  （`AATEKHP8RW2`，工位2-SM13，reburn + no_flash）在 **Q-01 修复（9f5c86b）之前**
  的 GET `/api/v1/interface/loop/tasks/{id}` 原样响应。
  - 该样本中 `relabel_required=1` 是修复前的历史行为；
  - Q-01 裁决后：SE13（标签=DEVICE_SN）reburn 才置 1，SM13（标签=SN0）保持 0；
  - 样本仅用于验证 Qt 任务详情对 `order_type/identity_policy/flash_policy/relabel_required`
    字段的展示逻辑，**不代表修复后的 SM13 期望值**。
- `production_task_detail_real.json`：同批生产任务 `045b73259c97`
  （`AATEKHP8`，工位1-SE13，`relabel_required=0`）原样响应，作为对照。
- `rework_sm13_reburn_detail_fixed.json`：Q-01 修复部署后的新样本（**平台隔离实例 + mock IDH 口径**）——
  2026-12-27 19:20 从 `127.0.0.1:18100`（2.2.27-hf4）只读获取的任务 `48cb42547ba8`
  （`WO-20261227-RW02`，`AATEKHP8RW2`，工位2-SM13，reburn + flash，Round 4A PASS，
  `oem_transfer_seen=1`、`total_pass=1`）。
  `relabel_required=0`（SM13 标签=SN0，不重贴），`claim_key=HQDZTM0BFABBG9038`（= 新 DEVICE_SN），
  `current_ref_sn=HQDZTM0BFABBG0038`（= 旧 SN/ref_sn），`current_device_sn=HQDZTM0BFABBG9038`。
  注意：生产 IDH（18021）仍是旧镜像（`/public/test/AATEKHP8RW2` 返回 404），
  这条任务的数据来自平台隔离实例 + mock IDH，**不是真 IDH 返回**；仅用于验证 Qt
  任务详情展示字段，不代表 IDH 联调样本。

- `rework_se13_reburn_detail_fixed.json`：Q-01 修复后的 SE13 reburn + no_flash 真样本（B-03，独占实例 8096）——
  任务 `19aa0968c1e8`（`WO-20261227-RW04`，`AATEKHP8RW4`，工位1-SE13，reburn + no_flash，
  `total_pass=1`）的 GET `/api/v1/interface/loop/tasks/{id}` 原始响应。
  `relabel_required=1`（SE13 标签=DEVICE_SN，reburn 必须重贴），`claim_key=HQDZTE0BFABBF0201`
  （= 新 DEVICE_SN），`current_ref_sn=HQDZTE0BFABBF0200`（= 旧 DEVICE_SN），
  `message=达到计划轮次 1；请重贴标签（新 DEVICE_SN=HQDZTE0BFABBF0201）`。
  截图：`reports/rework-qt-shots/task-detail-se13-reburn-relabel1.png`。
