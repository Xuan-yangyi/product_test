# Qt 返工 G1–G5 + B2 候选独立走查报告（2026-12-28）

- 负责：代码测试员
- 候选包：`reports/rework-qt-candidate-20261228/`
  - BMCV：`bin/product-test-console-bmcv` sha256 `f426847630c23e73f0092c75a8fcd17136dfa6f91186b60aca0be25f3875b120`
  - x86 UI-only：`bin/product-test-console-ui-x86` sha256 `ca8b565b3fa6d590d3827ccbbd5a7e583e7fc3f7c2442024c6ad5182a86bdf0e`
- 候选树：`/media/cvitek2/martin.xuan/edge_sdk/product_test/qt-final-wt`（分支 `qt-final-cand`，HEAD `1e143d7`，父 `57b2f8f`）
- 边界：只本地只读走查（x86 UI-only + 本机 mock 后端），未改代码、未部署、未碰板、未连生产；本报告仅本地 commit docs，不动 `qt-final-wt` 与主工作区业务代码。
- 结论：**G1–G5 + B2 + resume 修复功能走查 PASS；P0/P1 功能缺陷 0 项。** 发现 1 项发布阻塞风险（候选含 hf6 固件准备 UI，不能直接覆盖 hf5 现网，QT/VO 已登记）、1 项发布范围风险（候选并入未提交的固件页 P1-1/config/main_window 改动，固件页文案/交互与现网有差异）、若干打包/卫生 nit（见第 6 节）。

---

## 1. 独立复跑结果（自建 x86 构建，不复用候选二进制）

在 `/tmp/qt-verify-build` 用 `pt-qtbuilder:x86` 从 `qt-final-wt` 源码重新构建（`PT_BUILD_TESTS=ON`）：

- 新构建的 `product-test-console` sha256 = `ca8b565b3fa6d590d3827ccbbd5a7e583e7fc3f7c2442024c6ad5182a86bdf0e`，与候选 `bin/product-test-console-ui-x86` 完全一致（x86 构建可复现）。
- 8 个 Qt 测试目标复跑（日志：`reports/rework-qt-verify-20261228/logs/candidate-tests-rerun.log`）：

| 套件 | 结果 |
|---|---|
| `test_theme` | 5 passed |
| `test_api_client` | 7 passed（含新增 `httpErrorSurfacesServerDetail`） |
| `test_nav_menu` | 4 passed / 1 failed（既有基线失败，见 6.5） |
| `test_interface_resume` | 4 passed |
| `test_rework_ui` | 8 passed |
| `test_rework_detail_walkthrough` | 5 passed |
| `test_rework_results_ui` | 4 passed |
| `test_rework_walkthrough` | 5 passed |

> `test_rework_detail_walkthrough` 源码编译期宏 `PT_REWORK_FIXTURE_DIR` 指向绝对路径 `/src/...`，docker 挂载点不同时需用环境变量 `PT_REWORK_FIXTURE_DIR=/fixtures` 覆盖；候选日志里已设置，本次同样设置后 5 passed。

---

## 2. 独立探针（自写，不依赖候选测试代码）

探针源码：`reports/rework-qt-verify-20261228/independent-probe.cpp`
（只编译进 `/tmp/qt-probe-src` 临时副本，未写入候选树/主工作区）
日志：`reports/rework-qt-verify-20261228/logs/independent-probe.log` → **8 passed, 0 failed**

| # | 走查点 | 断言 | 结果 |
|---|---|---|---|
| P1 | G1 ready=false | 工单 `ready=false/reason=rework_sn_not_assigned`：不发 `idh/import`、不调 `idh/task`、不发 `interface/loop/tasks/batch`、不弹任何模态框；就绪条含 `ready=false`、`rework_sn_not_assigned`；「选择测试类型」禁用 | PASS |
| P2 | G2 SN 表列数 | 生产单 5 列（第 4 列头 `MAC0`）；切换返工单后 9 列：新 DEVICE_SN / 来源单 / 来源状态 / 身份策略 / 认领键 / 状态·原因 值均正确 | PASS |
| P3 | 创建成功自动选中 | 返工创建 POST 返回 `id=t-new`；IdhPage 发 `navigate(InterfaceTest, {task_id:t-new})`；模拟 `MainWindow::goTo`（`InterfacePage::setParams→activate`）后循环任务表（11 列）当前行 = `t-new`（第 10 列隐藏 task id） | PASS |
| P4 | G4 工单历史双击（B1） | 7 列表头含 `新 DEVICE_SN`，行值新号/认领键正确，接口测试列含 `PASS`；触发 `cellDoubleClicked` 后发 `navigate(ResultDetail, {id:t-rw-b1-result})` | PASS |
| P5 | G5 relabel 弹窗 | `relabel_required=1` 且 stopped/pass 的返工任务弹出「请重贴标签」，正文含 `请重贴标签（新 DEVICE_SN=HQDZTE0BFABBF0281）`；`isModal()==false`；再次 activate 不重复弹 | PASS |
| P6 | 固件页不回归 + 截图 | mock `firmware/state` 三行状态分别渲染 `可自动匹配` / `人工确认可用` / `未校验（请先点校验）`；截图 `reports/rework-qt-verify-20261228/shots/firmware-page.png` | PASS |

