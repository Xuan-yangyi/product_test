# 版本记录（git tag）

> 仓库：`product_test`（Athena2 / SE13 算能产测工具）
> 规则：每个 tag 对应一次可部署的完整版本；本文件按时间倒序记录每个 tag 的改动内容。

| Tag | 主题 | 说明 |
|-----|------|------|
| v2.2.2 | SE13 RS485 SKIP + 日志回传 | 凤凰端子单板 RS485 自回环默认 SKIP（不误判 FAIL）；接口/老化测试日志上传 IDH `/public/test/.../log`，失败进 outbox 并保留 `log_url`；含 Qt 控制台前端构建 |
| v2.2.1 | 软件 OTA + 工单任务 + 进度可视化 | 工单任务/历史工单、TFTP 文件数进度、OEM SN/MAC 校验、eth0/eth1 联动检测、多失败语音、软件 OTA 自升级与自动回滚 |
| v2.1.17 | 多工位 + auto TFTP + SM13 新用例 | 合入 fan-pwm 分支：最多 10 工位并行产测、设备自拉 TFTP 刷机、SM13 风扇/PCIe/音频数字回环/SD/CAN/USB 用例；保留 HDMI 合并检查 |
| v2.1.16 | 以太网固定 IP + 生产页增强 | SM13 `.2` / SE13 `.3` 固定 IP 打产测网段；生产页显示接口测试进度并可查看详情；流程结束弹窗（SN/MAC + 换板提示） |
| v2.1.15 | profile 模板生效 | 接口测试按 `oem_profile` 应用配置模板（profile 优先于 ini） |
| v2.1.14 | 生产流程增强 | OEM 选号复用号池弹窗；profile 测试选项生效；测试失败也恢复 DTS |
| v2.1.13 | 生产流稳定性专项 | TFTP 生命周期、孤儿流程清理、失败快判；新增 `selftest_production.py` / `soak_production.py` |
| v2.1.11 | 生产结果落盘 | 生产流程的接口测试同步到结果页并额外落盘 |
| v2.1.10 | SM13 音频/HDMI 修正 | 补齐音频测试；HDMI/LED 不进自动测试；修复生产页加载与 booting 串口 |
| v2.1.8 | 数据保存位置 | 配置页可将日志/抓拍/报告切到 SSD |
| v2.1.7 | u-boot 识别 | 串口自动识别 + 控制台身份校验 |
| v2.1.6 | OEM 绑定回填 | 生产流程记录 OEM 绑定，IDH 批次结束后回填 |
| v2.1.5 | 生产页体验 | SN/MAC 两行显示与空号池引导；恢复 DTS 可选 sm13v1 内存型号 |
| v2.1.4 | 生产测试真机链路 | 接 SM13 真实 TFTP 升级包与 u-boot OEM 二进制烧录；cp210x 驱动包；失败快判 |
| v2.1.3 | 三路预览 + HDMI 摄像头闭环 | 调机预览新增屏幕相机；HDMI 检查改相机判黑屏，替代人工确认 |
| v2.1.2 | SM13 产品线 + 批次隔离 | 新增 SM13 产测与老化（复用 SE13 老化包）；OEM 号池/测试记录按生产批次隔离 |
| v2.1.1 | IDH 协同平台对接 | 按工单拉取生产信息与待测 SN、导入号池、测试结果自动/手动回填 |
| v2.1.0 | SE9 单机统一 | Web 产测 + SN 抓拍 + 调机预览同盒部署；DTS 弹窗、连续测试默认化、跳过烧录、健壮性 |
| v2.0.8 | 静态产线自动测试 | 非 DHCP 持续扫描 → 自动 DTS + OEM + 接口测试 |
| v2.0.7 | OEM 烧录绑定 | 烧录OEM 触发选号烧录，移除 SN/MAC 死开关 |
| v2.0.6 | 健壮性专项 | 配置持久化修复 + 后端崩溃/卡死风险修复 |
| v2.0.5 | AI 配置 + DHCP | AI 配置并入配置管理页；接口测试 DHCP 开关；SE13 配置命名/OEMconfig 模板 |
| v2.0.4 | 音频 + OEM + 凤凰端子 | 音频回环、OEM 号池烧录、凤凰端子合并、主题对比度 |
| v2.0.3 | AI 汇总 + 人工确认 | 批量 AI 分析、逐项人工确认、接口标志门禁 |
| v2.0.2 | SE13 产品线 | SE13 支持、动态路径、设备识别、AI 分析 Tab |
| v2.0.1 | SE9 稳定版 | 测试脚本入 git、profile 模板、test_type 动态切换 |

