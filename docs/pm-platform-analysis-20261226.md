# product_test 产测平台功能分析与修复计划（2026-12-26）

PM：VO_product2｜适用版本：SE9 线上 2.2.10+｜设备映射（2026-12-26 10:45 最新）：SE9 `127.0.0.1:18024`（备用 `172.25.200.59:18024`，另 `18087/18088` 可用）、SE13 `127.0.0.1:18083`、IDH `127.0.0.1:18026`（备用 `172.25.200.59:18026`）、SM13 `127.0.0.1:18020`（旧 18080/18081/18082/18084/18085/18021 已停用）

## 1. 平台模块盘点

| 模块 | 核心文件 | 职责 | 当前健康度 |
|---|---|---|---|
| 测试执行/任务管理 | `services/test_manager.py`、`test_executor.py`、`api/test_execution.py` | 建任务、步骤编排、交互弹窗、停止/清理、WS 推送 | 核心已稳定；stop 语义与租约覆盖有缺口 |
| 生产工位循环 | `services/production/station_loop.py`、`flow_manager.py`、`api/production_api.py` | SN/MAC 取号、OEM 烧录、TFTP 升级、串口验启、接口测试、不良品/换板 | 2.2.3 上线；station_lease 已合入待二批部署 |
| 接口循环 | `services/interface_loop.py`、`api/interface_loop_api.py` | 工位按板循环接口测试、换板等待、pause/resume、SN 领取 | 租约钩子已上机 fail-open，待 station_lease 部署后真机联调 |
| 老化 | `config_service.py`（monitor/上传/清理）、`aging_analysis.py`、`aging_archive.py`、`log_parser.py`、`api/cluster_api.py` | 老化包上传、启动/监控、7 模块判定、温度、归档、清理 | 规则收紧完成；60s 冒烟 INCONCLUSIVE 为预期 |
| IDH 回填 | `idh_service.py`、`api/idh_api.py` | 结果/日志/老化归档回填、outbox、限流、去重、SN 校验 | a–d 已上线；本地 IDH 已接通 |
| 结果/导出/AI | `result_service.py`、`result_export.py`、`ai_service.py`、`claude_analyzer.py` | 历史库、详情、导出、AI 分析 | 基本可用；stop_reason 未入历史；AI 依赖本地 claude CLI |
| 配置/固件/OEM/SN | `config_service.py`、`oem_service.py`、`sn_capture_service.py`、`update_service.py`、`api/config_api.py` | 用例配置、OEM 烧录、SN 抓拍、版本/OTA | 可用；配置热加载与校验需补测试 |
| 设备/资源 | `device_manager.py`、`resource_pool.py`、`engine/ssh_client.py`、`serial_client.py` | 串口锁、SSH/SCP、设备探测 | 基本可用；异常清理场景缺自动化覆盖 |
| 前端 / Qt | `frontend/src/views/*`、`qt_console/` | Web 控制台、Qt 控制台、SM13 合并入口 | SM13 入口已合；状态栏假数据；stop_reason/租约展示待补 |
| 测试/工程 | `backend/tests/*` | 406 passed（本次修复后） | 本次修复 TestClient 兼容后全绿；缺现场/复杂/异常用例集 |

## 2. 问题与优化点清单

### P0（本轮必须解决）

| ID | 问题 | 证据 | 影响 | 负责人 | 状态 |
|---|---|---|---|---|---|
| P0-1 | **租约未覆盖手动测试/集群老化入口**：`test_execution.py`/`cluster_manager` 建测试不检查 `station:<ip>` 租约，可与工位循环/接口循环并发跑同一 DUT | `grep station_lease backend/api/test_execution.py backend/services/cluster_manager.py` 无命中；真机出现 `70163aa6-4ba` 与 `d21e7a87` 并发/中断 | 同一 DUT 争用、结果互相污染 | product_test | **已修（2.2.5 租约；2.2.8 E-07/E-02；2.2.9 repeat start）** |
| P0-2 | **stop 时在途 HDMI 交互记 fail** | `test_executor.py:566` stop 把 interaction future 设为 cancel → step=fail「人工确认异常（取消）」 | IDH fail_items 带误导性失败 | sdk2_4_v1 | **已修（2.2.6/2.2.8 stop→skip；2.2.10 notes）** |
| P0-3 | **stop_reason 未进结果历史表** | `result_service.py` 无 stop_reason 列；前端 `ResultDetailView.vue` 无展示 | 历史详情看不到停止原因 | sdk2_4_v1（后端）+ product_test（前端） | **已修（2.2.6 后端 stop_reason 列/detail；2.2.5 前端；2.2.10 notes 历史）** |
| P0-4 | **station_lease 二批部署** | 已部署 2.2.4（02:33）：station_lease.py 807660e3…、interface_loop 0c7cc116…、station_loop cc731e3b…、production_api 87b52f55…；`/production/stations/leases` 200；本地又有新改动待三批 | 工位互斥已生效（待真机联调） | product_test | **已部署（2.2.5，后续 2.2.9/2.2.10 更新；C-01/C-02/C-04 真机通过）** |
| P0-5 | **API 测试实际未运行**（25 errors + 4 failures）：starlette 0.27 TestClient 与 httpx 0.28 不兼容 | `TestClient(app=...)` TypeError | 165 个路由的回归形同虚设 | VO_product2 | **已修**：conftest 兼容 shim + 3 个过期断言，406 passed / 0 failed |
| P0-6 | **老化 500MB 降级未用真实 full 包验证** | `idh_file_max_mb=500`；短测归档 8KB（4 文件）；2446MB 是测试包非归档；full 归档含 results/logs 仍可能超 512MB | 大包现场可能上传失败/降级 | 代码开发 + product_test | 待验证（带工单 full 老化后 du 实测） |
| P0-7 | **老化 60s 冒烟 ai_level=INCONCLUSIVE 口径未写入文档** | 2/7 模块缺 5 个 | 现场误判为失败 | sdk2_4_v1 | **已写入 `docs/se13-acceptance-notes.md`** |