候选自带测试的其余核对点（四组合、32 位码、G3 version_warning 列表+详情、G4 结果页三筛选/三列/详情追溯与跳过告警、B2 回填禁用）在 `test_rework_ui` / `test_rework_detail_walkthrough` / `test_rework_results_ui` / `test_rework_walkthrough` 中均有断言且复跑通过；截图产物与候选 `shots/` 逐字节一致（29/29 文件 `cmp` 相同）。

---

## 3. 6f7bf63 / resume 修复审阅

- `6f7bf63` diff：`qt_console/pages/idh_page.cpp` 10 行（列头 `新 DEVICE_SN(reburn)`→`新 DEVICE_SN`、列宽调整）+ `qt_console/pages/interface_page.cpp` 72 行。
- `interface_page.cpp` 72 行内容：新增命名空间 `detailOf()`（FastAPI `detail` 优先展示）、`actionLabel()`（暂停/恢复/停止中文标签）；`loopAction()` 对 `resume` 在 `max_cycles>0 && current_cycle>=max_cycles` 时用 `QInputDialog::getInt` 要求输入新 `max_cycles` 并放入请求体；失败 Toast 用 `detailOf(doc, error)`。无其它无关改动。
- `test_interface_resume.cpp`：mock 后端覆盖「预算耗尽弹框传 max_cycles=5」与「409 返回 detail 展示，不出现 `Error transferring`」；为适配 G5 新增 2 列，列数断言 9→11、操作列 8→10，合理。
- 与主工作区并行会话版本对比：`detailOf` / `actionLabel` / `loopAction` 三个函数体逐字符一致；主工作区 `interface_page.cpp` 未提交的 resume 改动与候选一致，仅候选还带 G1–G5 的列表列。
- `api_client.cpp` 未提交改动：`parseReply` 将 HTTP >=400 判定提前到 transport error 之前，使 4xx/5xx 返回 `HTTP <code>: <body>`（保留 detail）；配合 `detailOf` 生效，`test_api_client` 通过。未发现回归。
- 后端 resume 接口 `ResumeReq.max_cycles: Optional[int]` 存在；正常未耗尽时 Qt 发 `{}`，FastAPI 解析为 `max_cycles=None`，兼容。

---

## 4. 固件页与现网二进制对比

对现网副本 `/tmp/console_progress_p1/product-test-console`（sha256 `e5b6ab6afaea6bf037a137bb4b6a1c583542426ba3b45d54e9807a8d861af0f6`，与 SE9 现网 `e5b6ab6a…` 一致）与候选 BMCV 按 UTF-16LE 扫描（完整表见 `reports/rework-qt-verify-20261228/logs/firmware-string-compare.txt`）：

| 关键串 | 现网 e5b6ab6a | 候选 f4268476 |
|---|---|---|
| `可自动匹配` | 2 | 2 |
| `人工确认可用` | 3 | 5 |
| `未校验（请先点校验）` | 1 | 1 |
| `清理 TFTP 根目录` | 1 | 1 |
| `导入固件` | 1 | 2 |
| `固件版本管理未启用` | 2 | 2 |
| `固件准备` | **0** | **7** |
| `job_id` | 2 | 3 |
| `管理 ▾` / `产线设置 ▾` | 4 / 0 | 0 / 4 |
| `不可用（请联系管理员）` / `不可用（请停止使用并上报）` | 1 / 0 | 0 / 1 |
| `管理员已确认，工单允许` / `上料前已确认，工单允许` | 1 / 0 | 0 / 1 |
| `允许本线烧录固件` | 0 | 7 |
| `允许使用未验证固件` | 0 | 6 |