---

## v2.1.17 — 多工位并行产测与 auto TFTP

- **多工位循环**：新增 `backend/services/production/station_loop.py`，最多 10 个工位并行，
  任务持久化到 `results.db`（`station_tasks`），支持暂停/恢复/服务重启续跑；
  TFTP 共享根目录，OEM 文件名按 IP 区分（`oem_192_168_1_4.bin`）
- **auto TFTP 刷机**：`uboot.auto_tftp=true` 后流程不再主动下发 u-boot 命令，
  由设备自行从 TFTP 拉 `boot.scr`；每轮清理 SD 上的 `auto_tftp.done`，避免启动旧固件
- **新增 SM13 用例**：风扇转速（`test_fan_tach.sh`）、PCIe 回环（`test_pcie_loopback.sh`）、
  音频数字回环（`test_audio_digital_loopback.sh`）、SD 卡（`test_sdcard.sh`）、
  CAN 回环（默认关）、多组 USB 变体
- **保留**：接口测试步骤并行、HDMI 合并检查（相机优先 → 不可达转人工、双键同写）、
  以太网固定 IP、流程结束弹窗、结果落盘
- **注意**：风扇/PCIe/音频数字回环需要配套的新版内核/DTS/ATF，旧镜像下会判失败

---

## v2.1.4 ~ v2.1.16 主要变化

- **v2.1.16**：SM13 以太网打 `192.168.150.2`、SE13 打 `192.168.150.3`；生产页进度/详情；流程结束弹窗
- **v2.1.15**：接口测试按 `oem_profile` 应用 profile 模板
- **v2.1.14**：生产页 OEM 选号复用号池弹窗；profile 选项生效；失败恢复 DTS
- **v2.1.13**：生产流稳定性（TFTP 生命周期、孤儿清理、失败快判）+ 自检/压测脚本
- **v2.1.11**：生产流程结果同步到结果页并落盘
- **v2.1.10**：SM13 音频补齐；HDMI/LED 不进自动测试；生产页加载与 booting 串口修复
- **v2.1.8**：日志/抓拍/报告可切 SSD
- **v2.1.7**：u-boot 串口自动识别 + 控制台身份校验
- **v2.1.6**：生产流程记录 OEM 绑定，IDH 批次结束回填
- **v2.1.5**：SN/MAC 两行显示与空号池引导；DTS 可选 sm13v1 内存型号
- **v2.1.4**：SM13 真实 TFTP 升级包 + u-boot OEM 二进制烧录；cp210x 驱动包；失败快判

---

## v2.1.3 — 三路预览与 HDMI 摄像头闭环

- 调机预览新增第三路「屏幕（HDMI）」：与正面/背面同尺寸，自动取样判断有无画面
- HDMI 检查由人工确认改为相机自动判定：中央 ROI 统计 max 与亮像素占比，
  `max≥200 且亮像素≥0.5%` 判有画面，超时（默认 60s）判失败
- 新增 `hdmi_camera_check` 测试步骤，SE13/SM13 默认启用；原人工 `hdmi_check` 默认关闭
- 新增 `cfg/camera_config.json`：屏幕相机地址、ROI、阈值、超时均可配置
- 新增 `/api/v1/camera/screen*` 接口（状态、抓图、检测、配置）
- MediaMTX 增加 `cam_screen` 路径；推流监工支持三路独立重拉
- 相机地址约定：正面 192.168.150.9、背面 192.168.150.8、屏幕 192.168.150.10