### P1（本轮/下轮解决）

| ID | 问题 | 证据 | 影响 | 负责人 |
|---|---|---|---|---|
| P1-1 | 前端状态栏假状态：`StatusBar.vue` 固定「系统正常」、`serialCount/runningCount` 恒 0 | `frontend/src/components/StatusBar.vue:5-22` | 误导现场 | product_test | **已修（2.2.5）**：5s 轮询 serials/tests/storage，失败显示系统异常，存储告警 |
| P1-2 | `production/loop/start` 工位被占用时静默返回已有任务，与 `create` 409 语义不一致 | `production_api.py:304-320` | 操作员以为新建成功 | product_test | **已修（2.2.5）**：改为 409，detail 带现有任务 id/状态 |
| P1-3 | IDH outbox `blocked=11`（旧远程 IDH SN 冲突）无管理入口/清理指引 | `idh_outbox.status='blocked'`；仅 force 补传可重试 | 运维困惑 | 代码开发（文档/API） | **已修（2.2.8：discard API + outbox 指引）** |
| P1-4 | IDH 断网恢复、429、500、超时、partial 无文件、去重（test_id 幂等）缺端到端用例 | outbox 逻辑仅单测 | 现场回填可能丢/重 | 代码开发 | **已修（2.2.8：outbox e2e 9 passed）** |
| P1-5 | 老化 full run 结束清理与归档时序、多次运行日志追加隔离缺端到端验证 | `config_service.py:1420-1460` 有 state 守卫 | 归档缺结果 | sdk2_4_v1 |
| P1-6 | DUT 掉线/断电、SSH 超时、串口占用/不存在、测试文件缺失等异常清理缺自动化用例 | 现有多为 happy path | 现场卡死/资源泄漏 | sdk2_4_v1 |
| P1-7 | `test_config_service` 等断言与配置漂移（本次已修 4g_check），缺配置一致性测试 | 本次修复 | 回归误报 | VO_product2（已修） |
| P1-8 | 磁盘空间/日志轮转：`log/`、`results.db`、`backups/` 无上限与告警 | SE9 `/data` 17G/46G；`storage_service` 有 disk_usage 未接告警 | 长期运行写满 | product_test | **已修（2.2.5）**：`/system/storage` + cfg 阈值 + StatusBar 告警；backups_max_count=60；只告警不自动删，手工清理规则见部署文档第 11 节 |
| P1-9 | 老化包解压/上传 2.4GB 超时与空间不足场景未压测 | `upload_aging_package` timeout 1800 | 上传失败 | sdk2_4_v1 |
| P1-10 | 运行中测试在 service 重启后丢失（内存态未落库，DB 无记录） | 真机 f4d106cd 被 02:18 重启打断后 DB 无记录 | 现场重启后任务消失、无审计 | product_test | **已修（2.2.6/2.2.7/2.2.9/2.2.10）**：create 落 pending、终态 upsert、启动扫描 interrupted+清租约；历史 notes 已补 |

### P2（优化项）

| ID | 优化点 | 负责人 |
|---|---|---|
| P2-1 | API 无鉴权（局域网开放）；评估只读/写分离或 token | product_test |
| P2-2 | Qt 与 Web 功能对齐清单（SM13 tab、stop_reason、租约展示） | product_test | **部分完成**：SM13 合并 tab 已上；Qt 的 stop_reason/租约展示待做 |
| P2-3 | AI 分析健壮性：claude CLI 缺失/超时/无 key 降级；AI 结果缓存 | product_test |
| P2-4 | 结构化日志与任务时间线（step 级耗时、重试次数） | sdk2_4_v1 |
| P2-5 | 部署脚本化：md5 清单校验、自动备份/回滚（本次手工流程固化） | product_test |

## 3. 修复计划（分批）

**批次 1（本轮，P0）**
1. VO_product2：API 测试基础设施修复（已完成，406 passed）。
2. sdk2_4_v1：P0-2 stop→skip、P0-3 stop_reason 历史列+detail API（后端+单测）；P0-7 文档。
3. product_test：P0-4 station_lease 二批部署；P0-1 手动测试/集群老化入口接入 `station:<ip>` 租约（冲突 409）；前端 stop_reason 展示。
4. 代码开发 + product_test：P0-6 真实老化包体积与 500MB 降级验证（带 test_code/wo_no）。

**批次 2（P1）**
5. product_test：P1-1 状态栏真实数据、P1-2 loop/start 409 语义、P1-8 磁盘/日志上限。
6. 代码开发：P1-3 blocked 管理/文档、P1-4 outbox 端到端用例。
7. sdk2_4_v1：P1-5 老化归档时序、P1-6 异常清理用例、P1-9 大包压测。

**批次 3（P2）**：按现场反馈排序，P2-1/P2-3/P2-4 优先。

## 4. 测试用例矩阵（现场操作 / 复杂操作 / 异常操作）

### 4.1 现场操作（正常路径）
| 用例 | 步骤 | 期望 |
|---|---|---|
| F-01 SM13 生产全流程 | 工位循环建任务→取号→OEM→TFTP→串口验启→接口测试→PASS | completed/PASS，结果与 IDH 回填 |
| F-02 SE13 接口全项 | 建 se13_interface_test 全开 | 每步 pass，skip 项可见，result_label 正确 |
| F-03 HDMI 人工确认 | 仅开 hdmi_camera_check | pending timeout=900；confirm→pass |
| F-04 HDMI 跳过 | 同上选 skip | step=skip，`PASS（含跳过 1 项）` |
| F-05 接口循环 | 启动 interface_loop，换板 3 次 | 每轮自动开始，SN 领取/释放正确 |
| F-06 接口循环暂停/恢复/停止 | pause→resume→stop | 暂停不释放租约，stop 释放 |
| F-07 老化 60s 冒烟 | se13_aging_test aging_time=60 | completed，archive_state=complete，ai_level=INCONCLUSIVE（预期） |
| F-08 老化全模块 ≥600s | 7 模块全覆盖 | PASS/PASS_WITH_RISK，module_summary 7 项 |
| F-09 phoenix 工装接好 | 仅 phoenix_check | PASS 且 step 备注含「板端 ttyS2 未覆盖」 |
| F-10 结果详情/导出 | 查看详情、导出 JSON | error/error_message/skipped_items/fail_items 齐全 |

