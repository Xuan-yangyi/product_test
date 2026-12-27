# 返工任务详情走查 fixture（只读快照）

数据来源：2026-12-27 对 Round 2 独立平台（`http://127.0.0.1:18099/api/v1`）
的只读 `GET /interface/loop/tasks/{id}` 响应原样保存，未修改平台数据。

| 文件 | 来源任务 | 说明 |
|---|---|---|
| `rework_task_detail_real.json` | `0c3865e46060`（AATEKHP8RW2，工位2-SM13，rework/reburn/no_flash） | **历史样本**：取自 Q-01 修复（commit `9f5c86b`）并重新部署之前。当时后端 `_mark_relabel_required` 对 SM13 reburn 也置了 `relabel_required=1`，与 D6「SM13 标签=SN0，不重贴」不符；Q-01 已裁决并修复：仅 SE13 reburn 置 `relabel_required=1`，SM13 reburn 保持 0。重新部署后应取一份 SM13 reburn `relabel_required=0` 的新样本替换本备注并补截图。 |
| `production_task_detail_real.json` | `045b73259c97`（AATEKHP8，工位1-SE13，production） | 生产任务对照样本（不显示返工字段与重贴标签提示）。 |

Qt 侧只按后端下发的 `relabel_required` 字段显示，不按产品线推断：
- `relabel_required=1` → 显示「重贴标签：需要」+「请重贴标签（新 DEVICE_SN=…）」；
- `relabel_required=0` → 显示「重贴标签：不需要」，不出现重贴提示。