---

## v2.1.2 — SM13 产品线与生产批次隔离

### SM13 产品线

- 新增第三条产品线 **SM13**（logo 下拉切换），与 SE13 同为 cv84x6
- 老化复用 SE13 老化包（`cv84x6_soc_aging.tgz`），按「老化时间」运行
- 接口测试初版：烧录（OEM/SN/MAC）、基础检查四项（芯片/DDR/固件/eMMC）、以太网、USB
- 新增 `cfg/SM13_cfg`、`data/SM13_test_files`、`SM13 通用接口测试` profile
- 设备识别不区分 SE13/SM13，按当前产品线执行；固定 DTS 按产品线分别存储
- DDR 检查：`show_ddr` 无效时回退 `/proc/meminfo`，允许 2GB 预留偏差

### 生产批次隔离

- 号池按批次筛选并显示批次列，IDH 批次（`IDH-工单号`）高亮
- 烧录绑定记录写入批次；建测试时把绑定关联到 test_id
- IDH 回填只回填本工单批次、烧录成功、已完成/失败的测试；调试记录不会上报
- 结果页支持按批次筛选与展示，导出 CSV 同步带上批次

### 修复

- 修复结果页批次输入框报错、迁移并发重复列、结果查询变量上限等问题
- SM13 `check_emmc.sh` 分区缺失改为判定失败，不再静默通过

---

## v2.1.1 — 对接 IDH 协同平台

### 接口

对接总管理平台公开产测接口（无需登录，工单号 + 6 位产测码鉴权）：

- `GET /public/test/{wo_no}/{test_code}`：拉取工单生产信息与待测 SN
- `POST /public/test/{wo_no}/{test_code}/sn`：批量回填 SN 测试结果

### 功能

- **协同平台配置**（`/api/v1/idh/config`）：平台地址、工单号、产测码、产品线、自动回填、启用开关；产测码保存后不回显，前端只拿到 `test_code_set` 布尔
- **拉取工单**（`/work-order`）：显示生产商、终端客户、生产型号、BOM/固件版本、数量、备注、物料明细与待测 SN
- **导入待测 SN**（`/import`）：工单 SN 写入 OEM 号池，批次 `IDH-{工单号}`，沿用现有选号烧录流程
- **回填结果**（`/fill`）：显式 results，或按号池批次 + 测试记录自动收集；测试完成时按开关自动回填
- **限流留余量**：进程内 25 次/60s，避免触发平台 429

### 说明

- 回填失败（平台不可达、SN 不属于工单）只记日志，不阻断测试主流程
- 产测码落 `cfg/idh_config.json`，权限 0600，不写日志、不返回前端

---

## v2.1.0 — 兼容 SE9 盒子的单机统一版本

### 部署形态

- Web 产测、SN 抓拍、调机预览合并运行在同一台 SE9（BM1688）盒子，浏览器只访问一个入口
- 盒子 LAN 口同时承载相机与 DUT；WAN 口接公司网/路由器
- 提供 systemd 单元、日志轮转、每日 DB/cfg 备份、健康检查定时器

### 功能

- **DTS 配置弹窗**：进入 SE13 接口测试页自动弹出；也可从标题栏「DTS 配置」重新打开；未固定时阻止启动；手动逐台切换，自动模式每台切换，OEM 弹窗默认使用该 DTS；板上已是目标 DTS 时跳过写 eMMC
- **静态连续测试默认化**：关闭 DHCP 后自动进入连续测试；状态标签「后台连续测试中 / 测试中止」；中止后可「恢复连续测试」，无需刷新页面
- **静态扫描优化**：默认只扫 `192.168.150.1`；自动扫描单 IP 走 light 模式（只 ping + 22 端口判活），轮询 3s
- **OEM 跳过烧录**：板上 SN 已在当前号池绑定时可跳过烧录，直接接口测试
- **号池状态筛选**：默认只看未使用，避免已用记录排在最前造成“选不了”的误解