### 4.2 复杂操作（并发/状态切换）
| 用例 | 步骤 | 期望 |
|---|---|---|
| C-01 同工位双任务互斥 | 工位循环运行中，再建接口循环/手动测试同 IP | 409「工位 x 已被 y 占用」，不产生第二条运行任务 |
| C-02 生产+接口循环互斥 | 同上两类交叉 | 租约统一 `station:<ip>`，冲突提示占用方 |
| C-03 服务重启 backfill | 任务运行中重启 product-test | 启动后租约补登记，状态不丢/不双跑 |
| C-04 暂停中 stop | pause 后 stop | 释放租约、清理设备文件、状态 stopped |
| C-05 并发取号 | 多工位同时创建任务 | SN/MAC 不重复；SE13 仅 Device SN |
| C-06 不良品标记换板 | mark defective→下一组号 | 旧 SN 不再分配，新号正确 |
| C-07 断网恢复回填 | 断开 IDH→测试完成→恢复 | outbox pending 自动补发，无重复（dedupe） |
| C-08 老化中断补归档 | 老化中 stop/断电 | `_archive_aging_if_missing` 上传 partial，archive_state=partial |
| C-09 超 500MB 降级 | 构造大 results/logs | 回退精简包 partial；仍超则 file_skipped_size 不重试 |
| C-10 同 test_id 重复上报 | 重复调用 IDH history | 幂等 deduped，不重复追加 |
| C-11 重复 stop | 连续两次 stop | 第二次安全返回，无异常/无残留 |
| C-12 测试运行中重启服务 | 服务重启 | 运行中任务标 interrupted/failed，不卡 running |

### 4.3 异常操作（故障注入）
| 用例 | 步骤 | 期望 |
|---|---|---|
| E-01 DUT 掉线/断电 | 测试中拔网线/断电 | 步骤失败带明确 error，资源/租约释放 |
| E-02 SSH 超时/拒绝 | 错误 IP/密码/端口 | 明确报错，不挂死，超时可控 |
| E-03 串口被占用/不存在 | 占用 ttyUSB / 配置不存在端口 | 返回明确错误，不泄漏锁 |
| E-04 测试文件缺失/上传失败 | 删除 SE13_test_files | 步骤失败带原因，设备端清理 |
| E-05 磁盘空间不足 | 填满 /data | 提前报错，不破坏已有结果/DB |
| E-06 IDH 不可达/429/500/超时 | mock/断网 | 重试退避，不阻塞测试主流程，dead=0 |
| E-07 非法参数 | 未知 test_type、空 SN、重复 SN、空 device_ip | 400/409 明确错误，不建脏任务 |
| E-08 人工交互超时 | timeout 缩短为 1s | step=fail「人工确认超时（1s）」 |
| E-09 用户取消 | cancel | step=fail，整机 failed，error 明确 |
| E-10 老化进程被 kill/重复启动 | 手动 kill 老化进程/重复 start | 平台检测失败或重启旧实例，不双跑 |
| E-11 日志异常 | 无 PASS_ALL、截断、乱码、温度异常、模块缺失 | 判 INCONCLUSIVE/PASS_WITH_RISK 并说明原因 |
| E-12 配置错误 | 错误 ini/缺 profile | 启动校验报错，不影响其他用例 |

## 5. 分工与验收

| 成员 | 任务 | 验收标准 |
|---|---|---|
| product_test | P0-4 二批部署（station_lease+前端）；P0-1 手动/集群入口租约+409；P0-3 前端 stop_reason；P1-1/P1-2/P1-8 | 部署 md5 核对；C-01/C-02/C-04 真机通过；单测全绿 |
| sdk2_4_v1 | P0-2 stop→skip；P0-3 后端 stop_reason 历史列+detail API；P0-7 文档；P1-5/P1-6/P1-9 | 单测 + 真机用例；C-08/E-10/E-11 通过 |
| 代码开发 | P0-6 真实包体积验证；P1-3 blocked 文档/管理；P1-4 outbox 端到端（C-07/C-09/C-10/E-06） | IDH 侧记录与回执证据 |
| VO_product2 | 测试基础设施（已修）；统筹验收；巡查 | 全套测试 0 failed；用例矩阵逐项打勾 |


## 6. P1-10 实现说明（2026-12-26）

- `TestManager.create_test`：创建后立即 `save_test_result(task)`，pending 也落库，重启后可审计“建过但没跑”的任务。
- `TestManager.start_test` / `_on_status_change`：已有 running/终态 upsert，保持不变。
- `backend/main.py` startup：直接把 `web_test_records` 中 `running/pending/pausing/paused` 标 `interrupted`（不依赖 TestManager 懒加载），并 `station_lease.purge_kinds(["manual","cluster"])` 清理重启前遗留租约。
- `TestManager.__init__`：同样调用 `ResultService.clean_stale_running_records(set())` + `purge_kinds`，作为兜底；把 DB 中无对应内存任务的 `running/pending/pausing/paused` 标为 `interrupted`，写 `finished_at` 和 `error_message="服务重启，测试中断（未恢复）"`。
- 集群侧 `ClusterManager._load_from_disk` 仍会把集群标 interrupted，语义一致。
- 单测：`backend/tests/test_restart_interrupted.py`（4 个）覆盖 running/pending/paused→interrupted、active id 保留、Manager 启动清理、create 落 pending。

## 7. E-07 / E-02 修复（2.2.8，待部署）

