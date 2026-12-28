# 按钮反馈改造：后端/接口影响核对（2026-12-28，只读）

> 目的：拿 product_test 的 P0（22 个）/ P1（10 项）清单逐条核对，确认是否
> 需要新增后端字段或接口。**结论：P0 全部 + P1 的 9/10 项不需要任何后端/接口改动；
> 仅 1 项（P1 回填结果确认框的“通过/失败数”）若要求精确条数需要加一个只读 preview 接口，
> 已单独列出等 VO_product2 拍板。**

## 1. 核对基线

- 源码：`hf7-wt`（现网 hf7 = `7fdf866`；B1 `bb7f37e`、B2 `c05e605` 均为 Qt-only 提交，未动 backend）。
- 现网 SE9 `10.80.40.34` `openapi.json` 共 174 条路径，下面清单涉及的端点全部存在（实测校验 `missing: NONE`）。
- 所有按钮的“处理中/成功/失败”反馈都是 Qt 本地状态（`runAction` 置灰+文案、`Toast`、`ConfirmDialog`），
  成功/失败文案来自现有响应的 HTTP 状态与 `detail`/`error`；**不需要新增响应字段**。

## 2. P0 清单（22 个）——全部零后端改动

| 页面 | 按钮 | 现有端点 | 所需反馈数据来源（现有） |
|---|---|---|---|
| Config | 保存测试选项 | `PUT /api/v1/config/profiles/{name}/test-options` | 本地勾选状态 |
| Config | 保存平台配置 | `POST /api/v1/idh/config` | 本地输入框（base_url/enabled/auto_fill） |
| Config | 保存工位配置 | `PUT /api/v1/production/stations` | 本地表格 |
| Config | 保存升级配置 | `POST /api/v1/system/update/config` | 本地输入框 |
| Config | 重新加载 AI 配置 | `POST /api/v1/ai/config/reload` | 无（Toast） |
| Production | 暂停（行内） | `POST /api/v1/production/loop/tasks/{id}/pause` | 行数据 |
| Production | 恢复（行内） | `POST .../resume` | 行数据 |
| Production | 取消（行内） | `POST .../cancel` | 行数据 |
| Production | 中止 | `POST /api/v1/production/flow/{id}/abort` | `m_flow`（flow_id） |
| Production | 刷新 | `GET /api/v1/production/loop/tasks` | 现有列表 |
| IDH | 回填结果 | `POST /api/v1/idh/fill` | 现有 `m_order`（wo_no/test_code） |
| IDH | 载入（历史行） | `GET /api/v1/idh/work-orders/{code}` | 现有 |
| Interface | 刷新（循环任务卡） | `GET /api/v1/interface/loop/tasks` | 现有 |
| Interface | 循环行 暂停/恢复/停止/不良品 | `POST /api/v1/interface/loop/tasks/{id}/{pause,resume,stop,failure-action}` | `m_loopTasks` 行数据 |
| Firmware | 卸载 | `POST /api/v1/firmware/import/umount` | 本地所选设备 |
| Firmware | 导入选中 | `POST /api/v1/firmware/import` | 本地勾选文件 |
| Firmware | 开始下载 | `POST /api/v1/firmware/import/remote` | 本地表单 |
| Firmware | 取消任务 | `POST /api/v1/firmware/import/jobs/{id}/cancel` | 本地 job_id |
| Aging | 集群 恢复监控 | `POST /api/v1/tests/cluster/{id}/resume` | 集群 id |
| Aging | 节点 启动 | `POST /api/v1/tests/{id}/start` | testId |
| Aging | 节点 停止 | `POST /api/v1/tests/{id}/stop` | testId |
| Aging | 节点 恢复 | `POST /api/v1/tests/cluster/{id}/resume` | 集群 id |

## 3. P1 清单（10 项）——9 项零后端改动，1 项待确认

| 页面 | 按钮 | 确认框要展示的关键字段 | 数据是否现有可得 |
|---|---|---|---|
| Production | 中止 | flow_id / 工位 / 当前步骤 | ✅ `m_flow`（现有） |
| Production | 取消（行内） | 任务名 / 工位 IP / 当前 SN | ✅ `m_tasks` 行数据（现有） |
| Production | 开始生产流程 | 工位号+设备 IP + SN + MAC + 固件版本 | ✅ 本地 `m_deviceIpEdit` / `m_stationNoEdit` / `selectedSn()` / `selectedMac()` / `m_firmwareCombo`（现有） |
| Interface | 停止测试/停止自动测试 | 当前测试 id / 已测台数 | ✅ 本地 `m_currentTestId` / `m_tested`（现有） |
| Interface | 循环行 停止 | 工位 / 当前 Device SN / 轮次 | ✅ `m_loopTasks` 行数据（现有） |
| Interface | 烧录 OEM | DEVICE_SN + MAC + 目标工位 | ✅ 对话框内 `snEdit`/`macEdit`/`ip`/`oemLine` 已有；**目标工位名**可用现有 `GET /api/v1/production/stations`（返回 `no/name/ip/enabled`）按 IP 映射，**无需新接口**（不取也可直接显示 IP） |
| Config | 立即更新（OTA） | 当前版本 → 目标版本 + 影响工位 | ✅ 现有 `GET /api/v1/system/update/status` 返回 `current_version`、`update.latest_version`、`active_tests`、`can_update`；`updateOtaUi()` 已收到该 JSON，只需把 `latest_version` 存成成员供确认框用（**不需新字段**）；影响工位= `active_tests`（或 `GET /production/stations` 的启用工位） |
| Config | 替换文件 | 目标 profile + 新文件名 + “旧文件无备份”警示 | ⚠️ 见 §4.2：确认框可展示现有信息并警示；**自动备份旧文件是后端行为，需另开**（非新增字段） |
| Aging | 节点 停止 | 节点 IP / 当前轮次 / 已运行时长 | ✅ `NodeUi`（`ip`/`round`/`temperature` 等）现有 |
| IDH | 回填结果 | 工单号 + 通过/失败数 + 写入目标 | ⚠️ 见 §4.1：工单号/写入目标（wo_no/test_code）现有；**精确“通过/失败数”需要只读 preview 接口或近似** |