### 健壮性（相对 v2.0.8 补强）

- 串口互斥、SSH 真实超时与断线重连、任务 done callback、SQLite WAL、路径穿越/命令注入防护、日志尾部读取、WebSocket 多连接、预览/SN 线程自愈、日志轮转与备份、健康检查

### 说明

- Release 不含老化二进制（约 5.2GB）
- SE13 以太网测试脚本按现场治具/网段独立维护，不在本版本统一

---

## v2.0.8 — 静态产线自动测试（非 DHCP）

### 新功能

- 接口测试页（DHCP 关闭时）新增「静态产线自动测试」卡片
- 选择配置模板 → 开启「自动模式」后：
  1. 持续扫描静态 IP 范围（默认 `192.168.150.1~254`）
  2. 发现 SE13（CV84X6）后按模板 `DTS_TYPE` 自动切换 DTS
  3. 弹出 OEM 选号窗口（预填模板的产品类型/MODULE_TYPE/DTS）
  4. 烧录成功 → 自动启动接口测试
  5. 测试结束弹出结果窗口（PASS/FAIL、SN/MAC、失败项）
  6. 人工确认后继续扫描下一台
- 一次一台；已测 IP 在离线前屏蔽，「重置已测记录」可复测
- 异常处理：DTS 失败/启动失败弹失败结果窗；取消烧录则暂停自动模式

### 稳定性修复（审查后）

- 页面刷新/首次进入时主动加载配置模板与测试项，避免模板下拉为空、模板选项未生效
- keep-alive 路由离开时停止自动模式（`onDeactivated`），避免后台持续扫描/弹窗挂起
- 引入会话号：关闭自动模式后，进行中的扫描/DTS/弹窗链路立即失效，不再继续开测
- 已测设备连续 3 轮扫描缺失才解除屏蔽，降低同一块板重复烧号风险
- 启动失败时清理残留 pending 集群；轮询加 silent 与连续失败上限
- 扫描范围校验、静默请求、空闲间隔 8s；未识别设备在状态栏明确提示
- OEM 弹窗模板默认值仅在自动模式传递，手动流程保持原行为；清空模板时清空缓存
- `DTS_TYPE` 解析忽略大小写；模板缺 DTS 时界面告警
- 烧录前读取板上已有 SN，非空默认拦截（`force` 可重烧）；释放已占用号池
- 已有 SN 时提供「跳过烧录，直接测试」，按配置 DTS 切换后直接开测
- 接口测试页扫描框右侧新增「DTS 配置」按钮（参考 10.80.40.68）：扫描前固定 DTS，开始测试时逐台切换；每次进入/刷新页面均弹出配置窗；未固定时阻止测试
- 配置管理页新增 DTS_TYPE 编辑；新增 `PUT /config/profiles/{name}/dts`
- 开始按钮右侧显示当前设备 DTS
- 修复点击「开始测试」无响应（`isSE13Line` 未定义）
- 测试结果弹窗显示成功/失败原因，提示更换设备，按钮「已换板，继续扫描」
- 自动卡片更名「静态产线连续测试」

### 后端

- `get_profile` 返回 `dts_type`（解析 profile 的 OEMconfig.ini）
- 新增 `GET /oem/device-info`（读取板上 OEM 信息）
- `POST /oem/burn` 增加已有 SN 拦截与 `force` 参数

### 验证

- 前端 `npm run build` + `vue-tsc --noEmit` 通过
- `GET /config/profiles/SE13 S64-A0-A3-10` 返回 `dts_type=cv84x6_se13v1_32G`
- **未做真机联调**：服务器当前无 `192.168.150.x` 网口，静态自动流程需在产线工位验证

---

## v2.0.7 — OEM 烧录绑定「烧录OEM」

### 变更

