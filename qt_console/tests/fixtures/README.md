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

待平台重新部署 Q-01 修复后，可取一份 SM13 reburn `relabel_required=0` 的新样本替换。