结论：
- 返工 G1–G5 关键串（`返工单就绪`/`version_warning`/`固件版本告警`/`提高计划轮次`/`新 DEVICE_SN`/`relabel_required`/`reworkReadyLabel`/`reworkPolicyWarnLabel`/`historyResultTable`/`versionWarningLabel`/`skipAlert`/`测试完成自动回填`/`补传用 outbox`）在候选中全部命中，现网均为 0（即 G1–G5 新增）。
- 固件页两项现网关键串（`可自动匹配`、`人工确认可用`）候选仍在，**但候选固件页相对现网有文案/交互差异**（`管理 ▾`→`产线设置 ▾`、`不可用（请联系管理员）`→`不可用（请停止使用并上报）`、`管理员已确认，工单允许`→`上料前已确认，工单允许` 等，并新增 `允许本线烧录固件`/`允许使用未验证固件`/`标记所选包可用`/导入固件对话框等），来自主工作区未提交的 5 个固件页文件（README「候选树并入的非 G1–G5 文件清单 A」）。
- 候选 BMCV 的 ELF/链接核对：aarch64、NEEDED 含 `libbmcv/libbmlib/libav*`、RUNPATH 指向 SDK；`DrmBmcvPresenter` ASCII 33 处；与 README sha256 一致。未重编 BMCV（只读核对）。

---

## 5. 逐项验收结论

| 项 | 验收点 | 结论 |
|---|---|---|
| G1 | ready=false 禁用选类型 / 不导号池 / 不弹工位 / 不建任务；就绪条 ready/reason/blocked_count/sn_total/sn_count/来源单/继承自 | PASS（独立探针 P1 + 候选 `reworkReadyFalseBlocksCreate`/`readyFalseWalkthrough`） |
| G2 | 返工 SN 表 9 列 vs 生产 5 列；策略不一致黄字警告不自动改 | PASS（独立探针 P2 + `reworkSnTableAndPolicyWarning`） |
| G3 | `version_warning` 列表告警色+tooltip、详情告警 label | PASS（代码核对 + `test_rework_detail_walkthrough`） |
| G4 | 结果页三筛选/三列；详情产测码/工单号/Device SN/ref_sn/claim_key/停止原因+跳过告警；历史双击打开 reburn 结果 | PASS（独立探针 P4 + `test_rework_results_ui` + `test_rework_ui` 历史用例） |
| G5 | 列表返工标识/relabel 列；完成弹窗非模态且一次 | PASS（独立探针 P5 + `test_rework_detail_walkthrough`） |
| B2 | 返工禁用「回填结果」并提示自动回填/outbox | PASS（`reworkSnTableAndPolicyWarning`） |
| 自动选中 | 建完成功后带 task_id 导航并选中新任务 | PASS（独立探针 P3） |
| 四组合/32 位码 | SE13 keep/reburn × no_flash、SM13 keep/reburn × flash + 32 位返工码 | PASS（`test_rework_walkthrough` 5 passed；截图与候选一致） |
| resume / 6f7bf63 | detail 展示、提高 max_cycles、无无关改动 | PASS（审阅 + `test_interface_resume` 4 passed） |
| 固件页 | 关键串不回归、截图 | 关键串在（差异见第 4 节）；截图 `reports/rework-qt-verify-20261228/shots/firmware-page.png` |

---

## 6. 缺陷/风险清单