- 「烧录OEM」默认勾选：点击「开始接口测试」→ 弹出 SN/MAC 选号窗口 → 烧录成功 → 自动启动测试；关闭/取消弹窗则不启动
- OEM 烧录一次仅支持 1 台设备；批量测试需取消勾选「烧录OEM」
- 删除测试参数区独立的「OEM 烧录（选 SN/MAC）」按钮
- 删除「烧录SN」「烧录MAC」复选框（InterfaceTestView / ConfigManageView 均不再展示；后端原本就跳过这两个用例，配置键保留兼容）
- 手册更新至 v2.4.4；图文版新增 v2.4.4

### 验证

- 前端 `npm run build` 通过
- 后端 / 接口未改动，无需迁移；现有号池、绑定总表数据不变

---

## v2.0.6 — 健壮性专项

### 修复（Bug）

| 问题 | 根因 | 修复 |
|------|------|------|
| 配置管理页修改的测试选项刷新后恢复原值 | 保存只写 `cfg/profiles/index.json`，读取却优先 `cfg/profiles/<name>/profile.json` | 保存时双写，读取按 `updated_at` 取较新一份；`profile.json` 原子写入 |
| 删除运行中的测试集群，子测试仍在跑 | `delete_cluster` 是同步方法，调用 async `stop_test` 未 `await` | 改为 `async def` 并 `await`，API 路由同步修改 |
| 同一串口可能被两个任务同时使用 | `acquire_serial` 在 `open()` 后 `finally` 里立即释放锁 | 锁持有到 `release_serial`；打开失败/异常、`start_test` 失败/取消时均释放；`close()` 异常不阻断解锁 |
| 远端命令不退出会永久占用测试线程 | `recv_exit_status()` 自身没有超时 | 等待 `channel.status_event`，超时关闭 channel 并返回 -1 |
| 前端构建不完整时后端启动失败 | 只要 `dist` 存在就 mount `StaticFiles(dist/assets)` | 仅在 `assets/` 目录存在时 mount，SPA 回退保留 |
| OEM 烧录空选择触发 500 | 未校验 `sn_ids/mac_ids`，生成 `IN ()` 后 `sn_rows[0]` 越界 | 校验非空且各 1 个 |
| 设备离线时老化线程永久等待 | `while not is_ip_alive(): sleep(10)` 无上限 | 增加 30 分钟等待上限，超时返回失败 |
| 结果接口每请求重复建 DB engine | `get_result_service()` 每次 `new ResultService()` | 模块级单例复用 |
| 上传 OEM 配置可覆盖任意配置 | 直接用 `file.filename` 拼路径 | 取 `os.path.basename` 并校验非空 |
| `index.json` 损坏后所有 profile 接口 500 | `json.load` 无保护、写入非原子 | 临时文件 + `os.replace`；损坏时从 profile 目录重建 |

### 健壮性改进

- `start_test` 中 SSH 连接、设备信息采集（多条串行 SSH 命令）移入线程池，避免阻塞 uvicorn 事件循环（多设备启动不再出现页面“假死”）。

### 验证

- `PUT /config/profiles/{name}/test-options` → 再次 `GET` 返回新值；`profile.json` 落盘一致；还原后仍一致（RESULT: PASS）。
- 串口锁并发测试：第二任务等待、释放后可获取、`close()` 抛异常仍解锁（RESULT: PASS）。
- 重启后端后配置保持；`DELETE /tests/cluster/{不存在}` 返回 404；健康检查正常。

### 已知未处理（后续版本）

- 老化监控 `monitor_aging` / 上传等长步骤只检查步骤间停止标志，步骤内部无法立即中断。
- 大日志文件（数百 MB）仍为整文件读取，后续改为尾部读取 + 线程池。
- captures 接口的 `sn` 参数未做路径白名单校验。

---

## v2.0.5 — AI 配置窗口 + 接口测试 DHCP 开关