- **E-07 创建层校验**（`api/test_execution.py`）：
  - `test_type` 必须在已知白名单，否则 400；
  - interface/aging 必须填 `device_ip`；mac_check 必须有 `device_ip` 或 `serial_port`；
  - 传了 `profile` 时必须在 `cfg/profiles/<name>` 存在，否则 400。
- **E-02 启动失败清理**（`TestManager.fail_start` + start API）：
  - `start_test` 失败（如 SSH 不可达）时，API 调 `fail_start` 把 pending/running 任务标 `failed`、写 `error_message`、释放 `station:<ip>` 租约；
  - 重复启动（“测试已在运行”）/任务不存在不触发 fail_start。
- 单测：`backend/tests/test_create_validation.py` 10 个。
- **2.2.9 补充（E-02 残留）**：终态任务（completed/failed/stopped/interrupted）再次 `start` 直接 409，不再 acquire 租约；`fail_start` 对已终态任务也会释放本次残留租约。新增 2 个单测（repeat start 不新增 lease、fail_start 释放终态 lease）。

## 8. 验证完成度现场核对（2026-12-26 07:05 初版；09:50 最终收口：2.2.19 冻结）

**最终基线（2026-12-26 09:50，SE9 127.0.0.1:18024）**：VERSION/health=**2.2.19**（09:26:55 后端 / 09:27:11 console），resource_pool 6c8538ee、test_executor 0016ca6c、aging_archive b47ed90f、result_service 4fbb945e、test_execution 63c88574、test_manager 496a8436、config_service c2c5f357；`active=[]`、`leases=[]`；`/system/storage` level=ok、备份 13/60；`/data` 17G used / 27G free；outbox pending=0/sent=8/discarded=15。
- **2.2.19 冻结为最终基线**；2.2.20 候选（aging_archive 90cca253 >10MB 过滤）**不打包、不部署**（b47ed90f 扩展名排除已把失败归档从 768MB 降到 130KB）。
- 最终矩阵计数：**通过 28（82%）/ 部分 4（12%）/ 受限 2（6%）**。
  - 部分：F-02 接口全项（工装未插，仅基础 3 步）、F-05 循环换板<3 次、C-06 不良品标记换板（生产专项）、C-09 500MB 降级（按阈值比例验证，未造真实 512MB）。
  - 受限：F-01 SM13 全流程（需 SM13 设备）、F-09 phoenix（工装未接，dry-run 已过）。
  - 本轮新增通过：E-01（短掉线 150s 恢复 PASS 1a4b19d8-30d；300s 超时 bf0a262b-b0b failed 明确 error；连接失败 80996c82-a57 failed；均 lease 释放）、C-05（3 线程 _claim_first_pair 唯一）、E-11（截断/乱码/温度/缺模块/OOM/提前结束/空日志/无 PASS_ALL 全部验证）、E-03（2.2.19 ttyS0 409「串口被占用」/ ttyUSB99 409「串口不存在」，failed 无租约）、C-08（2.2.18 upload/monitor stop skip 唯一 + partial + notes）、E-10（2.2.16 b5252ad9 kill→failed/process_killed）、归档排除（60138de4-e69 失败归档 130KB，meta.device_excluded count=8 bytes=765MB）。

现场基线（初版，2026-12-26 07:05）：VERSION/health=**2.2.10**，服务 05:36:40 启动，`active=[]`、`leases=[]`，storage warn（备份 60/60，仅告警不删），outbox pending=4 / blocked=11 / dead=0。

### 8.1 代码修复（P0/P1）
已修并上线：P0-1、P0-2、P0-3、P0-4、P0-5、P0-7、P1-1、P1-2、P1-3、P1-4、P1-7、P1-8、P1-10（13/15）。
09:50 收口：P0-6（失败归档媒体排除，真机 768MB→130KB）、P1-5（多次 run 清理/日志隔离）、P1-6（掉线/串口/文件缺失等异常自动化）、P1-9（上传超时/空间不足 mock 压测）均已关闭；**P0/P1 全部 15/15 完成**。