| # | 级别 | 位置/现象 | 说明与建议 |
|---|---|---|---|
| 1 | 发布阻塞（已由 VO/QT 登记，本次复核确认） | 候选 BMCV 含 hf6 固件准备 UI | UTF-16 `固件准备` 候选 7 处、现网 0 处；来源为基树 `57b2f8f` 自带 `cf35714`（`firmware_prepare_dialog.*` + `idh_page.cpp` `data.firmware` prepare job + CMake）；现网 hf5 后端未接 `firmware_prepare`，**候选 BMCV 不能直接覆盖 hf5 现网**；须按 README 二选一（hf5 源码树 cherry-pick 四个 UI commit + 解 `fetchOrder` 冲突，或等 hf6 GO）。 |
| 2 | 发布范围风险 | 候选并入主工作区未提交固件页 P1-1（5 文件）+ config/main_window + resume 修复（5 文件） | 固件页文案/交互相对现网 `e5b6ab6a` 有实质差异（第 4 节），不是纯“不回归”；这些改动不在 `feature/qt-rework-g15` 四个 commit 内。发布前须确认这些改动属于本次窗口并正式提交，否则应从 hf5 基线只 cherry-pick 返工四 commit。 |
| 3 | 打包卫生 | `qt-final-wt` 工作区有 8 个已改文件 + 1 个未跟踪文件（`api_client.cpp`、`main_window.cpp`、`config_page.*`、`firmware_page.*`、`tests/CMakeLists.txt`、`tests/test_api_client.cpp`、`tests/test_interface_resume.cpp`） | 候选构建依赖未提交工作区；发布前必须整理为显式 commit（或按 hf5-sim 方案重新导出补丁），否则无法复现/审计。<br>**已解决：`1744f10`/`cb493e2`，工作区干净（2026-12-28）**（测试员复核 `qt-final-wt` `git status` 无输出）。 |
| 4 | 分支一致性说明 | `feature/qt-rework-g15` 的 `60dff99` 只含 `idh_page.cpp`，候选 `6f7bf63` 额外带 `interface_page.cpp` resume 72 行 | 与 README 说明一致；cherry-pick 时须单独带上 resume 修复（含 `api_client.cpp`、`test_api_client.cpp`、`test_interface_resume.cpp`、`CMakeLists.txt` 及 `interface_page.cpp`）。 |
| 5 | 既有基线失败（非本次回归） | `test_nav_menu::groupsFollowProductLine` Athena2 期望 8、实际 9 | 在基线 `57b2f8f` 干净树复跑同样 4 passed/1 failed（Athena2=9 vs 8，源于导航新增「软件升级」/删「产测循环」后测试未同步）；候选未改 nav_menu，非本次回归；若要 CI 全绿需单独修基线测试。 |
| 6 | nit | `test_rework_walkthrough.cpp` 默认截图目录硬编码 `reports/rework-qt-candidate-20261227/shots` | 未设置 `PT_REWORK_SHOT_DIR` 时会写入旧候选目录（20261227），建议改为 20261228 或 /tmp。 |
| 7 | nit | 返工 SN 表头 `新 DEVICE_SN(reburn)` vs 历史弹窗表头 `新 DEVICE_SN` | 文案不一致，不影响功能；可统一。 |
| 8 | 测试缺口（提示） | 固件页无 Qt 单测；本次只读验证 mock 渲染与关键串 | 固件页应用/导入/清理等写操作路径未在本次走查执行（遵守不碰现场）；若 P1-1 固件页进发布，建议单独安排走查。 |

---

## 7. 证据路径

- 本地复跑日志：`reports/rework-qt-verify-20261228/logs/candidate-tests-rerun.log`
- 独立探针日志：`reports/rework-qt-verify-20261228/logs/independent-probe.log`
- 探针源码（临时副本归档）：`reports/rework-qt-verify-20261228/independent-probe.cpp`
- 固件页字符串对比：`reports/rework-qt-verify-20261228/logs/firmware-string-compare.txt`
- 固件页截图：`reports/rework-qt-verify-20261228/shots/firmware-page.png`
- 候选自带产物：`reports/rework-qt-candidate-20261228/`（README/DEPLOY_ROLLBACK/shots/logs/bin）

---

## 8. 补充更正：hf5-sim（f0b9daa）不是 hf5 现网等价，不能作为发布走查对象（2026-12-28）

按 VO_product_test 更正口径，测试员独立用 UTF-16LE 字节复核了三份二进制与源码树（`/tmp/console_progress_p1/product-test-console`、`reports/rework-qt-candidate-20261228/bin/product-test-console-bmcv-hf5-sim`、`.../product-test-console-bmcv`）：

| 字符串（UTF-16LE 计数） | 现网 e5b6ab | hf5-sim f9426699 | 候选 BMCV f4268476 |
|---|---|---|---|
| `管理员已确认` | 1 | 0 | 0 |
| `不可用（请联系管理员）` | 1 | 0 | 0 |
| `产线设置` | 0 | 17 | 17 |
| `上料前已确认` | 0 | 1 | 1 |
| `允许本线烧录固件` | 0 | 7 | 7 |
| `可自动匹配` | 2 | 2 | 2 |
| `人工确认可用` | 3 | 5 | 5 |
| `固件准备` | 0 | **0** | 7 |
| `firmware/jobs` | 0 | 0 | 3 |