- **AI 配置**并入「配置管理」页右侧 Tab：端点 / 模型 / API Key / 引擎偏好（auto|claude|api）/ max_tokens / temperature；保存热加载、无需重启；一键测试连接；Key 不回显（仅尾号）。
- **接口测试 DHCP 开关**：默认关闭 → 静态 LAN 口 `192.168.150.1~.254`；开启 → 动态网段 `10.80.40.1~.254`；切换自动填充起止 IP 并记忆；老化测试不变。
- **SE13 配置命名**：`SE13 S64-A0-A3-10`；配置页按 profile 的 `test_type` 加载测试项。
- **SE13 OEMconfig 模板**：内置固定字段模板（PRODUCT_TYPE/MODULE_TYPE/VENDER/DTS_TYPE/HW_VERSION/PRODUCT/CHIP）；SE13 隐藏旧「写入OEM」开关，后端跳过旧流程，SN/MAC 统一走 OEM 烧录弹窗。
- 手册更新至 v2.4.2，补充「标志位写入时机」（INTERFACE_FLAG 0x80 / AGING_FLAG 0x81）。

---

## v2.0.4 — 音频 + OEM 烧录 + 凤凰端子 + 对比度

- **音频回环**：`check_audio_all.sh` 验证 case_a/case_b，8ch/16k/32bit/12s 参考音频，自动提权，输出 `QA_PASS_AUDIO`/`QA_FAIL_AUDIO`。
- **OEM 烧录**：SN/MAC 号池（CSV 导入、`unused→reserved→used`、防抢号）、左 SN 右 MAC 选号弹窗、DTS 下拉/自定义/仅切换 DTS、SN↔MAC 绑定总表导出；按产品线隔离 `oem_cfg_data/A2|SE13|SM13`；修复 MAC 大小写与 SE13 SN/DEVICE_SN 键名误判；10.80.40.51 端到端 11 字段 PASS。
- **凤凰端子**：`test_phoenix.sh` 合并 CAN/RS232/RS485 双向校验，UI 三项任一勾选只执行一次。
- **主题**：全局 Element 暗色变量 + `light-surface` 浅色面隔离，提升次要文字对比度。

---

## v2.0.3 — AI 汇总分析 + 人工确认 + 接口标志门禁

- 测试结果页 AI 汇总分析：范围支持勾选设备 / 批次 / 当前筛选；按产品线分节；页内弹窗展示，支持打印/导出；报告落盘 30 分钟。
- 人工检查（LED/HDMI/电源键/复位键/RTC）逐项弹窗确认。
- 阶段排序：上传 → 烧录 → 自动测试 → 人工确认 → 接口标志 → 清理。
- 接口标志仅在所有已选项通过后执行，任一失败跳过并记录原因。
- 详情页 AI 分析 Tab；Claude 优先、API 兜底；`setup_ai.sh` 一键配置。
- 修复：路由冲突 `/results/clusters` → `/result-batches`；报告内存存储丢失改为磁盘。

---

## v2.0.2 — SE13 产品线支持

- SE13 设备识别（`bm_version` 优先，修复误报 SE9/bm1688）、SSH banner 静默、启动显示实际 IP、IP 扫描超时 30s→120s。
- 动态测试文件路径 / 数据目录；上传自动注入、清理强制末尾。
- 19 个 SE13 脚本自动提权；移除 4 个脚本 main 之前误触发的 PASS/FAIL 哨兵。
- 老化：按产品线区分参数、单实例、完成检测（AGING_PASS_ALL）、温度曲线解析、按 bm_version 选包。
- 测试结果详情页新增 AI 分析 Tab（系统日志 / 老化日志 / AI 分析）。

---

## v2.0.1 — SE9 接口测试稳定版

- 测试脚本和 OEM 配置纳入 git（约 52MB），排除 data.bin 与老化 tgz。
- 新增 profile：`SE9通用接口测试`（24 cases）、`BM1688 EVB 通用接口测试`（22 cases），保留 `SE9-16-BP1-18`。
- 前端由 profile 驱动 `test_type`，选择模板后自动切换测试类型并勾选用例。
- `config_service.get_profile` 返回 `test_type` / `test_options`。
- README 增加 release badge、老化包下载说明。