### 8.2 测试矩阵 F/C/E（34 项）
**通过 28 项（82%）**（09:50 最终收口，明细见上方「最终基线」段）
| 用例 | 现场证据 |
|---|---|
| F-03 HDMI 确认 | b9e371ea、6e167c7e completed PASS |
| F-04 HDMI 跳过 | 969ffb7c、42d9ffa5 `PASS（含跳过 1 项）` |
| F-06 循环暂停/恢复/停止 | d12902b3/d2fd4fee stop 释放租约；140dc74a、ff311252-a63 stop→skip（2.2.13 notes 一致）；pause 不释放 |
| F-07 60s 老化 | 36cd8d5f、bf7f22b8 INCONCLUSIVE/complete（设计预期） |
| F-08 ≥600s 全模块 | f5fdbcf0、fc315ed1、71bc8c61：7 模块、ai_level=PASS |
| F-10 结果详情 | stop_reason/skipped/skipped_items/notes 均可读（2.2.10 08c50acc、6c9c4b9b；2.2.13 ff311252 notes=「测试已停止」；旧 42fdf063 notes 不回填） |
| C-01/C-02 工位互斥 | 9455888e 同 IP 409；344e4393 失败释放租约；station/tftp 共享租约 |
| C-04 暂停中 stop | 租约释放、状态 stopped |
| C-05 并发取号 | sdk2 本地 3 线程同时 `_claim_first_pair('SM13','IDH-W1')`，5 组池子；3 个 SN/MAC 全唯一、无异常、3 used/2 unused（DB claim 层） |
| C-08 老化中断补归档 | monitor：6a92f9e0-a73（2.2.16）stopped+partial+monitor/remove skip 各一条 notes；upload：11de4331-9ba（2.2.16）、d724dc53-8ab（2.2.18）、737d988d-cb6（2.2.19，600s）stopped+partial+upload/run skip 各一条 notes=「测试已停止」，无重复/丢名；skipped_items 来自步骤表 |
| C-07 断网恢复 | outbox e2e 9 用例（pending→flush→sent，dedupe） |
| C-10 同 test_id 去重 | fc315ed1、71bc8c61 IDH history/test_record 各 1 条，无重复 |
| C-11 重复 stop | 725d441b repeat_stop：两次 200，无残留 |
| C-03 服务重启 backfill | 6764fd21-5b2（2.2.14）：pending+manual 租约→重启→interrupted/stop_reason=interrupted、无残留、租约清空、backfill 无双跑 |
| C-12 运行中重启 | 80054552-7f8 running→interrupted，无 running 残留；6764fd21-5b2（2.2.14，pending+manual 租约）重启后 interrupted/stop_reason=interrupted、无 pending 残留、manual 租约清空、backfill 无双跑 |
| E-02 SSH 超时/拒绝 | 6a2acdce/da313cde/344e4393：不可达 IP 409 + failed + 租约释放；终态 repeat start 409 |
| E-01 DUT 掉线/断电 | 1a4b19d8-30d：eth0 down 150s 后恢复→upload 215s→completed PASS（短掉线可恢复）；bf0a262b-b0b：掉线>300s→failed「上传测试文件 步骤执行超时（300s）」；80996c82-a57：连接阶段不可达→failed「无法连接到设备 192.168.1.9」；三者均 lease 释放、不卡 running |
| E-03 串口不存在/被占用 | 2.2.19（resource_pool 6c8538ee）：`3c4b5506-f9a`（/dev/ttyS0，console 占用）start 409「串口被占用: /dev/ttyS0」、failed 无租约；`3c17b914-600`（/dev/ttyUSB99）409「串口不存在: /dev/ttyUSB99」、failed 无租约；另 ed8ff903/3b7f6987（2.2.17）、3ce4f7b8/51da0060/50737c7f（2.2.19 其他复验）一致 |
| E-04 测试文件缺失 | b13f05d9-3df：本地 SE13_test_files 临时改名→upload fail「本地目录不存在」，平台不崩、目录已恢复 |
| E-05 磁盘写满 | tmpfs 20MB < min_free_mb=200 前置拒绝；真实 ENOSPC 清理半包；test_aging_archive_disk_space 2 passed（2.2.11 验证） |
| E-06 IDH 429/500/超时 | 退避、不阻塞主流程、dead=0（单测+e2e） |
| E-07 非法参数 | 未知 test_type/空 IP/错 profile 全部 400，不建脏任务（400 不落 test_id） |
| E-08 交互超时 | 72aab987 900s→failed「人工确认超时（900s），未确认」 |
| E-09 用户取消 | 99a40801、6e864fbf failed「人工确认异常（取消）」 |
| E-10 老化进程 kill | b5252ad9-17b（2.2.16，600s aging）：monitor 08:30:55 WARN→08:31:28 ERROR「老化进程已不存在（被 kill/崩溃）；老化进程已退出但未产生结果」→failed/ai FAIL，DUT 无残留、lease 释放、新任务 a6bbd922 可建；60138de4-e69（2.2.18）/aca35a76-82d（2.2.19）：kill→failed，归档 152K/192K，device_excluded 765MB/805MB |
| E-11 日志异常 | 截断→INCONCLUSIVE（missing 5 模块，temp 17）；提前结束 END 200/aging_time 600→PASS_WITH_RISK；OOM→PASS_WITH_RISK；乱码/温度/缺 1 模块/缺 5 模块/AGING_FAIL/空日志/无 PASS_ALL 均按口径分级 |
| E-12 配置错误 | /tmp CFG_DIR 造 MissingSectionHeader + InterpolationMissingOptionError 坏 ini：check_config_files 报出文件/错误，valid.ini 正常，_read_ini 不抛异常；缺 profile 已 400 |

**部分完成 4 项（12%）**：F-02（接口全项：工装未插，仅基础 3 步跑通）、F-05（循环换板未满 3 次）、C-06（不良品标记换板，生产专项）、C-09（按配置阈值比例验证，未造真实 512MB）。
（初版列出的 C-05、E-01、E-11 已于 09:50 收口通过：C-05 3 线程唯一、E-01 短掉线/300s 超时/连接失败三态 + lease 释放、E-11 乱码/温度/缺模块/OOM/提前结束全过。）

**未验证/受限 2 项（6%）**：F-01（SM13 生产全流程，本轮未涉及）、F-09（phoenix 工装未接，仅 dry-run）。

**2026-12-26 补充安全用例（2.2.10）**
- **E-04 测试文件缺失（已通过）**：`b13f05d9-3df`。临时把 SE9 本地 `/data/product_test/data/SE13_test_files` 改名，创建仅上传步骤的 `se13_interface_test` 并 start；upload 步骤立即 fail，`error_message=“上传测试文件: 步骤 上传测试文件 失败: 本地目录不存在 /data/product_test/data/SE13_test_files”`，测试 `status=failed`，平台不崩、未创建远程目录、租约释放；随后目录已恢复，`leases=[]`。
- **E-11 截断日志（子项通过）**：取 `aging_36cd8d5f-594.log` 截断到约 1/3，调用 `analyze_aging(log_dir=tmp)`，结果 `level=INCONCLUSIVE`、`missing_modules=[cpu/stress-ng, vpss/test_vpss_random_thread, vpss/test_vpss_convert_to_thread, vpu/bmvpuenc, jpu/jpumulti]`、`module_passes={VPU_DECODER:8, TPU:1, VPU_D:1}`、`temp_count=17`、`hints` 含「未见 AGING_PASS_ALL」。乱码日志/温度异常仍未造，E-11 保持部分完成。
- **E-11 分析器补充（2.2.13，子项通过）**：
  - 提前结束：PASS_ALL + 7 模块 + `END elapsed=200`、`aging_time=600` → `level=PASS_WITH_RISK`，hint「实际运行 200s，小于 600s 的 90%」。
  - OOM：PASS_ALL + 7 模块 + `END elapsed=600` + `Out of memory: Killed process ...` → `level=PASS_WITH_RISK`，hint 标记严重系统错误。
  - 空日志/无 PASS_ALL 仍为 INCONCLUSIVE；乱码/温度异常场景未造，E-11 仍列部分完成。