## 4. 需要 VO_product2 拍板的点（不自行改后端）

### 4.1 P1「回填结果」确认框的“通过/失败数”（唯一需要新接口的点，二选一）

- 现状：`POST /api/v1/idh/fill`（无 `results` 时）在服务端调用 `_collect_results(wo_no)`
  （`backend/api/idh_api.py:317`，JOIN `oem_bindings b JOIN web_test_records r`，
  `batch='IDH-<wo>'`、`line`、`result='pass'`、`status IN ('completed','failed')`，按 SN 取最后一次）
  然后才把结果发给 IDH；**请求前客户端拿不到这份集合的条数**。
- 现有可得的近似值：`GET /api/v1/idh/work-orders/{test_code}` 返回每个 SN 的
  `interface`/`aging` 最新 `state`（PASS/FAIL/STOP），可算“预计 通过 X / 失败 Y”；
  但它按 `serial_number` 取最新 `web_test_records`，与 `_collect_results` 的 `oem_bindings` 范围
  可能不完全一致（例如有测试记录但未烧录绑定、或快照里没有的 SN）。
- **裁定（VO_product2 2026-12-28）：本轮选 A，零后端改动。**
  - **A（本轮采用，零后端改动）**：确认框显示“预计 通过 X / 失败 Y（按当前工单快照结果统计，以实际提交为准）”，
    数据取自现有 `GET /api/v1/idh/work-orders/{code}` 的 `items[].interface/aging.state`；
    不保证与实际提交条数逐条相等。成功 Toast 用 `POST /api/v1/idh/fill` 响应里的**实际条数**
    （`data.updated` / `message`），不用预估值。
  - **B（后续项，随下一次平台窗口；本轮不实现）**：新增只读 `GET /api/v1/idh/fill/preview`，
    复用 `_collect_results()`，不改任何写逻辑。接口形状（先记文档，待窗口实现）：

    ```text
    GET /api/v1/idh/fill/preview?test_code=<code>[&wo_no=<wo_no>]
    入参：test_code（必填，产测码）；wo_no（可选，缺省取 idh_config.wo_no 或由 test_code 反查）
    出参 200：{"code":0,"data":{
        "wo_no":"HQSN...", "test_code":"...", "line":"SE13",
        "count": <int>,          # = passed + failed，本次将回填的条数
        "passed": <int>,         # _collect_results() 中 passed=true 的条数
        "failed": <int>,         # passed=false 的条数
        "items": [{"sn":"...", "device_sn":"...", "passed": true/false,
                   "test_id":"...", "fail_items":[...]}]   # 与 _collect_results() 同序
    }}
    错误：400 缺 code / 参数非法；404 无该工单快照；无结果时 200 count=0 items=[]
    ```
    不新增写路径、不改 `/idh/fill` 行为。

### 4.2 P1「替换文件」的“旧文件无备份”

- `PUT /api/v1/config/profiles/{name}/oem` 直接覆盖 `cfg/oem/<filename>`，无备份、无版本；
  这是后端行为。Qt 确认框只能警示“覆盖后旧 OEM 配置不可恢复，请确认已备份”。
- **裁定（VO_product2 2026-12-28）**：服务端自动备份旧文件作为**独立后端项**排期，本轮不做；
  本轮仅 Qt 确认框警示。

### 4.3 非阻塞备注

- 「烧录 OEM」确认框的“目标工位”若需要工位名：在 `InterfacePage` 首次打开对话框时调
  `GET /api/v1/production/stations`（现有接口）按 IP 匹配 `name`；不取则显示设备 IP。两者都不需后端改动。
- 所有“处理中/失败”文案：`ApiClient` 对 HTTP 4xx/5xx 已返回 `HTTP <code>: <body>`（含 FastAPI `detail`），
  网络错误返回 `QNetworkReply::errorString()`；`runAction` 已按 `HTTP `/`JSON:`/其它 区分业务错误与网络错误，
  无需后端新增错误码。