源码树核对：`57b2f8f` 与 hf5-sim 的 `32a6051` 中 `firmware_page.cpp` 的 `可自动匹配`/`人工确认可用`/`管理员已确认` 均为 0/0/0；`f0b9daa` 为 2/5/0 且 `产线设置` 17（含主工作区未提交的固件页 P1-1 5 文件）。`f0b9daa` 仅可证明：以 `57b2f8f` 为基、`git revert cf35714` 后四个 UI commit + resume 修复可编可跑，且无 `固件准备`/`firmware/jobs`/`firmware_prepare` 活路径（该三串 hf5-sim 均为 0），但**其固件页仍不是现网 e5b6ab 等价**（现网 `管理员已确认`/`不可用（请联系管理员）`/`管理 ▾` 文案在 hf5-sim 与候选中均不存在）。

结论与边界：
1. 本报告第 1–7 节对候选 `f4268476` / `ca8b565b` 的功能结论保留不变；`f0b9daa`（hf5-sim）**不作为发布候选、不作为“hf5 等价”验收对象**，仅作“无 prepare 时四 UI commit 可编可跑”的诊断证明。
2. 现网等价固件页的源码基线目前不在仓库（`57b2f8f` 已提交固件页更旧、主工作区未提交 P1-1 也不是）；待平台提供确切 hf5 源码快照，或 hf6 GO 后，再对对应构建做最终独立验收。
3. 当前不部署、不碰板；`qt-final-wt` 工作区卫生已由 QT 补齐登记（`1744f10` 固件页 5 文件、`cb493e2` resume 剩余 4 文件），`.git status` 已干净。

---

## 9. hf5 后端兼容补测：候选 f4268476 在 hf5 mock 下不弹准备框、不报错、固件页不回归（2026-12-28）

按 VO_product_test 补充要求（候选含 hf6 固件准备 UI，现网为 hf5 后端），用等价 mock 复核候选 `f4268476`（源码 `qt-final-wt` HEAD `1e143d7`）在 hf5 行为下的运行结果。

### 9.1 hf5 后端事实核对（只读）

- 现网 hf5 包 `/tmp/pt2227hf5_r4/`（`VERSION=2.2.27-hf5`）`backend/api/firmware_api.py` 路由：`/state`、`/pool`、`/pool/resolve`、`/logs`、`/feature`、`/config`、`/prepare`、`/prepare/{id}`、`/prepare/{id}/release`、`/apply`、`/clean`、`/share`、`/import/*`（含 `/import/jobs/{job_id}`）；**没有 `/firmware/jobs`、`/firmware/jobs/{id}`、`/firmware/jobs/{id}/cancel`**。
- 基树 `e6021d9:backend/api/idh_api.py` 无 `firmware_prepare` 接线（0 处）；I-09 真机 hf5 订单样本 `step2f_public_src.json` / `step4_public_rw1.json` / `step4_public_rw2.json` 的 `firmware` 字段均为 `null`。
- hf5 `/state` 在 API 层补 `active_tasks`（`firmware_manager.state()` 本身无该字段）；探针额外用**不带 `active_tasks`** 的 state 形状验证了更旧形状也兼容。
- 候选 `firmware_page.cpp` 只调用 hf5 既有路由（`firmware/feature`、`firmware/state`、`firmware/apply`、`firmware/config`、`firmware/clean`、`firmware/import/*`）；其中 `job_id` 两处（1199/1309 行）是 `firmware/import/jobs/%1` 导入任务轮询，与 prepare 无关。
- 候选 `idh_page.cpp::fetchOrder`：`data.value("firmware").toObject()` 为空（hf5 返回 `firmware:null`）→ 直接 `continueOrder()`，不发 `firmware/jobs`；若工单带 hf6 `firmware` 块而 `/firmware/jobs` 返回 404 或 409 `fw_auto_provision_disabled` → 回退 `continueOrder()`，不报错。

### 9.2 独立探针新增 2 项（候选源码，10 passed）

探针源码归档 `reports/rework-qt-verify-20261228/independent-probe.cpp`；日志 `reports/rework-qt-verify-20261228/hf5-compat/logs/independent-probe-hf5.log` → **10 passed, 0 failed**（原 8 项 + 新增 2 项）。