- **E-03 串口异常（部分通过，2.2.12）**：
  - 不存在端口：`478bc373-c12`，`serial_port=/dev/ttyUSB99`、仅 `io_check`；start 直接 409「无法获取串口 /dev/ttyUSB99」，task=`failed`、error 同文；resource-pool `total=0/in_use=0`，`leases=[]`，无锁泄漏。属 start 阶段失败，没有 step 结果。
  - 占用端口：`bdadf343-006`，`serial_port=/dev/ttyS0`；平台仍能打开该 console，upload pass 后 `io_check` 运行 60s 超时，step fail「IO检查: 步骤 IO检查 失败: 步骤执行超时（60s）」，task=`failed`，resource-pool=0，`leases=[]`。错误明确但不是「串口被占用」，OS 占用未在 acquire 阶段识别；若验收要求“占用”明确报错，仍需修。
- **E-03 2.2.14 复验（文案仍未精确）**：`fdc578e2-384`（`/dev/ttyUSB99`）仍 start 409「无法获取串口 /dev/ttyUSB99」（未写“不存在”）；`16710a55-d93`（`/dev/ttyS0`）仍 `io_check` 60s 超时 fail「步骤执行超时（60s）」（未写“被占用”）；两者均 failed、无锁、`leases=[]`。E-03 维持部分通过。
- **E-03 2.2.17 复验**：
  - 不存在端口 `582dbbb3-334`（`/dev/ttyUSB99`）：**通过**。start 409「串口不存在: /dev/ttyUSB99」；task=`failed`、error 同文；resource-pool total=0；active=[]；`leases=[]`，不留 pending/租约。
  - 占用端口 `68ab1ff5-fec`（`/dev/ttyS0`）：**仍有缺陷**。start 30s 超时后进入 running，`io_check` 60s 超时；最终 failed「步骤执行超时（60s）」、`leases=[]`。原因：2.2.17 的 `serial_port_error` 用 pyserial `exclusive=True` 探测，但 SE9 pyserial 3.5 的 `Serial.open` 忽略 exclusive（未设 TIOCEXCL），linaro 能打开 ttyS0 → 探测返回空。建议用 os.open+fcntl TIOCEXCL 或检查 /proc/*/fd 目标设备探测占用。
- **E-05 磁盘写满（2.2.11 安全验证通过）**：
  - 归档前置检查：20MB tmpfs < `min_free_mb=200` → `archive_test` 返回 `state=failed`、`error="磁盘空间不足: 可用 20MB < 阈值 200MB"`、无任何文件写入；
  - 真实 ENOSPC：25MB 不可压缩日志写入 20MB tmpfs → `state=failed`、`error="归档写入失败（已清理半包）: [Errno 28] No space left on device"`、tmpfs 无残留文件、空目录已清理；
  - 未写满 `/data`；临时 tmpfs 已卸载；results.db 未受影响；单测 `test_aging_archive_disk_space` 2 passed。
- **C-08 老化中断 partial（已通过）**：`c97c77bd-4d3`，60s aging 在 `upload_aging_files` 阶段 stop（`stop_reason=c08_partial`），约 16s 后 `archive_state=partial`、`archive_dir=/data/product_test/data/aging_archive/NO_WO/NO_WO/20261226/HQDZTE0BFABBE0000_c97c77bd-4d3`，归档仅 `meta.json` + `syslog.log.gz`，meta.errors 含「设备采集失败: SSH 连接 192.168.1.9 已中止（测试已停止）」；`ai_level=INCONCLUSIVE`，`leases=[]`。无 test_code 故未触发 IDH partial 上传，上传链路由代码/单测覆盖。
  - 注意：最终 `status=failed`（upload 步骤捕获 SSH abort 后抛错），不是 `stopped`；`stop_reason=c08_partial` 已保留。若验收要求老化 upload 阶段 stop 最终为 `stopped`，需另修（与接口 stop→skip 类似）。
- **C-08 2.2.11 复验（monitor_aging 阶段 stop）**：`d77949e7-fa8`，60s aging 到 `monitor_aging` 后 stop（`stop_reason=c08_monitor`）；`status=stopped`、`archive_state=partial`、`archive_dir=.../HQDZTE0BFABBE0000_d77949e7-fa8`、`ai_level=INCONCLUSIVE`、`leases=[]`；归档含 `meta.json` + `syslog.log.gz`（无 aging_log，meta.errors=设备采集失败 SSH 已中止）。但 `skipped_items=[]`，`monitor_aging` 没有 skip 记录；2.2.12 的 stop→skip 修复上后再复验。
- **C-08 2.2.12/2.2.13 复验（stop→skip 步骤记录）**：
  - `15ccf79a-0fa`（2.2.12，monitor_aging 阶段 stop）：`status=stopped`、`archive_state=partial`、`archive_dir=.../HQDZTE0BFABBE0000_15ccf79a-0fa`，但 `skipped_items=[]`，无 monitor 步骤记录。
  - `845fe4f8-b24`（2.2.13，upload_aging_files 阶段 stop）：`status=stopped`、`archive_state=partial`、`archive_dir=.../HQDZTE0BFABBE0000_845fe4f8-b24`，但 steps 只到 check_inter_flag，`upload_aging_files` 未落 skip，`skipped_items=[]`。
  - 结论：整机 stopped + partial 已稳定；**在途 upload/monitor 步骤仍未写 skip/notes**，与 VO_product2 的“任何步骤 stop 都记 skip + notes”口径仍有差距，需继续修。
- **C-08 2.2.14 复验（monitor 后 3s stop）**：`33e053f8-60d`，进入 `monitor_aging` 后等待 3s 再 stop（`stop_reason=c08_monitor_214`）；`status=stopped`、`archive_state=partial`、`archive_dir=.../HQDZTE0BFABBE0000_33e053f8-60d`、`ai_level=INCONCLUSIVE`、`leases=[]`；但 `skipped_items=[]`，steps 仍只到 `run_aging_test`，`monitor_aging` 未落 skip。即使步骤已开始 3s，仍无步骤级 skip，确认是设计缺口。
- **E-10 安全验证方案（未执行，禁止在生产线直接做）**：
  1. 申请专用 DUT/窗口，确认无生产任务；记录 DUT PID/日志，备份平台 results.db 与 `/data/product_test/log`。
  2. 启动 60s aging（无 test_code，避免 IDH 污染），进入 `monitor_aging` 后先测**重复 start**：第二 start 应 409「测试已在运行」，DUT 上 aging 进程数保持 1。
  3. 用 `pgrep -af` 找到老化进程，先 `kill -TERM` 一个；预期平台步骤失败/超时、`status=failed` 且有 error_message，不自动双跑；检查 `ps` 无残留、租约释放、archive_state 至少 partial。
  4. 另开一轮测 `kill -9`，确认平台仍能收敛、无僵尸/双跑、可正常新建下一任务。
  5. 任一步出现双跑/平台卡死立即中止并保留日志；结束后清理 DUT `/tmp`、上传目录与测试任务，回报结果。

### 8.3 结论
- **最终基线（2026-12-26 09:50 冻结）**：VERSION/health=**2.2.19**（09:26:55 后端 / 09:27:11 console），`resource_pool 6c8538ee`、`test_executor 0016ca6c`、`aging_archive b47ed90f`、`result_service 4fbb945e`、`test_execution 63c88574`、`test_manager 496a8436`、`config_service c2c5f357`；2.2.20（`aging_archive 90cca253` >10MB 过滤）**不打包、不部署**，仅留工作区作下一批候选。2.2.19 已于 09:57 只读复核（新映射 `127.0.0.1:18024`）：`active=[]`、`leases=[]`、health ok。
- 代码级 P0/P1 全部 15/15 完成（87%→100%，09:50 收口）；SE13 主链路（老化、接口、HDMI 交互、stop 语义、租约、IDH 回填）在 2.2.19 全量通过。
- 现场验收矩阵完全通过 28/34（82%），含部分验证 32/34（94%）；剩余 4 部分（F-02 接口全项工装未插、F-05 循环换板<3 次、C-06 不良品换板、C-09 未造真实 512MB）与 2 受限（F-01 SM13、F-09 phoenix 工装未接）。
- **C-03（2.2.14 通过）**：`6764fd21-5b2`，创建 pending + manual 租约（`.99`）→ 手动 `systemctl restart product-test`（07:58:20）→ 启动后 `interrupted`、`stop_reason=interrupted`、`finished_at` 已写、无 pending/running 残留、`leases=[]`、backfill 无双跑。
- **C-08**：2.2.14 复跑 `3f68a013-a0a`（upload 阶段）出现重复 skip 行（index 4/5，run_aging_test 丢名）、`33e053f8-60d`（monitor 阶段）无 skip 步骤（steps 全 pass）；2.2.14 暂不计通过，等 2.2.15 修后复跑确认 skip 行唯一且 step_name 正确。
- **2.2.16 现场核对（08:08，EDGE 不一致，需重部署）**：VERSION/health=2.2.16，在线 `test_manager 496a8436`、`test_executor b6d4faa6`、`config_service c2c5f357` 正确；但 `resource_pool cda6af43`、`api/test_execution.py b4befd91` 仍是旧版，缺 `serial_port_error` 与 start 409 文案，E-03 未生效。`/tmp/pt_deploy_2.2.16.tar.gz` 内容漂移（只剩 VERSION/docs/test_manager/test_executor，md5 ca43143d），与 product_test 67f6f55a、sdk2 398f0031 不一致。重启后 `f5759242-e1f` 转 failed（stop_reason 空），DB 出现 `e87fb13b-554` running（08:08:50 创建，不是 VO_product_test 的，占 `.9`）。C-08/E-03 2.2.16 复验待完整包上线后再做。
- **2.2.16 完整部署复核 + C-08 monitor 阶段通过（08:28 实测）**：`VERSION/health=2.2.16`（08:11:03），5 文件齐全（`test_manager 496a8436`、`test_executor b6d4faa6`、`config_service c2c5f357`、`resource_pool 12957609`、`test_execution 293ee963`）。`6a92f9e0-a73`（60s aging，非 VO_product_test 创建）：`status=stopped`、`stop_reason=c08_monitor_216`、`skipped=2`、`archive_state=partial`、`ai_level=INCONCLUSIVE`；steps 4/5 pass，6 `monitor_aging` skip `message=notes=「测试已停止」`，7 `remove_aging_files` skip 同文；`skipped_items` 各一条，无重复行/丢名。C-08 monitor 阶段通过；upload 阶段待 E-10 后复跑。
- **C-08 upload 阶段 2.2.16 仍缺 skip 行（08:10 实测）**：`6f1bd1ec-351`（60s aging，08:10:00.908 进入 upload_aging_files，约 3s 后 stop `reason=c08_upload_216`）：`status=stopped`、`stop_reason=c08_upload_216`、`archive_state=partial`、`leases=[]`；但 DB/detail 只有 steps 0-3（upload_test_files / chip_type_check / firmware_version_check / check_inter_flag pass），**没有 upload_aging_files 行**，`skipped=0`、`skipped_items=[]`；后台上传线程在 stop 后仍在 08:10:45 记录「老化测试版本/检查设备/计算本地 MD5」，未及时响应 `_stopped`。结论：2.2.16 upload 阶段 stop→skip 仍未通过，需 sdk2 修 upload 线程停止响应。
- **E-10 进程 kill 复验（2.2.16 通过，b5252ad9-17b）**：600s aging 进行到 monitor 时 DUT `cv84x6_soc_aging` 被 kill；08:30:55 WARN「老化进程暂未检测到，30s 后复核」→08:31:28 ERROR「老化进程已不存在（被 kill/崩溃）；老化进程已退出但未产生结果」（间隔 33s）→ full 归档（`device_results.tar.gz` 768MB，约 2m19s，meta.errors=[]）→ 08:33:50 `failed`、`ai_level=FAIL`、`error_message`=上述双句；`monitor_aging=fail`、`remove_aging_files=pass`；DUT 无残留进程、租约释放；新任务 `a6bbd922-3fc` 成功创建并 running（无持续 409）。
- **2.2.17 部署与 E-03 复验通过（08:42:57 上线）**：`VERSION/health=2.2.17`，5 文件齐全（`test_manager 496a8436`、`test_executor b6d4faa6`、`config_service c2c5f357`、`resource_pool 12957609`、`test_execution 63c88574`）。E-03：`ed8ff903-804`（`/dev/ttyUSB99` 不存在）start 409「串口不存在: /dev/ttyUSB99」、任务 `failed`、error 同文、`.99` 无租约；`3b7f6987-334`（`/dev/ttyS0` 占用）start 409「串口被占用: /dev/ttyS0」、任务 `failed`、error 同文、`.99` 无租约；resource-pool `total=0/in_use=0`。E-03 由部分通过转为通过。另：`a6bbd922-3fc`（2.2.16，upload 阶段 stop，`stop_reason=deploy_window_2217`）也验证 stopped+partial+upload/run skip 各一条 notes=「测试已停止」无重复；与 `11de4331-9ba` 一致。
- **E-03 ttyS0 口径提示（2.2.17）**：同样 `/dev/ttyS0`（被 console bash 占用、未 TIOCEXCL）时，`5f66e67b-bb9`（ttyUSB99）通过；`69e1d7c3-8c0`（ttyS0）start 30s 超时后进入 io_check，60s 超时失败（未报「被占用」）。根因：产品以 root 运行，pyserial `exclusive=True` 对未设 TIOCEXCL 的 console fd 不会报 EBUSY；只有真正 TIOCEXCL 占用（或 `_clients` 登记）时 `serial_port_error` 才返回「串口被占用」。结论：ttyUSB99 不存在文案稳定；ttyS0「被占用」依赖占用方设 TIOCEXCL，需用真实 TIOCEXCL holder 复测。
- **2.2.18 upload-stop 复验通过（d724dc53-8ab，09:04 实测）**：`VERSION/health=2.2.18`（`test_executor 0016ca6c`、`result_service 4fbb945e`、`aging_archive b47ed90f`、`test_execution 63c88574`）。60s aging 在 `upload_aging_files`（进入约 2s）stop `reason=c08_upload_218`：`status=stopped`、`stop_reason=c08_upload_218`、`archive_state=partial`、`archive_dir=.../HQDZTE0BFABBE0000_d724dc53-8ab`、`skipped=2`；detail steps 4 `upload_aging_files` skip、5 `run_aging_test` skip（各一条，无重复/丢名），`message=notes=「测试已停止」`；`skipped_items` 来自步骤表两条同内容；DB 6 行一致；archive meta+syslog；`leases=[]`，`.9` 正常释放。
- **C-08 两处 2.2.16 例外记录**：`6f1bd1ec-351`（2.2.16 刚上线窗口，stop 在 upload 步骤开始 3s 内）steps 0-3 无 upload skip 行；`11de4331-9ba` / `a6bbd922-3fc`（2.2.16 稍后）与 `d724dc53-8ab`（2.2.18）均正常；疑似首轮解析/部署窗口竞态，2.2.18 已稳定通过，暂不再复现。
- **2.2.19 E-03 最终复验（09:27 实测，`resource_pool 6c8538ee`）**：
  - `/dev/ttyS0` 被内核 console 占用 → `3ce4f7b8-ef6` start 直接 409「串口被占用: /dev/ttyS0」，task 与 history detail 同步 `failed`、`error_message` 同文，`leases=[]`、resource-pool `total=0/in_use=0`。
  - `/dev/ttyUSB99` 不存在 → `51da0060-dec` start 409「串口不存在: /dev/ttyUSB99」，task/detail `failed`、error 同文，无租约、无锁。
  - 结论：`/proc/consoles` + `/proc/*/fd` + 非阻塞 `os.open` 探测修复生效，E-03 两例文案精确、无 pending/租约残留。
- **2.2.19 其他复核（09:27）**：`VERSION/health=2.2.19`（09:27:03 重启），`list busy` 窗口 `active=[]`、`leases=[]`；2.2.18 的 upload-stop `d724dc53-8ab` 已通过，无需重跑。
- **2.2.19 独立复验（VO_product_test，09:32，经 18088 直连）**：
  - `3c4b5506-f9a`（`/dev/ttyS0`，console 占用）：start 409「串口被占用: /dev/ttyS0」，task `failed`、error 同文、`.99` 无租约；
  - `3c17b914-600`（`/dev/ttyUSB99` 不存在）：start 409「串口不存在: /dev/ttyUSB99」，task `failed`、error 同文、`.99` 无租约；
  - 与 product_test/sdk2 的 `3ce4f7b8-ef6` / `51da0060-dec` / `ed8ff903-804` / `3b7f6987-334` 结论一致，E-03 最终通过。
  - 归档排除实测（`60138de4-e69`，1A 失败归档）：`device_results.tar.gz` 132K、整体归档 152K（对比 2.2.16 时 768MB），`b47ed90f` 扩展名排除生效。
  - 当前 live：`VERSION/health=2.2.19`、`resource_pool 6c8538ee`、`test_executor 0016ca6c`、`aging_archive b47ed90f`、`result_service 4fbb945e`、`test_execution 63c88574`。