| # | 走查点 | 断言 | 结果 |
|---|---|---|---|
| P7 | hf5 mock 工单无 prepare + 固件页 | mock：`idh/work-order` 返回生产单且 `firmware:null`/`firmware_ver:null`；`POST firmware/jobs` 恒 404；`firmware/state` 为 hf5 形状（无 `active_tasks`，池 3 行 ok/attested/unknown）。断言：`firmware/jobs` POST 次数=0；全程无 `固件准备`/`正在准备固件`/`等待固件` 弹窗；正常弹出 `选择测试类型`；`statusMessage(error=true)` 为空；生产单 SN 表 5 列 1 行；固件页 3 行标签 `可自动匹配`/`人工确认可用`/`未校验（请先点校验）`、状态 `已刷新`；`flash_enabled=false` 时首行「应用」禁用且 tooltip 含 `未允许烧录`；「查看详情」含 `状态：可自动匹配` 与 `版本清单：SE13_V2.4.0_20261221 / b001 / 2026-12-21 10:00:00`；「校验」走 hf5 既有 `firmware/apply`(dry_run) 弹 `校验完成`（`结果：可用`/`MD5：通过`/`文件数：12`）；刷新为 `flash_enabled=true` 且绑定版本后「应用」可点、tooltip 为空（缺 `active_tasks` 不误判为有运行中任务） | PASS |
| P8 | hf6 工单 + hf5 无 job 路由/开关关闭回退 | 返工单带 `firmware` 块，两变体：`firmware/jobs` 404 `Not Found`；409 `detail.code=fw_auto_provision_disabled`。断言：`firmware/jobs` POST=1 后回退，正常进入 `选择接口循环测试工位` 弹窗；无报错；无准备类弹窗；返工 SN 表 9 列 1 行 | PASS |

截图（`reports/rework-qt-verify-20261228/hf5-compat/shots/`）：`idh-page-hf5-mock-no-prepare.png`、`firmware-page-hf5-mock.png`（`flash_enabled=false`）、`firmware-page-hf5-mock-flash-on.png`、`firmware-page.png`。

### 9.3 同一探针对 hf5-sim 源码（诊断，仅作无 prepare 路径证明）

用同一探针对 `qt-hf5-wt`（`f0b9daa`，`PT_HF5_SIM=1`，hf6 工单也要求 `firmware/jobs` POST=0）复跑：10 passed（`hf5-compat/logs/independent-probe-hf5sim.log`），4 张截图与候选逐字节相同（`hf5-compat/shots-hf5sim/`）。另从自建 x86 构建（`/tmp/qt-hf5-probe-build`，`product-test-console` sha `f97f05dd…` = 交付 `ui-x86-hf5-sim`）复跑 8 套件：`test_theme 5`、`test_api_client 7`、`test_nav_menu 4 passed/1 failed`（基线既有）、`test_interface_resume 4`、`test_rework_ui 8`、`test_rework_detail_walkthrough 5`、`test_rework_results_ui 4`、`test_rework_walkthrough 5`（`hf5-compat/logs/hf5sim-tests-rerun.log`），29/29 走查截图与交付 `shots-hf5-sim/` 逐字节一致。按第 8 节口径，hf5-sim **仅作诊断变体，不作发布候选/等价基线**。

### 9.4 字符串对比（UTF-16LE 计数，`hf5-compat/logs/firmware-string-compare-hf5sim.txt`）

| 关键串 | 现网 e5b6ab | 候选 f4268476 | hf5-sim f9426699 |
|---|---|---|---|
| `固件准备` / `正在准备固件` | 0 / 0 | **7 / 3** | 0 / 0 |
| `firmware/jobs` | 0 | **3** | 0 |
| `FirmwarePrepareDialog`（UTF-8） | 0 | **89** | 0 |
| `job_id`（含 `firmware/import/jobs` 导入 job） | 2 | 3 | 2 |
| `可自动匹配` / `人工确认可用` / `未校验（请先点校验）` | 2 / 3 / 1 | 2 / 5 / 1 | 2 / 5 / 1 |
| `管理 ▾` / `产线设置 ▾` | 4 / 0 | 0 / 4 | 0 / 4 |
| `允许本线烧录固件` / `允许使用未验证固件` | 0 / 0 | 7 / 6 | 7 / 6 |
| `返工单就绪` / `version_warning` / `固件版本告警` / `提高计划轮次` | 0 / 0 / 0 / 0 | 1 / 3 / 2 / 2 | 1 / 3 / 2 / 2 |
| `新 DEVICE_SN` / `请重贴标签` | 5 / 2 | 9 / 4 | 9 / 4 |

### 9.5 结论与风险单列

- **hf5 兼容性 PASS**：候选 `f4268476` 接现网 hf5 行为（工单无 `firmware`/`firmware_prepare`、无 `/firmware/jobs`、state 无 `active_tasks`）时，不弹固件准备框、不报错、工单正常进入原流程；固件页原有标签/详情/校验/应用前置均不回归；即便工单带 hf6 `firmware` 块，404/`fw_auto_provision_disabled` 也会静默回退旧流程。
- **风险单列（发布阻塞，与第 6 节 #1 同一项）：「候选含 hf6 UI，不能直接覆盖 hf5 现网」**。候选二进制含 `固件准备`=7、`正在准备固件`=3、`firmware/jobs`=3、`FirmwarePrepareDialog`=89，均为现网 hf5（0）没有的 hf6 代码路径；且固件页相对现网 `e5b6ab6a` 有文案/交互差异（第 4 节、9.4）。运行期虽能回退，但候选不能作为 hf5 现网覆盖包直接部署。
- 部署路径（不部署，等平台/VO 窗口）：A. 等平台提供确切 hf5 Qt 源码快照，cherry-pick 补丁 `0001–0004`（`0005` resume 可选）+ 后端 B1 回移后重编，再对对应构建做最终独立验收；B. 等平台 hf6 GO，候选与 hf6 后端一起发布。两种都未到达，当前保持不部署、不碰板。

---

## 10. 发布后端范围（生产 hf5 后端没有返工代码）（2026-12-28）

### 10.1 只读事实核对

- 现网 SE9 `/data/product_test/backend`（`VERSION=2.2.27-hf5`）`grep -rl rework --include=*.py` = **0 个文件**；`backend/services/idh_service.py` md5 `a3d1766f5077e59bd71f7e1bf831f344`（测试员独立复核：`git show 0025e4c:backend/services/idh_service.py | md5sum` 同值）；`backend/api/interface_loop_api.py` 中 `order_type|identity_policy|flash_policy|rework` 计数 **0**。
- `/tmp/pt_2227_hf6.tar.gz` 仅 5 个文件：`VERSION`、`backend/services/firmware_manager.py`、`backend/services/firmware_prepare.py`、`backend/api/firmware_api.py`、`qt_console/build/product-test-console`；**不含** `idh_service.py` / `interface_loop.py` / `interface_loop_api.py` 等返工后端代码。
- 2026-12-28 04:5x 主工作区恢复后测试员复核：10 个关键文件 sha256 与事故前一致（`main_window.cpp` `36ca9c1c…`、`config_page.cpp` `d44b23f1…`、`config_page.h` `e27a69ee…`、`firmware_page.cpp` `544716cc…`、`firmware_page.h` `c4cb57aa…`、`api_client.cpp` `8024731f…`、`interface_page.cpp` `5dc6888f…`、`test_api_client.cpp` `736db435…`、`tests/CMakeLists.txt` `139bb9c8…`、`test_interface_resume.cpp` `de3989c4…`）；`git diff --stat` 24 files +1893/−211；返工 6 套件（contract/core/loop/oem_set_sn/config/test_options）**138 passed**（其中 `test_rework_test_options.py` 6 passed，后端报告里的 3 failed 未复现）；同一结论已由 VO_product_test 独立复核。

### 10.2 发布范围结论

1. **仅上 Qt 返工 UI 不可行**：生产 hf5 后端 0 rework，Qt 返工 UI（G1–G5/B2）单独覆盖不会工作（后端无 `order_type/identity_policy/flash_policy`、无 `rework_config`、无返工认领/回填分支）。
2. **路径 B（hf5 源码快照重编）实际需要**：
   - 后端返工完整范围：`reports/rework-b1-backport-20261228/optional-rework-backend-0025e4c-to-83ff749.patch`（16 文件，4353 行：`idh_api.py`、`interface_loop_api.py`、`production_api.py`、`idh_service.py`、`interface_loop.py`、`production/oem_file.py`、`production/oem_text.py`、`rework_config.py`、5 个 rework 测试、`cfg/rework_config.json.example`、`scripts/oem_clear.py`）；
   - 再加 B1：`rework-b1-full-83ff749-to-37c1c2e.patch`（2 文件：`backend/services/idh_service.py`、`backend/tests/test_rework_core.py`；或 `0001-B1-base-2f41d6d.patch` + `0002-B1-fix-37c1c2e.patch`）；
   - Qt：补丁 `0001–0004`（+ `0005` resume 可选）在 hf5 Qt 源码快照上重编（见第 9.5 节路径 A/B 口径）；
   - 配置：开启 `cfg/rework_config.json`（`rework.enabled`，默认关闭 fail-closed；不开启则后端拒绝建返工任务）。
   - 证据：`reports/rework-b1-backport-20261228/logs/tests-and-repro-hf5-rework-sim-plus-b1.log` → 132 passed + 3 复现场景 passed；`apply-check-hf5-0025e4c.log` 证明直接 apply B1 到 hf5 会因缺 `test_rework_core.py` 失败，必须先打 optional 16 文件范围。
3. **路径 A（hf6 GO 整体发布）**：hf6 完整发布必须确认包含上述后端范围（返工 16 文件 + B1 2 文件 + `cfg/rework_config.json`）；`/tmp/pt_2227_hf6.tar.gz` overlay 包本身**不含** `idh_service`/`interface_loop`，不能假设 hf6 GO 就自带返工后端。
4. **结论：方案 C（仅 Qt 覆盖 hf5 后端）不可行**；只 Qt 覆盖 hf5 时返工功能整体不可用。发布须走 B（hf5 源码快照 + 后端 16 文件 + B1 + Qt 补丁 + 开 `rework_config.json`）或 A（hf6 完整后端含返工范围 + Qt 候选）。

### 10.3 运营风险（发布前必须同步产线/IDH 侧）

- **风险：现网 hf5 的 Qt 已显示返工 UI，但生产平台后端没有返工代码。** 现网二进制 `e5b6ab6a…` 已含返工基础 UI（`新 DEVICE_SN`=5、`请重贴标签`=2、`relabel_required`=2、`可自动匹配`=2、`人工确认可用`=3），而 SE9 现网 `2.2.27-hf5` 后端 `grep rework`=0、`idh_service.py` md5 `a3d1766f…`（见 10.1）。同时生产 IDH 侧已具备返工单能力（`order_type=rework`、`rework_of_test_code`、`new_device_sn`、`identity_key`/`claim_identity`）。
- **后果**：在平台后端发布（路径 A 或 B 完成、`cfg/rework_config.json` 开启）之前，若生产 IDH 创建/下发返工单，现网 hf5 Qt 会按生产单流程处理返工工单——后端 `idh/work-order` 不返回 `order_type/identity_policy/new_device_sn` 等字段、`idh/task` 与 `interface/loop` 不识别返工策略/认领/回填，会出现界面显示与后端行为不一致，存在误操作风险（例如按普通生产单导号/建任务，或 reburn 新号未被识别）。
- **要求**：平台后端发布前，生产 IDH 不应创建/下发返工单（`order_type=rework` / `RW*` 产测码）；已存在的返工测试单应保持停止/不派发。该条由 VO_product_test 同步 VO_product2/代码开发；测试员只读记录，不操作生产 IDH/平台。
- **具体暴露面（VO_product_test 实测，2026-12-28）**：暴露码有两个，均为老单、`ready=false`、保留审计不得使用：
  - `GET /api/public/test/973192RW1` 仍公开可达（HTTP 200），实测 `order_type=rework, ready=false, reason=test_items_missing, sn_total=sn_count=200`（老单 `WO-20261208-001`，accepted）；按码取单仍能拿到 200 个 SN 清单。
  - `GET /api/public/test/929603` 仍公开可达（HTTP 200），实测 `order_type=rework, ready=false, reason=test_items_missing, sn_total=sn_count=288, wo_no=WO-20261215-009`（老单 shipped，自有 288 条 `wo_sn`）；按码取单仍能拿到 288 个 SN 清单。
  - 两码 `ready=false` 均无法正常建返工任务，但按码取单仍能拿到整批 SN 清单，是发布前最直接的误操作面；**发布前均不得使用；临时下线/拦截须 VO_product2 批准**，测试员不操作生产数据。
- **老返工单口径与当前派发状态**：老返工单 5 张 = **3 张 `test_code` 为空**（`WO-20261208-002`、`WO-20261210-001`、`WO-20261210-002`，不可按码取单）+ **2 张有码公开可达**（`973192RW1` / `WO-20261208-001` 与 `929603` / `WO-20261215-009`）。当前 `rework_test_record=0`、无 `RW*` 产测码关联的 `production_test_task` 在派发（`production_test_task` 6 条均为 HQSN 生产单）。
- **风险边界补充（2026-12-28 只读盘点）**：实际残余风险是「两码的 SN 清单可能被平台导入/UI 造成混淆」，**不会真正建测试任务**——973192RW1（200 SNs）与 929603（288 SNs）均 `ready=false`；IDH `POST /public/test/{code}/task` 在 `ready=false` 时按代码路径返回 400（未实测 POST）；`production_test_task` / `rework_test_record` 均为 0，平台 `results.db` 两码 0 行。**VO_product2 05:07 已裁定维持冻结（方案 B：只读监控、不动数据、不批下线）**。
