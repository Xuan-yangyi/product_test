# 下一批打包候选清单（不部署，2026-12-26）

基线：live `2.2.19` 冻结；本清单仅登记下一批候选，未打包、未部署、未重启。

## 工具/脚本（OEM 清除 + 反复接口测试）

| 文件 | 工作区 md5 | 说明 |
|---|---|---|
| `scripts/oem_clear.py` | `56d7227326e48d3fc70da515f434ea8e` | 原子 flock 备份-清零；identity/all 校验备份 DEVICE_SN 与 expected_sn；备份/校验失败即中止 |
| `scripts/repeat_interface_test.py` | `1ec3d04582498c2093605a0c20c6ad82` | 跑批/并发检查/报告；`--dut-ip` 缺省取 `--device-ip`、端口默认 22；终态后先等自身租约释放≤25s；外部占用记 `lease_other` |
| `docs/interface-repeat-test-plan-20261226.md` | `54cced7cd274b745791575c2b8062f07` | 计划、6.1–6.8 实测与硬约束（10:50 已去重编号） |
| `docs/oem-clear-and-repeat-interface-test-plan.md` | `cf876374f82ac80b1c343126426b63ef` | 工具使用与 C-13/F-16 状态 |
| `docs/pm-platform-analysis-20261226.md` | `cefecb71ae15910fc60c3c7d198dd9c8` | PM 分析/矩阵第 8 节最终计数 |

已同步 SE9 `/data/product_test/scripts/` 与 `/tmp/`：oem_clear `56d72273…`、repeat `1ec3d045…`；`docs/interface-repeat-test-plan-20261226.md` 第 6.9 节记录 C-02 并发窗口根因与 flock 修复。

## 服务端修复（工作区已改、未上机）

| 文件 | 工作区 md5 | 说明 |
|---|---|---|
| `backend/services/test_manager.py` | `181608ac83c202d2ecb9524f110f6434` | `_starting` 启动窗口守卫；`_clear_interface_flag` 加 3 次尝试（首次+2 重试、间隔 1s、保留 stderr 摘要）；含测试 |
| `backend/services/test_executor.py` | `06f44066ad5b02d181a1e79a634b8e5a` | abort/run 的 skip entry 补 `notes`，修 `/tests` 与 `/results` 不一致 |
| `backend/services/aging_archive.py` | `90cca253930c2184d14a23941e670a0c` | full 归档增加 >10MB 文件过滤（`--exclude-from`），统计并入 `meta.device_excluded` |
| `backend/tests/test_create_validation.py` | `3d9f1969212326fccaa97264533555c5` | start 启动窗口回归 |
| `backend/tests/test_executor_stop_inflight.py` | `13da165db2b10c2844cc436ba1512133` | abort skip notes 回归 |
| `backend/tests/test_identity_preflight.py` | `ad83f837a7df27daab0a755f4d5c66f1` | INTERFACE_FLAG 首次失败第二次成功、3 次仍失败拒绝 |

全量测试：509 passed / 1 skipped / 0 failed。

## 未决/前置

- 缺 DEVICE_SN 时 `test_manager` 仍用 `sn1 or sn0` 兜底；若 SN 仍在、DEVICE_SN 已清，可能不 409。建议下一批改为 SE13/SM13 接口测试强制要求 `sn1` 非空，并补单测。
- `repeat_interface_test.py` 已改为 `--dut-ip` 缺省取 `--device-ip`、端口默认 22；默认参数冒烟 SE13 2/2、SM13 2/2 PASS。
- **`_clear_interface_flag` 单次 sudo 无重试（VO_product_test 10:55 新增）**：SM13 `36e4f1f4-390` start failed「无法清除 INTERFACE_FLAG，拒绝启动测试: [sudo] password... 1+0 records...」，后续轮次正常，疑首次 sudo/输出采集瞬态。**已在工作区修复**：`test_manager.py 181608ac` 改为 3 次尝试（首次+2 重试、间隔 1s），失败文案保留最后 stderr 摘要；单测 `test_clear_interface_flag_retries_transient_failure`、`test_clear_interface_flag_refuses_after_all_retries` 通过。未打包、未部署。
- **`/results/{id}` 字段规范差异（VO_product_test 10:57，低优先级）**：`result_label` 恒为 null（`/tests` 有 PASS/FAIL/STOP），`stop_reason`/`error` 在 `/results` 为 `""` 而 `/tests` 为 `null`。不影响 N-07 主要字段一致性，建议下一批统一口径（`/results` 补 `result_label`，空值统一为 `""`）。
- 以上均为 2.2.20/下一批候选，VERSION 保持 2.2.19；未打包、未部署、未重启，等待 PM 批准。

## 2026-12-26 12:45 热修（已上机，VERSION = 2.2.19-hf2）

真板模拟第一圈在 SM13 上发现两个阻断缺陷，已修复、跑全量测试并部署 SE9：

| # | 缺陷 | 证据 | 修复 | 文件 |
|---|---|---|---|---|
| HF-1 (P0) | `_verify_oem` 比较 MAC 不去分隔符：工单 `E0:A5:09:03:10:01` vs 设备回读 `e0a509031001` 误判不一致 → 任务 `oem_failed` | 任务 `e531d84cce16` 12:42:37 stopped「MAC0 不一致：设备=e0a509031001 期望=E0:A5:09:03:10:01」 | 新增 `_norm_mac` 去掉 `: - . 空格` 后比较；单测 `test_verify_oem_accepts_mac_with_separators` | `interface_loop.py 5884c33f` |
| HF-2 (P1) | DDR 容量检查在 `show_ddr SIZE:0GB` 时只看 `/proc/meminfo`；SM13 32G 板 29.8G 被 TPU/CMA 保留，MemTotal 仅 2.5G → 实际算成 3GB，期望 32GB，**每块板必挂** | 测试 `d7694511-ce9`：`DDR检查失败: 实际 3GB 不在期望 32GB（允许 -2GB）`；dmesg `Memory: 2551924K/32493568K available` | 优先解析 dmesg `Memory: avail/total` 的 total（含保留内存），再退 meminfo；容差改 -2/+1GB | `config_service.py 8dacced3` |

验证：`pytest backend/tests` = **510 passed / 1 skipped**；SM13 第二轮任务 `f23276515293` / 测试 `5ccd67ff-6a2`：DDR 通过，13 pass / 5 fail / 2 skip，5 个 fail 全部是夹具未接（eth1 NO-CARRIER、adau1372、pwmfan、USB1/UART0 CP210x、USB0/RTC CP210x），流程本身完整走通（claim→OEM 校验→18 步→结果落库→失败自动停→不置 INTERFACE_FLAG→清理）。

未覆盖：U-Boot 自动 TFTP + 全量刷机段（SM13 板运行 U-Boot 与包内 fip 不一致，`boot0` md5 `8ca70329` ≠ 包 `c7945890`，SD config.txt 存在但未触发 TFTP）；SE13 板离线待恢复。

## 2026-12-26 13:16 SM13 循环验证（2.2.19-hf2）

- 失败路径（`9JP3UBCN`，31 项全开）连跑 **5 轮**：每轮 13 pass / 5 fail / 2 skip，失败集合完全一致（eth1 NO-CARRIER、adau1372、pwmfan、USB1+UART0 CP210x、USB0+RTC CP210x），每轮 ~64s；`INTERFACE_FLAG` 保持 0，`leases=[]`，任务删除后无残留。
- 通过路径（`FLOWVAL1`，关掉上述 5 个夹具项）连跑 **3 轮**：每轮 **14 pass / 0 fail / 1 skip**（HDMI 相机项无人值守跳过），`set_interface_flag` 通过后回读 `INTERFACE_FLAG=0x01`，claim `passed`（BG0000/0001/0002），`leases=[]`。第 2/3 轮开头自动清掉上一轮的 0x01 再置位，验证了 `_clear_interface_flag` 正常。
- 结论：SM13 平台侧取号→OEM 校验→18 步→结果落库→置/清标志→租约释放全链路稳定；剩余失败均为夹具未接，非软件问题。

## 2026-12-26 13:36 adau1372 / pwmfan 失败根因（非固件缺失）

- 现象：SM13 测试 `9JP3UBCN` 稳定挂 `音频数字回环: adau1372 card/i2c not ready`、`风扇转速: 找不到 pwmfan fan1_input`。
- 根因：板子在 **OEM 被清空（DTS_TYPE 为空）的状态下重启**，U-Boot `setup_sophgo_dts` 落回默认 `config-cv84x6_wevb_emmc`（实测 live DT `compatible=linux,dummy-virt`、`sound_iis0_es8390=okay`、无 adau/pwm-fan 节点）。i2c 0x3c 硬件在、KO 能加载，但 DT 没节点 → 驱动不绑定。
- 处置：写回 OEM（`DTS_TYPE=cv84x6_sm13v1_32G`）→ 置 ATFT 标记（避免误触自动刷机）→ 重启。之后 live DT 出现 `i2c 2-003c`、`/proc/device-tree/pwm-fan`、`hwmon0=pwmfan`（fan1_input=2497 RPM）。
- 复测（测试 `90370de1-a12`，`9JP3UBCN` 第 9 号）：**16 pass / 2 fail / 2 skip**；`音频数字回环`、`风扇转速`、`USB0+RTC UART回环` 全部通过；剩 `eth1 NO-CARRIER`（网线未接）与 `USB1+UART0 CP210x`（桥未插）。
- 结论：这两个"失败"是**清 OEM 后未写回 DTS 就重启**造成的假故障，不是固件缺节点，也不是脚本问题；平台侧应加防护（清 OEM 后禁止在 DTS 为空时进入测试/重启后校验 DTS）。

## 2026-12-26 13:58 SM13 真实刷机流程实测（负结果）

前置全部就绪后按用户 13:50 确认执行：
- ATFT 标记=0（已清）、SD `config.txt`：`ipaddr=192.168.1.10`/`serverip=192.168.1.4`（mmc 1:1 FAT32 可挂载）
- SE9 TFTP `0.0.0.0:69` root=`data/Firmware/SM13` 实测可读：oem_192_168_1_10.bin（SN 0009）、boot_fip.scr、boot_emmc.scr、fip.bin、gpt.gz、boot.1-of-1.gz、data.1-of-1.gz、rootfs/rootfs_rw 分片
- 重启 SM13

结果：**没有发生 TFTP**。
- 12s 内板子回到网络（ping OK），无 `boot_fip/fip/rootfs` 大文件传输；`/boot/boot.itb` md5 `1b572896` 未变、mtime 仍 12-21 16:02；rootfs 未替换（静态 IP 配置仍在）；ATFT 标记仍为 0
- 旁证：本次启动内核 MAC 变为 OEM 里的 `e0:a5:09:03:10:0a`（说明 U-Boot 读到了 boot1 OEM 并正确设置 MAC），但**从未发起 `oem_192_168_1_10.bin` 的 RRQ**

结论：这块 SM13 的 U-Boot **没有进入 `board.c::tftp_update_try` 分支**（两次实测：12:25 与 13:50）。可能原因：① U-Boot 侧 `mmc 1` 不是这块 SD（Linux 下 SD=mmc1/29310000，U-Boot 编号可能不同）；② 该 U-Boot 构建未包含 SD config.txt 自动升级补丁。两者都只能靠 U-Boot 串口那行日志区分（`config.txt found on SD` / `not found`）。
影响：平台无法在本板验证「U-Boot 拉 OEM + 全量刷机」段；OEM 写入目前走 SSH（`oem_clear restore`，结果等价于 cvi_oem_merge），其余链路已验证。SE13 的 ATFT 标记曾被置位，说明 SE13 的 U-Boot 跑过该分支，属板级/构建差异。

## 2026-12-26 14:12 更正：SM13 真实流程按正确顺序执行成功（此前"U-Boot 不进流程"结论作废）

按用户指示的顺序重跑：**先清全部 OEM → 重启 → 立刻用产测码建轮询任务**（任务在重启后约 1s 创建，先写 oem_192_168_1_10.bin 再开 TFTP）。

结果：**完整流程成功**
- U-Boot 拉取 `oem_192_168_1_10.bin` → `cvi_oem_merge` → boot1 OEM 变为 `HQDZTM0BFABBF0011` / MAC `e0a50903100c` / DTS `cv84x6_sm13v1_32G`
- 随后完成全量刷机：`/boot/u-boot.env` 消失、`/etc` 时间戳变 12:44（新 rootfs）、netplan 回到默认 DHCP、`/data` 重建
- 刷机完成后 ATFT 标记被置位（回读字节 `54 46 54 41`）
- 轮询任务（`a42c4f634ce3`）取到新 DEVICE_SN `HQDZTM0BFABBF0011`，校验通过并跑完 18 步：**17 pass / 1 fail / 2 skip**，唯一失败是 `USB1+UART0回环`（板上 `lsusb` 只有 root hub，CP210x 桥未插）
- 结论：**"清 OEM → 重启前/同时建产测码轮询任务" 的流程是通的**；此前 12:25/13:50 两次失败是因为 OEM 未清空、任务未在重启窗口内创建，不是 U-Boot 缺能力。先前写入本文档的"U-Boot 不读 SD/不进流程"结论作废。

副作用与注意：
- 全量刷机会重置 rootfs 网络配置（本次仍由 DHCP 拿到 .10）；刷后当前运行 MAC 仍是 merge 前的 `03:10:0a`，下次重启才会变为 OEM 里的 `03:10:0c`
- 再跑一次需重新清 OEM + 确保 ATFT 标记为 0，并在重启后 1~2s 内建任务

## 2026-12-26 14:03 SM13 真实流程成功跑通（更正 13:58 的负结论）

按用户 14:00 指示的顺序执行：**清全部 OEM → 清 ATFT → 重启 → 1 秒内创建产测码轮询任务**（`9JP3UBCN`，工位 2）。

结果：**U-Boot 自动 TFTP 全流程成功**
- 任务 `a42c4f634ce3` 领取 SN `HQDZTM0BFABBF0011`，`oem_192_168_1_10.bin` 在 U-Boot 取 OEM 前已就绪
- 板端结果：`SN/DEVICE_SN=HQDZTM0BFABBF0011`、`MAC0=e0a50903100c`、`MAC1=e0a50903110c`、`DTS_TYPE=cv84x6_sm13v1_32G`（证明 `cvi_oem_merge` 已执行）
- ATFT 标记被置位（`block1 = ATFT`），说明 fip/boot/rootfs/data 全部刷完并走了成功路径
- rootfs 被替换（netplan 回默认 DHCP、`/etc` mtime 1970-01-01 12:44）、/data 被重建（Qwen3VL/docker/lost+found），`boot.itb` md5 仍 `1b572896`（同版构建）
- 测试 `195e0f4d-6ca`：**17 pass / 1 fail / 2 skip**，唯一失败 `USB1+UART0回环`（板端 `lsusb` 只有 root hub，CP210x 未插到板子 USB1）

结论修正：13:58 的"U-Boot 不进流程"是**时序问题**——OEM bin + TFTP 必须在 U-Boot 取 OEM 之前就绪，且任务要在重启后立刻创建（板子处于 SSH 不可达窗口）。按"清 OEM → 重启 → 立刻起任务"的顺序可以稳定触发。
现场收尾：刷机后 netplan 已改回静态 `192.168.1.10`（保证 18020 映射）；板子下一次重启 MAC 会用 OEM 的 `e0:a5:09:03:10:0c`。

## 2026-12-26 14:17 FLOWVAL1 真实流程 + 全部 PASS

按同一顺序（清全部 OEM → 清 ATFT → 重启 → 1s 内建 FLOWVAL1 任务）再跑一轮：
- 任务 `d44631b00955` 领号 `HQDZTM0BFABBG0003`；日志可见 `oem_fetched（512B）` → rootfs 分片传输 → 板子重启回网 → OEM 校验通过 → 测试
- 板端：`SN/DEVICE_SN=BG0003`、`MAC0/MAC1=03:12:04/03:13:04`、`INTERFACE_FLAG=0x01`、ATFT 标记置位、`/etc` mtime 14:16、`/data` 重建 → 全量刷机完成且 OEM 来自 U-Boot 合并
- 测试 `b73eb569-11a`：**14 pass / 0 fail / 1 skip**（HDMI 相机无人值守跳过），`Set Interface Flag` 通过；claim `BG0003=passed`
- 说明：刷机后 netplan 回默认 DHCP，DHCP 仍分到 .10；为保住 18020 映射，已重新写回静态 `192.168.1.10`（bench 便利，非产线默认）

## 2026-12-26 15:5x 语音播报：USB 音响自动识别 + 音量 50%（已上机）

- 现场：SE9 插了 USB 音响 `8087:1024 Philips SPA3700`，枚举为 ALSA card 3（S16_LE/48k/2ch）；原配置写死 `hw:1,1`（cv186x_dac / i2s0）。
- 改动 `backend/services/production/audio_prompt.py`（md5 `a96f78bc`）：
  1. 新增 `_parse_cards` / `_resolve_devices`：读 `/proc/asound/cards`，有 `USB-Audio` 就用 `hw:<n>,0`，否则回退配置的 `devices`（i2s0）
  2. USB 分支用 `amixer -c <n> sset PCM <volume_percent>%` 设音量并 unmute（默认 50%）
  3. USB 时跳过厂商 tinyplay，直接 aplay（tinyplay 只适配 cvitek 声卡）
- 配置 `cfg/production_config.json`：`audio.auto_device=true`、`audio.volume_percent=50`，`devices` 保留 `["hw:1,1"]` 作为 i2s 回退（改前已备份 `production_config.json.bak-audio-*`）
- 验证：`resolved=(['hw:3,0'],3)`；日志 `播放语音: st15_ok.wav -> ['hw:3,0']`；播放后音量仍 `PCM 128 [50%]`
- 单测 `backend/tests/test_audio_device.py` 5 条；全量 **515 passed / 1 skipped**
- 服务已重启（`2.2.19-hf2`），无活动任务；配置每次播放重新读取，调音量/换设备不需重启

### 2026-12-26 16:0x 语音播报"加速/尖音"修复（已上机）

- 现象：USB 音响播报"工位15，测试成功"像加速播放、听不清。
- 根因：提示音 WAV 是 **16kHz**，Philips SPA3700 原生 **48kHz**；用 `hw:3,0` 播放时设备按 48k 时钟播 16k 数据 → 约 3 倍速。实测：`st15_ok.wav` 时长 2.66s，`hw:3,0` 只用 1.05s 播完，`plughw:3,0` 用 2.81s。
- 修复：`_resolve_devices` 对 USB 声卡返回 **`plughw:<n>,0`**（ALSA plug 层做 16k→48k 重采样）；单测同步更新。
- 验证：`resolved=(['plughw:3,0'],3)`，日志 `播放语音: st15_ok.wav -> ['plughw:3,0']`，音量仍 50%。

### 2026-12-26 16:2x 语音播报双音源：i2s 16kHz / USB 48kHz（已上机）

- 需求确认：i2s 走 16kHz 原音源，USB 音响走 48kHz，按检测到的声卡自动选目录。
- 实现（`audio_prompt.py` md5 `9c170a93`）：
  - `_audio_dir_for(cfg, usb_card)`：USB 时用 `dir_usb`（默认 `data/audio48`），否则用 `dir`（`data/audio`）
  - `_pick_files(..., audio_dir=...)` 支持传入目录；`_worker_loop` 先解析设备再选目录
- 音源：`data/audio48/` 由 `data/audio/`（16kHz）离线重采样生成，282 个文件、161MB；**原文件未改动**
  - 16k→48k 用 numpy 窗函数 sinc（3 倍上采样）+ int16 限幅
- 配置：`audio.dir_usb="data/audio48"`、`auto_device=true`、`volume_percent=50`
- 验证：`pick usb → data/audio48/st15_ok.wav（48kHz/2.66s）`；`pick i2s → data/audio/st15_ok.wav（16kHz/2.66s）`
- 补充：i2s 声卡本身支持 8k–48k（`hw:1,1` HW Params `RATE: [8000 48000]`），后续如需单一音源也可全 48k

### 2026-12-26 16:3x 版本标记 2.2.19-hf3（音频改动补记）

- hf2 之后又上了两组音频改动（USB 自动识别 + 16k/48k 双音源 + 倍速修复），版本号补齐为 **2.2.19-hf3**。
- 归属：`audio_prompt.py 9c170a93`、`test_audio_device.py d060c01b`、`data/audio48/`（282 文件）、`production_config.audio.{auto_device,volume_percent,dir_usb}`。

### 2026-12-26 16:5x 接口循环增加语音播报（2.2.19-hf4）

- 问题：产测码接口循环 PASS/FAIL 没有声音——原来只有生产/集群流程（flow_manager）调 `audio_prompt.play_result`。
- 改动：
  - `interface_loop.py`（`5ff34e27`）新增 `_play_prompt(ok, fails)`，在 `_wait_test` 出结果后调用；复用同一套音频（USB/i2s 自动识别、16k/48k 双音源、50% 音量）；播报失败只记日志
  - `audio_prompt.py`（`fae3f499`）新增 `log/audio_prompt.log` 审计（`play <文件> -> [设备]`）；失败项关键词补 `以太网 → eth`
- 验证：接口循环 BG0011 通过后审计日志出现 `play st02_ok.wav -> ['plughw:3,0']`（工位 2，USB 48k，50%）
- 本轮附带跑过的 SM13 轮次：BG0009 / BG0010 / BG0011，均 14 pass / 0 fail / 1 skip

### 2026-12-26 16:0x 异常记录：未使用的 SN 被记 failed（待查）

现场一次对齐失误 + 一处数据异常：
1. 16:02 重启后先写 BG0013 OEM 时 `restore` 静默失败（板端仍是 BG0012），任务 `febe1839e366` 建出来即 `oem_failed`；该任务被删除后其 claim 变成 `burned`（未跑测试），已手工删除该行并重跑。
2. 随后任务 `8b9a2feabb69` 正常领 BG0013 并通过（测试 `507ffe69-01b`，14 pass / 0 fail / 1 skip），但同一 `task_id` 名下**多出一条 BG0014 `failed` 的 claim**（updated_at 16:00:23，该任务从未使用 BG0014）。已记录后删除该行，属**待查平台疑点**：
   `select * from interface_loop_sn_claims where device_sn='HQDZTM0BFABBG0014'` → `{status: failed, task_id: 8b9a2feabb69, seq: 14}`
- 结论：号池被"未使用却标 failed"的行占用会影响后续取号，需要在 2.2.20 前查清 claim 写入路径（`set_work_order_sn_claim` / `_mark_sn_burned` / 并发 replace）。

### 2026-12-26 16:1x 接口循环：所有异常状态都播报（2.2.19-hf5）

- 需求：接口测试阶段任何异常都要有声音（之前只有 PASS/FAIL 结果播报，`oem_failed` 等静默）。
- 改动 `interface_loop.py`（`f6380cb3`）在以下出口调用 `_play_prompt(False, [...])`：
  1. 工位租约丢失
  2. 工单没有可用 Device SN（任务暂停）
  3. **OEM 检查失败（oem_failed）** ← 用户反馈的漏点
  4. 设备不可用/`waiting_ssh` 超时（任务暂停）
  5. 测试失败且无失败项明细时，用 `err` 兜底播报
  6. 等待换板超时（设备未断电/未上电）
  7. worker 异常退出（任务暂停）
- 播报文件：命中已知失败项用 `item_<key>.wav`/`stNN_<key>.wav`，未知状态回退 `stNN_fail.wav`
- 版本 `2.2.19-hf5`；单测 53 passed（interface_loop）
- 实测：
  - OEM 不匹配 → 任务 `0f17c428e0f0` `oem_failed` → 审计 `play st02_fail.wav -> ['plughw:3,0']`（16:02:37）
  - 正常通过 → 任务 `aee750298924` 测试 `fe48135b-53e` 14 pass → 审计 `play st02_ok.wav`（16:03:48）

### 2026-12-26 16:2x 9JP3UBCN 列入禁用（2.2.19-hf6）

- 用户口径：`9JP3UBCN` 是**正式工单，禁止使用**；SM13 测试只用 `FLOWVAL1`。
- 平台加固：`interface_loop_api` 新增 `_forbidden_test_codes()`，读取 `production_config.forbidden_test_codes`；命中直接 400：
  `{"detail":"产测码 9JP3UBCN 是正式工单，禁止用于测试；请使用流程验证工单（如 FLOWVAL1）"}`
- 配置：`forbidden_test_codes: ["9JP3UBCN"]`
- 验证：POST 9JP3UBCN → 400；FLOWVAL1 dry-run → 200
- 文档：SOP 禁止事项第 7 条、测试计划数据章节已更新（HTML 同步）

### 2026-12-26 16:15 FLOWVAL1 恢复 31 项后首轮（真实失败）

- 代码开发把 FLOWVAL1 的 5 个夹具项重新启用（PUT work-orders，31 项 = interface 23 + aging 8），平台拉取确认 5 项均为 True。
- 测试 `d19e48e6-1fd`（任务 `8d22b404743f`，SN `HQDZTM0BFABBG0015`）：**16 pass / 2 fail / 2 skip**
  - ✅ 以太网、音频数字回环、风扇转速、DDR、eMMC、SD、I2C×2、UART1、CAN、PCIE 全部通过
  - ❌ `USB1+UART0回环`：USB1 下未找到 CP210x（桥未插）
  - ❌ `USB0+RTC UART回环`：USB0 下未找到 CP210x（桥未插）
  - skip：HDMI 相机（无人值守）、Set Interface Flag（有失败项，按设计跳过）
  - 板端 `INTERFACE_FLAG=0x00`（失败未置位，正确）；claim `BG0015=failed`
- 说明：之前的“14 pass”是 5 个夹具项关闭时的结果，不代表 USB/UART/eth/风扇通过。
- 并发观察：16:09:36 另一个会话在工位 2 又建了一个任务，把我 16:09:52 的任务替换成 `station_busy`；**同工位重复建任务会静默替换前一个**（UI/多会话下需要提示，记为待改进）。

### 2026-12-26 16:4x ATFT 管理工具 + 固件更新路径说明

- 澄清：ATFT（boot1 block1）只控制 SD 自动 TFTP 全量刷机，不阻断固件更新；固件更新可走 OTA（`ota_update.sh`，不经 U-Boot）、串口 U-Boot、或"显式清 ATFT + 重启"。
- 新工具 `scripts/oem_clear.py autotftp`（md5 `1fea083a`，已部署 SE9）：
  - `--ip X` 只查（显示 marker hex 与 set/clear 及含义）
  - `--clear --yes` 清除（下次重启允许自动刷机）
  - `--set --yes` 置位（跳过自动刷机）
- 设计原则：测试失败不自动清 ATFT，避免夹具类失败造成重启即全量刷机。
- SOP 新增 §7.7 记录上述口径。

### 2026-12-26 16:35 SM13 自动刷机模式（2.2.19-hf7）

- 用户口径：SM13 产测就是要刷机，不要 ATFT 标志挡路。
- 改动：
  - `oem_service.clear_autotftp_marker(ip)`（md5 `b03f51a0`）：SSH 清 boot1 block1 并回读校验
  - `interface_loop`（md5 `a7b53eea`）：`_auto_flash()`（SM13 且 `uboot.sm13_auto_flash`，默认 true）；`_write_oem_item` 写完 OEM 自动清 ATFT；`_check_device` 在 auto-flash 下 OEM 不匹配时进入 `waiting_flash` 等待重启刷机（300s），不再立即 `oem_failed`
  - 配置：`uboot.sm13_auto_flash=true`
- 实测（任务 `10ce27806c94` / 测试 `eaab32b7-894`）：
  1. 建任务后 ATFT 自动从 `5446 5441` 变为全 0（工具 `oem_clear.py autotftp` 复核）
  2. 重启 → TFTP 拉 rootfs/rootfs_rw 全量刷机 → 启动 `BG0016` / MAC `e0a509031211`
  3. 测试 16 pass / 2 fail（USB1+UART0、USB0+RTC 回环未插，符合预期），`INTERFACE_FLAG=0`
  4. 刷机成功后 U-Boot 重新置位 ATFT（下次任务开始时平台再清）
- SOP 新增 §7.8；关闭方式 `uboot.sm13_auto_flash=false`（仅纯流程验证用）。

## 2026-12-26 16:41 2.2.20 已发布（步骤实时进展 / 工单与循环详情日志 / SM13 接口测试合并）

用户 16:2x 反馈四点，本版一次修完并上机 SE9（**VERSION/health = 2.2.20**，后端+console 已重启）：

1. **步骤进展只显示已完项**（详情页看不到当前在跑哪一项，上传测试文件一阻塞就像卡死）
   - `test_executor.py`：新增步骤计划 `_plan` 与在途步骤 `_inflight`；`get_status()` 返回
     `all_steps`（已完成 + `running` + `pending`）与 `current_step_name`/`current_step_label`（中文名）；
     `results` 语义不变（仍只含已落结果步骤），兼容 IDH/flow/导出。
   - `test_manager.py`：`get_test()` 透传 `all_steps`/`current_step_label`；`_on_step_start` 带
     `step_label` 并写 `progress.current_step`，WebSocket `step_update` 增补 label。
   - `schemas.py`：`TestInfo` 新增 `all_steps`、`current_step_label`。
2. **上传测试文件没有进展**：`config_service.py` 的 `upload_test_files` 增加结构化进度
   （prepare 5% → pack 25% → transfer 30%（第 n/3 次）→ extract 55% → verify 70% → done/error），
   同时写 syslog，详情页「当前步骤」显示阶段+百分比。
3. **工单任务详情看不到测试项进展/日志**（`IdhWorkOrderView`）：新增「进行中任务进展」区块，
   按产测码匹配产测循环/接口循环任务，2s 轮询当前步骤、测试项列表（进行中/等待可见）、
   上传进度、实时日志（`/tests/{id}/logs?after_seq=` 增量，测试结束后自动停止）。
4. **接口循环详情**（`InterfaceTestView`）：case 列表改用 `all_steps`，增结果列/耗时列，
   内嵌实时日志（增量+去重）；测试被清理时回退 `/results/{id}`。
5. **产测循环任务详情**（`ProductionTestView`）：用例表用 `all_steps`（进行中/等待高亮）、
   本工位 TFTP 升级进展行、接口测试实时日志。
6. **SM13 合并入口**：`Sm13TestView` 取消「生产流程/接口测试」两个 tab，统一为「SM13 接口测试」
   （产测循环：TFTP 刷机 → OEM → 接口测试 → 回填，多工位 TFTP 进展分别显示）；
   `/interface-test` 在 SM13 下重定向到 `/production`，新增 `/interface-manual`（不刷机的手动接口测试，
   页面按钮新开标签）。导航改名「SM13 接口测试」。
7. **产测流程进度**（`flow_manager.py`）：`progress` 带 `all_steps` 与中文当前步骤；
   只有落结果的用例才写 flow 日志，避免进行中项被提前记录后漏掉最终结果。
8. **接口循环当前步骤**（`interface_loop.py`）：`current_step` 改为「中文名（n/总数）」。

验证：`pytest backend/tests` **518 passed / 1 skipped**；前端 `vite build` 通过；
SE9 自检（in-process）：`all_steps = chip_type_check:pass / upload_test_files:running / emmc_check:pending`，
`current_step_label=上传测试文件`，结束后全部 pass。

包 `/tmp/pt_2220.tar.gz` md5 `d37537e3100e7a7575d0ad2bf502da80`（VERSION + 6 个后端文件 + frontend/dist）；后续补充 `backend/main.py 8a5f8729`（index 禁缓存）与 Qt 二进制 `a0b60f84`；
备份 `backups/pre-2.2.20-20261226-164*.tar.gz`；staging 解包 8 个非静态资源条目与 49 个 dist assets 一致。
部署时窗口 `active=[]`、`leases=[]`；接口循环 `123a4a7276ed` 仍为 paused（未受影响）。

包含的既有候选：`test_manager 181608ac`（`_starting` 并发 start 守卫 + `_clear_interface_flag` 3 次重试）、
`test_executor 06f44066`（skip notes 与 `/results` 一致）。两者此前已在候选清单，本次随 2.2.20 一并发布。

## 2026-12-26 16:58 2.2.20 补充：Qt 控制台也合并 + index.html 禁缓存

- 用户反馈「SE9 上 SM13 界面仍是生产流程/接口测试分开」：
  - **Qt 控制台**此前只合并了 Web（`Sm13TestView.vue`），Qt 的 `production_page.cpp` 仍是两个 tab。
    已改为单页 **「SM13 接口测试」**：产测循环（TFTP 刷机→OEM→接口测试→回填，含多工位 TFTP 进展）
    为主视图；页头新增「手动接口测试」按钮，弹出 `InterfacePage`（不刷机复测）。
    `/interface-test` 带 `tab=interface` 的旧路由改为直接打开该弹窗。
  - 重新交叉编译 aarch64：`qt_console/dist/product-test-console` md5 `a0b60f84`
    （构建机 docker `--platform linux/arm64`，Ubuntu 22.04 + qtbase5）；已部署到
    `/data/product_test/qt_console/build/product-test-console`，旧包备份
    `product-test-console.bak-20261226-*`，`product-test-console` active（1920x1080 正常）。
  - **Web 缓存**：`index.html` 改为 `Cache-Control: no-store, must-revalidate`（`backend/main.py`，
    已上机 md5 `8a5f8729`），避免升级后浏览器仍用旧 bundle 看起来「没合并」。现场如仍见旧界面，
    强刷一次（Ctrl+Shift+R）即可。

## 2026-12-26 17:20 2.2.20 二次补正：手动接口测试改为同页折叠（不再弹窗/跳转）

- 用户反馈：Qt 的「手动接口测试」是弹窗且打不开/退不出——要求**不弹窗、生产与接口测试真正同页**。
- Qt（`production_page.cpp`）：改为同一页上下两块——上方产测循环（TFTP 刷机 + OEM + 接口测试 + 回填），
  下方可折叠「手动接口测试（不刷机）」区块（`QScrollArea` 内嵌 `InterfacePage`，页头按钮「展开/收起手动接口测试」）。
  重新交叉编译：`qt_console/dist/product-test-console` md5 `ff984295`，已停止 console → 覆盖 → 启动（避开 Text file busy），
  旧包 `product-test-console.bak-20261226-*`；启动日志 `panel 1920x1080` 正常。
- Web（`Sm13TestView.vue`）：同样把 `InterfaceTestView` 折叠进同一页（首次展开才挂载），按钮「展开/收起手动接口测试（不刷机）」；
  `frontend/dist/index.html` md5 `022cac1d`。
- **并发改动冲突提醒**：16:5x 另一会话把 SM13 导航改成 `/interface-test`（接口循环）为主、`/production` 标为「高级」，
  会再次形成两个入口。按用户要求（一个页面）已改回：SM13 导航 → `/production`（合并页），
  `/interface-test` 在 SM13 下重定向 `/production`；`/interface-manual` 保留给外部链接直达手动页。
  如 PM 需要保留「接口循环为默认」的口径，请明确说明，我再调整（两者会影响导航与默认落点，不能同时成立）。

### 2026-12-26 17:1x 事故与修复：ATFT 置位字节序写错导致 SE13 卡在 U-Boot

- 我手工用 `printf ATFT | dd ...` 置位 ATFT，写成了 `41 54 46 54`（ASCII "ATFT"）；U-Boot magic 是 u32 `0x41544654`，小端要求字节 `54 46 54 41`（"TFTA"）。结果 U-Boot 判定"无标记"→ 进入自动 TFTP 流程 → 当时平台 TFTP 未运行且 `oem_192_168_1_9.bin` 不存在 → fail-closed 停在 `=>`，SE13 再次离线。
- 修复：`oem_clear.py autotftp --set` 改为写 `TFTA`（md5 `7105f68d`，已同步 SE9）；`--clear` 不受影响；`--show` 一直按 `54465441` 判断正确。
- 恢复准备：SE9 已起独立 TFTP（root=`data/Firmware/SE13`），已放 `oem_192_168_1_9.bin`=SE13 供应 bin（SN `HQDZTM0BFABBG0018`、MAC `e0:a5:09:03:12:13`、DEVICE_SN `HQDZTE0BFABBF0000`、DTS `cv84x6_se13v1_32G`，md5 `76ca10c3`），固件文件可读。
- 恢复方式：① 断电重启 SE13（会走自动 TFTP 全量刷机后启动）；② 串口在 `=>` 执行 `setenv bootcmd 'cvi_update || load mmc 0:1 ${scriptaddr} boot.scr.emmc && source ${scriptaddr} || run ramboot'; saveenv; reset`（不刷机）。
- 号池：已把 FLOWVAL1/BG0018 占位为 `burned`（task_id=se13-identity），避免 SM13 领到同一 SN。

## 2026-12-26 17:24 2.2.21 上机（SM13 单入口 = 接口循环，Qt/Web 同页合并，不依赖串口）

用户 17:05/17:1x 明确：**SE9 不接 SOC 串口**，SM13 主入口必须是接口循环（产测码）。

- **Web**
  - `/interface-test`（SM13）不再重定向到产测循环，直接就是接口循环页；导航「SM13 接口测试」指向 `/interface-test`。
  - `/production`（产测循环，需 SOC 串口）保留为高级入口，不进 SM13 导航。
  - 循环任务表「当前步骤」中文化（`starting/claiming_sn/writing_oem/checking_device/waiting_ssh/oem_fetch/oem_fetched/device_ready/waiting_flash/...`），`waiting_flash` 显示「请重启板子开始刷机（U-Boot 自动 TFTP）」。
  - 接口循环卡片新增「TFTP 升级进展（按工位）」：`files_done/files_total`、MB、MiB/s，随循环任务 3s 刷新（`/production/tftp/status` 的 `stations`）。
- **Qt**（`main_window.cpp` / `nav_menu.cpp` / `interface_page.cpp` / `production_page.cpp`）
  - SM13 默认与主入口 = **InterfacePage（接口循环）**；`Route::Production` 仅非 SM13 可见（高级），不再默认打开。
  - 循环任务「当前步骤」中文化，`waiting_flash` 显示「等待重启刷机（请重启板子）」。
  - 循环任务刷新时拉 `/production/tftp/status`，在提示栏显示各工位刷机进度与「等待重启刷机：请重启板子开始刷机」。
  - 产测循环页改为同页合并（无 tab）：主视图 + 页头「展开/收起手动接口测试」，手动接口测试为同页折叠区（不再弹窗、可随时收起）。
- **版本**：`VERSION` = **2.2.21**，后端与 console 均已重启；`health = 2.2.21`、`active=[]`、`leases=[]`；SE9 无 `/dev/ttyUSB*`（与「不接串口」一致）。
- 包 `/tmp/pt_2221.tar.gz` md5 `0409943b2ad408d09f6cac2f9b6f0caa`；备份 `backups/pre-2.2.21-20261226-172410.tar.gz`、`qt_console/build/product-test-console.bak-20261226-1724*`。
- 前端 `frontend/dist/index.html` md5 `7feafb0e286b3b1d199bf5885e123c86`；Qt 二进制 md5 `40397c4438c98953b8d08a3458bb8aea`。

## 2026-12-26 17:31 2.2.22 hotfix（方案 A：Web SM13 主入口 = /interface-test）

PM 17:34 复核发现 2.2.21 的 dist 仍含 `SM13 → /production` 重定向（另一会话并发改回）；按方案 A 修复：

- `frontend/src/router/index.ts`：`/interface-test` **删除** `beforeEnter`（SM13 不再跳 `/production`）；`/production` 保留、`meta.title` 改「生产测试」（产测循环=高级入口）。
- `frontend/src/components/NavMenu.vue`：SM13 导航「SM13 接口测试」→ `/interface-test`；删掉切 SM13 时跳 `/production` 的逻辑。
- 未动 `/interface/loop/*`、`clear_autotftp_marker`、`station_loop`/`flow_manager` 语义（方案 A 明确不碰）。
- Qt 未改：2.2.21 二进制里 SM13 默认页已是 InterfacePage（接口循环），`Route::Production` 仅非 SM13 可见。

验证：新 bundle `index-nBWcucRH.js` 中 `/interface-test` 无 beforeEnter，`grep -c '"SM13"?"/production"'` = **0**；`index.html` md5 `9cb226863d61d6e2e4f2235ae1e9c280`；`health=2.2.22`、两个服务 active、`active=[]`、`leases=[]`；`Cache-Control: no-store` 生效。
包 `/tmp/pt_2222.tar.gz` md5 `9495ab6de3eea508ff89020510bc9419`；备份 `backups/pre-2.2.22-20261226-173127.tar.gz`。

**Web 源以工作区为准，SE9 只有 `frontend/dist`**（SE9 上的 `frontend/src` 是 12-23/12-24 旧快照，不能据此重建）。

## 2026-12-26 17:41 2.2.23：产测循环补清 ATFT + waiting_flash（不动 interface_loop）

PM 17:37 裁定「做，不隐藏 /production」：产测循环在 auto_tftp 下也要像接口循环一样每轮清 ATFT。

- `backend/services/production/flow_manager.py`
  - auto_tftp 分支：`_uboot()` 新增 `waiting_flash` 步骤，先 `_clear_autotftp_marker(flow)`（SSH 调
    `oem_service.clear_autotftp_marker`），结果写 `flow["atft_clear"]`，detail 提示「请重启板子开始刷机」；
    SSH 不可达只记 warning，不判失败。
  - 串口分支：进入 TFTP 序列前 `drv.send("cvi_auto_tftp_mark clear")` 并校验回显，结果同样写 `atft_clear`。
- `backend/services/production/station_loop.py`
  - 新增 `_clear_atft_for_flash(ip)`（失败只记 warning），`station_tasks` 新增 `atft_clear` 列（JSON）。
  - prepare 完成后（auto 模式）→ `current_step=waiting_flash` +「OEM 已就绪，请重启板子开始刷机（等待 300s）」；
    监控循环里在无 TFTP 传输、无 test_id 时保持 `waiting_flash` 并显示剩余秒数，超过 `FLASH_WAIT_SECONDS=300`
    改为「等待重启刷机超时…仍在上电/启动」，不判失败。
- Web `ProductionTestView.vue`：`STAGE_LABEL.waiting_flash = 等待重启刷机（请重启板子）`。
- Qt `production_page.cpp`：`stepText("waiting_flash") = 等待重启刷机（请重启板子）`。
- **未改** `interface_loop.py` 与 `clear_autotftp_marker` 实现。

验证：`pytest backend/tests` **522 passed / 1 skipped**（新增 `test_station_autotftp_clear.py` 4 项）；
调用点 `grep -rn clear_autotftp_marker backend` = `oem_service:971(def)`、`station_loop:1052`、
`flow_manager:873/1152`、`interface_loop:1234`（从 1 处变 2 处入口）。
上机：`VERSION/health=2.2.23`、两个服务 active、`active=[]`、`leases=[]`；
`frontend/dist/index.html 160b8323`、`flow_manager 413d5391`、`station_loop abe9a860`、Qt `a7149d43`；
包 `/tmp/pt_2223.tar.gz` md5 `9815d5214463b60f5eefa4ed3e22b8ea`；备份 `backups/pre-2.2.23-20261226-174140.tar.gz`。
真机一轮（刷机→测试）待 PM/用户约窗口后再跑。

## 2026-12-27 待发版（今晚未部署）：SE13 接口循环烧 Device SN + identity 只回传 Device SN

PM 18:08 指派的两个 SE13 缺陷，代码已改完、全量测试通过，**今晚不部署**（按 PM「明天第一批一起上」）。

### 缺陷 1（P1）SE13 接口循环不烧 Device SN → 必然 oem_failed
- `backend/services/oem_service.py`：新增 `burn_device_sn(ip, device_sn, line="SE13", ...)`
  （md5 `ffb99af7`）。只写 DEVICE_SN（burn_oem.sh 的 `SN1`）+ 产品字段 + `INTERFACE_FLAG=0x00`，
  **不写 SN0/MAC0/MAC1**；板端已是同一 Device SN → `skipped=true`；不同且 `force=True` → 覆盖；
  失败/回读不一致返回 `burn_failed`/`verify_failed`；仅支持 SE13。
- `backend/services/interface_loop.py`（md5 `7e8e963f`）：`_run()` 在 `_write_oem_item()` 之后、
  `_check_device()` 之前，SE13 走 `_burn_device_sn_on_board(item)`；失败 →
  `_play_prompt(False, ...)` + claim `failed` + `status=stopped/current_step=oem_failed` + 释放 TFTP。
  不触发 TFTP/重启/刷机。
- Web `InterfaceTestView.loopStepText` / Qt `interface_page.loopStepText` 增加
  `burning_device_sn → 写入 Device SN`。

### 缺陷 2（P2）SE13 identity 带 sn 被 IDH 拒（SN 已存在）
- `backend/services/idh_service.py`（md5 `f2e4b210`）：新增 `_device_sn_only_order()`
  （SE13 产品型号 / `sn_required=false` / items 无独立 sn）与 `retry_blocked_identity()`；
  `upload_identity()` 对 Device-SN-only 工单**剥离 `sn`**（保留 mac0/mac1）。
- `backend/api/idh_api.py`（md5 `9723e9ec`）：新增 `POST /api/v1/idh/outbox/retry-identity`
  （`{device_sn?, test_code?}`）→ 把 blocked identity 行改回 pending 并 `flush_outbox(force=True)`。
- SM13 语义未动。

### 测试
`pytest backend/tests` = **531 passed / 1 skipped**；新增 `test_se13_loop_device_sn_burn.py`（9 项：
烧/跳过/回读不一致/非 SE13 拒绝、循环 helper 传参、异常、Device-SN-only 判定、payload 剥离 sn）。
`test_interface_loop.py::test_worker_pauses_when_station_unreachable` 增加 burn mock（该用例只测不可达暂停）。

### 未做
- 未打包、未部署、未改 VERSION（线上仍 2.2.23）。
- 真板一轮（SE13 自动烧领到的 device_sn → 测试 → identity 200/已成功）待明天发版后执行。

## 2026-12-26 19:29 现场处理：调机预览拉不到流（屏幕相机 IP 变更）

**现象**：调机预览无画面；用户给出现场相机 IP `192.168.150.9`。
**诊断（只读）**：
- `product-test-mediamtx` / `pt-preview-relay` / `pt-preview-supervisor` 三个服务均 **active**（不是关服务）。
- 相机 `.9` 可达：ping 0% 丢包、`554` OPEN；`ffprobe rtsp://192.168.150.9:554/stream1` → **h264 2560x1440** 正常。
- 原配置仍指向旧 IP `192.168.150.10`：`cfg/camera_config.json` 的 `screen.rtsp/snapshot`、`mediamtx.yml` 的
  `cam_screen_raw.source`；`ffprobe rtsp://192.168.150.10:554/stream1` → **Connection timed out**。
  因此 `cam_screen_raw` 拉不到源 → `cam_screen`（h264_bm 转码）无输出 → 调机预览无画面。
**处置**：`sed 192.168.150.10 → 192.168.150.9`（仅上述两个文件），备份
`cfg/camera_config.json.bak-20261226-1929*`、`mediamtx.yml.bak-20261226-192907`；重启 `product-test-mediamtx`。
**验证**：mediamtx `/v3/paths/list` → `cam_screen_raw ready=true [H264,G711]`、`cam_screen ready=true [H264]`；
`http://127.0.0.1:8889/cam_screen/` HTTP 200；三个服务 active。
**遗留（需现场确认）**：
- 后置相机 `192.168.150.8:554` **CLOSED/timed out**（`pt-preview-relay`/`supervisor` 配的是 `.8/stream2`），所以 back 预览仍无画面；
  需要用户确认后摄像头新 IP（或是否下线）。
- 前置 `.9/stream2` 可用（HEVC 640x480），但 `cam_front` RTMP 路径未 ready（ffmpeg 转 h264_bm 推流失败），
  MJPEG relay `/stream?cam=front` 实测 3s 收到 43KB（画面可用）；`/status` 的 front `age` 是空闲时的陈旧值。

## 2026-12-26 19:45 2.2.24 上机 + 2.2.24-hf1（retry-identity 查询修正）

**2.2.24（PM 19:35 指令，窗口 active=[]/leases=[]）**
- 内容：SE13 接口循环自动烧 DEVICE_SN（`oem_service ffb99af7`、`interface_loop 7e8e963f`）+ identity 剥离 sn/补传接口
  （`idh_service f2e4b210`、`idh_api 9723e9ec`）+ 前端 dist（含 `burning_device_sn → 写入 Device SN`）+ Qt 重建。
- 上机：`VERSION/health=2.2.24`；`product-test`/`product-test-console`/`product-test-mediamtx`/`pt-preview-relay`/
  `pt-preview-supervisor` 五个服务 active；四个后端文件 md5 与工作区一致；`frontend/dist/index.html 4c44e5d5`、
  Qt `71ca2a66`；包 `/tmp/pt_2224.tar.gz` md5 `885c9f9a4fd35383066bf0d858392b63`；
  备份 `backups/pre-2.2.24-20261226-1941*.tar.gz`。
- 未起任何 SE13/SM13 测试（按 PM 要求）。

**2.2.24-hf1**
- 现场自测发现 `POST /api/v1/idh/outbox/retry-identity` 报 `no such column: kind`：`idh_outbox` 没有 kind 列，
  identity 行的标识在 `test_id='identity:<code>:<device_sn>'`。已改查询条件（`idh_service e5a3f67d`），
  上机 `VERSION/health=2.2.24-hf1`，备份 `backups/pre-2.2.24-hf1-*`。
- 实测补传：`reset=7`（7 条 blocked identity 改回 pending 并强制 flush），结果 `sent=0 / failed=7`，
  失败原因已从「SN 已存在」变成 **「MAC 地址已存在: E0:A5:09:03:12:13（Device SN HQDZTM0BFABBG0018）」**
  —— SE13 板端 MAC 是借/继承的，与 IDH 里 SM13 设备重复。**需要 PM 裁决**：
  a) SE13 Device-SN-only 订单连 `mac0/mac1` 一起剥离；或 b) IDH 侧允许 SE13/SM13 跨线同 MAC。

## 2026-12-26 19:41 2.2.24-hf2：SE13 device-SN-only 工单只回传 device_sn（本地仍留档 MAC）

PM 19:44 裁决选 a：SE13 的 MAC 继承自 SM13，IDH「MAC 全局唯一」必然冲突，由平台按工单类型裁字段。

- `backend/services/idh_service.py`（**md5 `a3d1766f5077e59bd71f7e1bf831f344`**）：
  - `upload_identity()` 的 `sn_only` 分支现在同时剥离 `sn`/`mac0`/`mac1`，payload 只有 `device_sn`；
  - 另存 `local_items`（裁剪前板端实际值），`record_device_identity()` 仍写 sn/mac0/mac1（source=identity），
    保证「哪块 SE13 板对应哪个 MAC」平台本地可查；
  - SM13 工单路径不变（sn/mac 全带）。
- 单测：`test_se13_loop_device_sn_burn.py` 增至 11 项（SE13 payload 仅 device_sn；SM13 保留 sn/mac；
  本地留档仍含 mac）。`pytest backend/tests` = **533 passed / 1 skipped**。

部署：`VERSION/health = 2.2.24-hf2`（product-test 重启，console active）；包 `/tmp/pt_2224hf2.tar.gz` md5
`2e1740945f254728fec4d13e06b78b6d`；备份 `backups/pre-2.2.24-hf2-20261226-194134.tar.gz`；
窗口 `active=[]`、`leases=[]`。

补传验证：`POST /api/v1/idh/outbox/retry-identity {}` → `reset=9, sent=9, failed=0, deferred=0`；
outbox 现状 `pending=0/sent=17/dead=0/blocked=0/discarded=15`（原 7 条 blocked 全部成功）。

## 2026-12-26 19:4x 复核：2.2.24-hf2 已由 PM/另一会话上机（与我工作区完全一致）

- 现场 `VERSION/health = 2.2.24-hf2`；后端/console/mediamtx/relay/supervisor 五个服务 active。
- md5 与工作区一致：`oem_service ffb99af7`、`interface_loop 7e8e963f`、`idh_service a3d1766f`、
  `idh_api 9723e9ec`、`frontend/dist/index.html 4c44e5d5`、`qt_console/build/product-test-console 71ca2a66`。
- 即：SE13 循环自动烧 Device SN + identity 只回传 device_sn（sn/mac 本地留档）+ `retry-identity` 补传接口均已在线。
- 我未重复打包/部署（避免覆盖现场），也未起 SE13 测试（按 PM 要求由 PM 跑 AATEKHP8）。

## 2026-12-26 20:00 固件版本管理 M1 已上机（版本 2.2.25-m1.1，开关关闭）

按设计 v0.4 做 M1（后端骨架），**特性开关 `version_management.enabled=false`**，未改 SE13/SM13
测试语义、未动 station_loop/flow_manager 的 ATFT 逻辑。

**新增/改动**
- `backend/services/firmware_manager.py`（新，md5 `5fa39963`）：配置读写（`cfg/firmware_config.json`，
  `version_management.enabled` + `lines.{SE13,SM13}`）、池扫描（`data/firmware_pool/<line>/`，
  兼容扁平与「一级版本目录」两种布局）、`root_state()`（package/keep 文件计数）、`.applied_version` 读取、
  `firmware_apply_log` 建表/写入/查询；首次读取把默认值与 SM13 迁移结果落盘（幂等）。
- `backend/api/firmware_api.py`（新，md5 `4a50c1b1`）：`GET /api/v1/firmware/state|pool|pool/{line}/{version}|logs|feature`、
  `PUT /api/v1/firmware/config|feature`；版本名 `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`（拒绝 `..`/`.` 开头/超长），
  产品线 `[A-Za-z0-9_-]{1,16}`；开启烧录必须选池内已有版本；该 line 有 running/paused 任务时改配置 409。
- `backend/main.py`（md5 `6b1c43d3`）：注册 firmware router。
- `backend/tests/test_firmware_manager_m1.py`（新，md5 `f0de4aca`，15 项）：默认值/开关、配置读写、
  池扫描（扁平+目录）、非法版本/产品线、`.applied_version` 标记、root_state 计数、SM13 迁移（有包/无包）、
  审计日志、API 正常与路径穿越/404。

**测试**：`pytest backend/tests` = **548 passed / 1 skipped**。

**上机（SE9）**：`VERSION/health = 2.2.25-m1.1`；`product-test` active；包 `/tmp/pt_2225m11.tar.gz`
md5 `6603a9969692633360e0844c1c3471f7`。curl 自测（节选）：
- `GET /firmware/feature` → `{"enabled":false}`
- `GET /firmware/state?line=SE13` → cfg flash_enabled=false，root 98 文件/89 package，pool_count=1（`se13_20261221.tgz` 1354.7MB）
- `GET /firmware/state?line=SM13` → migration flash_enabled=true、version 空、migration_note「池内暂无 SM13 压缩包」
- `GET /firmware/pool?line=SE13` → 1 条，path 指向 `firmware_pool/SE13/se13_20261221/se13_20261221.tgz`
- `GET /firmware/logs` → `{"items":[]}`
- `PUT /firmware/config` SM13 关 → 200；SM13 开但无版本 → 400「开启烧录时必须选择固件版本」；
  SE13 → 409「有运行中任务：interface_loop:123a4a7276ed」（paused 任务，按 R3 拦截）
- 非法：`state?line=../SE13` → 400；`pool/SE13/.hidden.tgz` → 400

**待 PM 确认的偏差**
1. SM13 迁移：池内没有 SM13 压缩包，`version` 暂空（`migration_note` 提示导入后绑定）。要不要我先用
   `tar` 把现有 `Firmware/SM13/` 打成 `firmware_pool/SM13/sm13_20261221.tgz` 绑定（约 1.4G，/data 余 27G）？
2. 池布局保留「一级版本目录」（现场已有 `SE13/se13_20261221/se13_20261221.tgz`），同时支持扁平。
M1 已停手，等确认后再上 M2。

## 2026-12-26 20:3x 接口循环：计划轮次预算守卫（随 2.2.25，未单独部署）

现场：`fddf254d5dca` max_cycles=1，19:56 跑完 cycle1(0003, passed) 进入 stopped/done；
19:58:02 UI resume 后**又完整跑了 cycle2(0004, passed)**，跑完才判「达到计划轮次」。
即预算检查发生在跑完之后，而不是领号之前。

- `backend/services/interface_loop.py`（md5 `b98a2ca4`）
  - 新增 `_budget_done()` / `_budget_error()`；
  - `_run()`：**领号前**先判 `max_cycles>0 && current_cycle>=max_cycles` → 置 `stopped/current_step=done`
    并返回，不 claim、不 burn；`cycle` 用每轮实时读取的 `max_cycles/current_cycle`（resume 改预算后立即生效）。
  - `start()`：预算用完直接 `ValueError`（被 API 映射成 409）。
  - `resume(max_cycles=None)`：默认预算用完 → `ValueError`（**选 a：409 最干净**）；
    显式传 `max_cycles`（必须 > current_cycle）才放行，并写回任务配置（**b 作为可选逃生口**）。
- `backend/api/interface_loop_api.py`（md5 `f3cdcf69`）：`/start`、`/resume`、`/failure-action retry`
  的 `ValueError` 统一 409；`/resume` 与 `failure-action` 支持可选 `{max_cycles}`。
- `release-claim`：无需改（本身只在 stopped/paused 且线程退出时可用，不会启动任务/烧号）。
- 单测 `backend/tests/test_interface_loop_budget.py`（md5 `8e693241`，9 项）：完成态 resume 409、
  带更高 max_cycles 才放行、max_cycles ≤ cycle 拒绝、start 被拒、**预算耗尽 claim=0**、
  一轮后自动停止且只 claim 一次。
- 全量：`pytest backend/tests` = **557 passed / 1 skipped**。
- 未部署；随 2.2.25 与「后置相机离线提示 / 前置 HEVC 直通降级」一起发。
- 0004 不需要清理（有 cycle2 passed 记录，claim/identity 正常），按 PM 裁定保留。

## 2026-12-26 20:04 2.2.25 上机（接口循环预算守卫 + 摄像头离线/直通降级）

### A. 接口循环：计划轮次用完后再 resume 不得「领号→烧板→立即停」
- `backend/services/interface_loop.py`（md5 `b98a2ca4`）：
  - `_budget_done()`/`_budget_error()`；`start()` 预算用完直接 `ValueError`；
  - `resume(max_cycles=None)`：默认在 `current_cycle>=max_cycles` 时拒绝；显式 `max_cycles > current_cycle` 才放行并写回配置；
  - `_run()` 在**领号/写 OEM/烧号之前**判预算，`cycle>=max` 直接 `stopped/done` 返回。
- `backend/api/interface_loop_api.py`（md5 `f3cdcf69`）：`start`/`resume`/`failure-action retry` 的 `ValueError` → 409；
  `POST /resume`、`POST /failure-action` 支持可选 `max_cycles`。`release-claim` 原有「仅 stopped/paused + 线程已退出」守卫已能避免同类问题。
- 单测 `backend/tests/test_interface_loop_budget.py`（8 项）：完成态 resume 被拒、提高 max_cycles 后恢复、max_cycles 必须大于 cycle、
  start 被拒/有余量放行、`_run` 预算耗尽时 claim 次数=0、有余量时正常领号。
- **数据清理建议（不直接改库）**：0004 保持 `claim=burned`（板上有该号，释放会导致复用到第二块板）；
  identity 记录保留作为审计；若该板报废，用任务 `failure-action defective` 或 `release-claim` 走 API 留痕，禁止手工 UPDATE。

### B. 调机预览：后置离线提示 + 前置转码失败直通
- `sn_monitor/preview_relay.py`（md5 `ee7eadbe`）：`/status` 每路新增 `mode`（front: `transcode`/`passthrough`，back: `stream`/`offline`），
  读 `/data/product_test/log/preview_front_mode` 标记。
- `sn_monitor/deploy/preview_supervisor.sh`（md5 `9fe10e51`）：front 连续失败 ≥3 次写 `passthrough`，稳定 30s 写回 `transcode`。
- `mediamtx.yml`（现场 md5 `bc219418`）：新增 `cam_front_passthrough`（`rtsp://admin:123456@192.168.150.9:554/stream2`，tcp，按需）；
  同时修正工作区这份配置里的 `sophon-ffmpeg_2.2.0` → `sophon-ffmpeg-latest`（现场实际路径；否则 cam_screen 转码起不来）。
- Web `CameraPreviewView.vue`：后置 `source_ok=false` 显示「后置相机离线」（不再黑屏）；
  前置 `mode=passthrough` 时 WHEP 改用 `cam_front_passthrough` 并显示「前置转码失败，已切直通（HEVC）；部分客户端需专用播放器」。
- **Qt 相机页本轮未改**（板子 HDMI 页仍是原状态文案）：待下一小批补「后置相机离线」文案与直通提示，避免本轮动 Qt 引入新风险。

### 现场验证
`VERSION/health=2.2.25`；`product-test`/`mediamtx`/`pt-preview-relay`/`pt-preview-supervisor` 全 active；
paths `cam_front ready`、`cam_screen ready`、`cam_screen_raw ready`、`cam_back false`（相机离线）；
`/api/v1/camera/status` → front `mode=transcode`，back `mode=offline`；包 `/tmp/pt_2225.tar.gz` md5 `0259fbab`；
备份 `backups/pre-2.2.25-20261226-2003*.tar.gz`、`mediamtx.yml.bak-20261226-200340`。

## 2026-12-26 20:14 固件版本管理 M2 第一步（dry-run）上机：2.2.25-m2.1

- `backend/services/firmware_manager.py`（md5 `d79c13b8`）：新增 `dry_run_apply(line, version)`：
  `tar -tzf` 流式统计条目/字节 → 磁盘余量（解压预估×1.2）→ 解压到 `/tmp/fw-dryrun-<uuid>/` →
  顶层单目录自动 strip → 按包内 `md5.txt` 全量校验 → 删临时目录；**完全不碰 `Firmware/<line>/`**。
  `state()` 新增 `warning`：`flash_enabled=false` 但 `root.package_files>0` 时返回告警并打 `[ALERT]`（5 分钟节流）。
- `backend/api/firmware_api.py`（md5 `effd3c95`）：`POST /api/v1/firmware/apply {line,version,dry_run}`；
  `feature.enabled=false` → 409；`dry_run=false` → 400「真实 apply 尚未开放」；line 有运行中任务 → 409。
- 单测 `test_firmware_dryrun_m2.py`（8 项）：正常校验/staging 删除/根目录不变、无 md5.txt、md5 不符、
  扁平包不 strip、未知与非法版本、磁盘不足、state 告警、API 开关与 dry_run 门禁。
- 全量 `pytest backend/tests` = **565 passed / 1 skipped**（`test_claim_first_pair_concurrent_threads_unique` 偶发一次，单跑通过）。

**真实 dry-run（SE9，`se13_20261221.tgz`）**：http 200，`entries=89`（1 个顶层目录 `tftp/` + 88 个普通文件）、
`files=88`、`bytes=1430711443`、`top_dir=tftp`、`stripped=true`、`has_md5_txt=true`、`md5_checked=87`（md5.txt 自身不计）、
`md5_ok=true`、`md5_failed=[]`、`duration_s=57.3`、staging 已删除；`Firmware/SE13` 前后均 **9 个文件**；
测完 `feature=false`，`state` 无 warning。

**关于 20:00 现场事件（Firmware/SE13 又出现 89 个 package 文件）**：我**没有解压过**该目录。
我在 SE9 上只做过：创建/解包 `/tmp/pt_*.tar.gz` 部署包、`tar -czf backups/...` 备份、修改 cfg/mediamtx/preview 脚本；
没有任何 `tar x… -C /data/product_test/data/Firmware/...`。19:55 我第一次调 `state` 时已是 98 文件（89 package），
说明在我 M1 首次读取之前就已存在，建议查 18:12 之后的其它会话/进程。

## 2026-12-26 20:30 2.2.25-hf1（P1）：接口循环 TFTP 只同步本 line 已 apply 的固件

**根因（VO_product2 定位 + 我复核）**：`interface_loop._ensure_tftp_locked()` 无条件把全局
`firmware_service.package_dir(cfg)`（cv84x6/SM13 包）硬链接进 `Firmware/<line>/`。SE13 任务
（创建时 `pregenerate_oem`、恢复、开测）每次启动都会把 SM13 固件同步进 SE13 TFTP 根；
19:59/20:15 看到的 89 个 package 文件即由此产生（同 inode 硬链接，mtime 保持 12-21）。

**改动**
- `backend/services/firmware_manager.py`（hf1 md5 `f5417af7`；身份闸门后 md5 `dc3ed01d`）：
  - 新增 `tftp_sync_source(line)`：只返回本 line 的 `.applied_version` / `.staging-*` 目录；
    `flash_enabled=false` → `(None,"disabled")`；无已 apply 版本 → `(None,"no_applied")`；
    版本不一致 / md5 失败也拒绝。**绝不返回全局包目录**。
  - `line_config(line, persist=False)`：只读路径不落盘（测试/接口循环不产生配置文件副作用）。
  - `alert_if_package_but_disabled(line, throttle=False)`：同步后自检立即 `[ALERT]`。
- `backend/services/interface_loop.py`（新 md5 `0effafe1`）：
  - `flash_enabled=false` → 完全跳过 `sync_tftp_root` + 日志「line=SE13 未开启烧录，跳过固件同步」；
  - `flash_enabled=true` → 只用本 line 已 apply 包（staging 时同步，已 apply 时根目录自包含）；
    无包 → 跳过 + 日志，**不回退全局包**；
  - `extra_root` 只挂本 line 包目录（root 自身不挂）；同步后自检 `[ALERT]`。
- `backend/services/production/tftp_server.py`（新 md5 `b2d385ce`）：`sync_tftp_root(..., use_link=True)`
  新增参数；接口循环按 line 同步时传 `use_link=False` **强制真实拷贝**，避免两条产品线共享同一 inode。
- 单测 `backend/tests/test_interface_loop_fw_sync.py`（8 项）：SE13 关烧录不调用 sync、根目录 0 package；
  SM13 开烧录用本线 staging（不含全局包）；无 applied 跳过；已 applied 无需同步；版本不一致跳过；
  关烧录但根目录有包 → 立即 `[ALERT]` + `state.warning`。

**M2 dry-run 口径调整**：SE13 池内实际是 SM13 固件（同 inode），dry-run 改对
`firmware_pool/SM13/sm13_20261221.tgz`（`line=SM13`）；SE13 等真实固件包到位后再补。

**验证**：全量 `pytest backend/tests` = **574 passed / 1 skipped**（新增 8 项）。
现场（SE9，2.2.25-hf1）：SE13 `flash_enabled=false` → 不调用 sync、根目录 9/0/False 不变、日志「未开启烧录，跳过固件同步」；
SM13 `flash_enabled=true` 但无 `.applied_version` → 不调用 sync、不挂 extra_root、根目录 99/89/True 不变、日志「无已 apply 版本包」。
SM13 dry-run：89 entries / 88 files / 1430711443 bytes / md5_ok=true / 53.9s / /tmp 清零 / 根目录前后不变。
**注：`sm13_20261221.tgz` 为 SM13 固件（与 `Firmware/SM13/tftp.tgz`、`Firmware/cv84x6/tftp/tftp.tgz` 同 inode 1573438）；SE13 无真实固件包，等用户提供后再补 SE13 dry-run。**

## 2026-12-26 20:45 固件产物身份闸门（M2 补丁，随 2.2.25-hf1）

- `firmware_manager.py`（md5 `dc3ed01d`）新增：
  - `read_package_identity(archive)`：流式读包内 `fw_version.json` 的 `line` → `chip.txt`/`product` 文本中的 SE13/SM13 → 顶层目录名；`chip.txt=cv84x6` 或 `tftp/` 不算身份（返回 unknown）。
  - `identity_gate(line, version, dry_run)`：包内 line 与目标不一致 → 400（dry-run 也拒）；未知 → dry-run 放行并标 `identity=unknown`，真实 apply 拒绝；`st_nlink>1` 或与其它池/`Firmware/*/tftp.tgz`（含 `cv84x6/tftp/tftp.tgz`）同 inode → 标 `identity=suspect`，真实 apply 拒绝。
  - `pool_items` 新增 `identity`（ok/suspect/mismatch/unknown）、`identity_line`、`nlink`、`shared_with`；`state` 直接带出。
  - `save_line_config` 开启烧录绑定时拒绝 suspect/mismatch（unknown 仍可先绑，真实 apply 再拒）。
  - `dry_run_apply` 返回新增 `identity`、`identity_source`、`identity_raw`、`pool_nlink`、`pool_shared`。
- 单测 `test_firmware_identity_gate.py`（10 项）：meta→ok、无 meta→unknown、包内 line 匹配/不匹配、unknown dry-run 放行/真实 apply 拒绝、`Firmware/SM13/tftp.tgz` 与 `Firmware/cv84x6/tftp/tftp.tgz` 同 inode→suspect+shared、dry-run 标 suspect、绑定拒绝、顶层目录回退。
- 全量 `pytest backend/tests` = **585 passed / 1 skipped**。

**SM13 dry-run（带身份闸门）**：`identity=unknown`（包内只有 `chip.txt=cv84x6`，无 `fw_version.json`）、`pool_nlink=3`、
`pool_shared=[Firmware/SM13/tftp.tgz, Firmware/cv84x6/tftp/tftp.tgz]`、md5_ok=true、89 entries/88 files、55.0s、/tmp 清零、SM13 根目录 99/89 不变。
`PUT /config` 绑定该包 → 400「身份不可确认（identity=suspect）…请导入独立副本并写 meta」；真实 apply 仍关闭。

## 2026-12-26 21:00 2.2.26-hf1：四态身份闸门补「导入背书 + meta 事实」

**基线**：在线 2.2.26（`firmware_manager.py c876814d`，四态 ok/attested/suspect/unknown + apply/clean + 四个强制点）
已由并行会话于 20:55 上机；本版在其上补 PM 20:55 的「官方包无 manifest」口径。
备份：`backups/pre-2.2.26-20261226-205542/`（dc3ed01d 基线）、`backups/pre-2.2.26-hf1-*`。

- `firmware_manager.py`（新 md5 `4609ba8c`）：
  - `dry_run_apply(line, version, allow_unverified, reason, operator)`：无 manifest 的官方/历史包，
    `allow_unverified=true + reason` 视为导入背书 → identity 记 `attested`，写审计 `attest_override(source=dry_run)`；
  - `<pkg>.meta.json` 的 `identity` 增加 `declared_line / chip_txt / imported_at / tarball_sha256 /
    dry_run{md5_ok,md5_checked}`，并平铺到 meta 顶层（`declared_line/reason/operator/imported_at/
    entries/files/bytes/tarball_sha256/chip_txt/dry_run`）；
  - `_scan_tar` 同时读取 `chip.txt`（官方包只有 `cv84x6`，不能当 line，仅作背书事实）。
- `firmware_api.py`（新 md5 `c8cf6594`）：dry-run 透传 `allow_unverified/reason/operator`。
- `VERSION` = `2.2.26-hf1`。
- 单测：四态判定、manifest 不匹配、缺 md5.txt/缺 boot、跨线 inode、官方无 manifest → dry-run 背书
  attested + meta 字段、绑定需 allow_unverified + 审计、apply/clean、state warning；全量 **601 passed / 1 skipped**。

## 2026-12-26 21:00 2.2.26-hf1：固件身份四态闸门 + 真实 apply/clean + eth1ip 平台配置

### A. 固件产物身份闸门（四态）
- 定义落地：`backend/services/firmware_manager.py`（md5 `4609ba8c`）`evaluate_identity()`：
  - `ok`：`fw_version.json` 的 line 匹配 + md5.txt 全量通过 + 含 `boot_fip.scr`/`boot_emmc.scr` + 未跨线共享 inode；
  - `attested`：无 manifest，但管理员显式 attest（reason+operator）且已有实测 entries/files/bytes/md5_ok；
  - `suspect`：manifest line 不匹配 / 跨线共享 inode / md5 失败 / 缺 boot 脚本 / 缺 md5.txt；
  - `unknown`：读不出/解压失败/无实测。
- 跨线 inode 检测：`_shared_file_paths()` 扫 `firmware_pool/*` 与 `Firmware/{SE13,SM13}/tftp[.tgz]`；本线根目录副本与 cv84x6 全局模板不算跨线（保证 SM13 授权 attested 可跑）。
- meta 样例（`<pkg>.meta.json`）：`identity:{level,reasons,manifest,measured{entries,files,bytes,md5_ok},attested_by,attested_at,reason}`；`GET /firmware/pool` 与 `state` 均返回（`identity` 为 level 字符串，`identity_detail` 为完整对象）。
- 四个强制点：
  1. `PUT /firmware/config`（flash_enabled=true）：ok 直接允许；attested 需 `allow_unverified=true`+reason 并写 `attest_override`；suspect/unknown 400；
  2. `POST /firmware/apply`：同上；`dry_run=true` 不受限；
  3. 接口循环 `tftp_sync_source`：只接受 ok；attested 需任务级 `fw_allow_unverified`；suspect 拒绝并 `[ALERT]`；
  4. `state`：绑定版本 identity != ok 或已 apply 包 suspect → `warning`。
- UI：配置管理页已加「以太网回环 eth1 IP」；固件池徽标/禁选未做（PM 说页面落地时接）。

### B. 真实 apply / clean
- `apply_version()`：身份闸门 → 解压 `Firmware/<line>/.staging-*` → md5 → 保留根目录压缩包与 `oem_*` → 旧解压文件进 `.trash-*` → 新文件 `os.replace` → 写 `.applied_version`（含 identity）→ 审计 `apply`；失败回滚。
- `clean_version()`：清 `.staging-*`/`.trash-*` 与 `.applied_version`；关烧录线删 package（回 keep-list，永不删 `oem_*`），开烧录线保留包。
- **SM13 实测闭环**：
  - dry-run：`identity=unknown`（no_fw_version_json/no_manifest）、md5_ok=true、53s；
  - apply（`allow_unverified=true`，reason「SM13 现网包由现场人工确认，无 manifest」，operator `VO_product2`）：identity=`attested`，**before 99/89/10 → after 99/89/10**，`.applied_version` 写入，审计 `attest_override` + `apply`；
  - clean：**99/89/10**，`.applied_version` 与 `.trash-*` 清除；
  - 测后 `feature=false`。

### C. eth1ip 从 SD config.txt 挪到平台配置
- `production_config.json` 新增 `eth:{eth1_ip:192.168.1.15, lines:{SE13,SM13}}`（DEFAULT_CONFIG 提供默认值，空值才回退读 SD）。
- `flow_manager.eth1_ip_for_test_type()`：按 test_type 取 line → line 覆盖 → 默认；非法 IPv4 抛明确错误。
- `ScriptRunner._augment_cmd()`：仅 ETH 追加 `--eth1-ip <ip>`；配置非法时该项直接 fail，不执行脚本。
- `data/{SE13,SM13}_test_files/test_network.sh`（md5 `ffe77d34`）：新增 `--eth1-ip`，优先于 SD `config.txt`；两处都为空才报错。
- 配置管理页新增「以太网回环 eth1 IP」卡片（默认 + SE13/SM13 覆盖，说明与 SD 卡无关）；frontend dist 已构建上机。
- 单测 `test_eth1_ip_config.py` 8 项：默认/覆盖/缺失回退/非法报错/只给 ETH 加参/不执行脚本/脚本参数与语法。

### 部署与验证
`VERSION/health=2.2.26-hf1`；`firmware_manager 4609ba8c`、`firmware_api c8cf6594`、`interface_loop b8c5da05`、
`flow_manager 9c72d547`、`script_runner bf9dc708`、`test_network.sh ffe77d34`；五服务 active；
`/production/config.eth` 返回 `192.168.1.15`；`ScriptRunner("se13_interface_test")._augment_cmd("ETH")` 实测追加参数。
全量 `pytest backend/tests` = **601 passed / 1 skipped**（身份 18 项 + eth 8 项）。

### 2026-12-26 21:10 补充：attested 背书后 apply 放行 + 固件管理页面
- `firmware_manager.py`（md5 `88e269f8`）：`evaluate_identity` 的 attested 结果新增对象
  `attested:{line,by,at,reason}` 并写入 `<pkg>.meta.json`；已背书（meta 中 attested+by）的包
  `apply_version` **不再要求每次请求带 allow_unverified**，但仍写审计（`apply_attested`，带背书人/原因）。
  suspect 即使带 allow_unverified 也一律拒绝；manifest line 不符（mismatch→suspect）同样拒绝。
- 新增前端「固件版本」页面 `frontend/src/views/FirmwareManageView.vue`（路由 `/firmware`，导航「固件版本」）：
  - 池列表 identity 徽标（绿 ok / 黄 attested / 红 suspect / 灰 unknown）、原因展示、已 apply 标记；
  - unknown 显示「可背书」按钮（弹窗填原因+操作人，调用 dry-run+allow_unverified 写 meta/审计）；
  - 非 ok/attested 不可「应用」；suspect 只显示原因；
  - 烧录配置（开关/绑定版本/允许未验证/原因/操作人）、清理根目录、最近审计。
  frontend dist 已重建上机。
- 单测新增：attested meta → apply（不带 flag）通过且审计 `apply_attested`；suspect/mismatch 带 allow 仍拒。
  全量 `pytest backend/tests` = **604 passed / 1 skipped**。

## 2026-12-26 21:15 2.2.27：池扫描排除临时分片 + 同工位运行中任务创建 409

- `firmware_manager.py`（md5 `f926f714`）：`_iter_archives` 新增 `_is_temp_name`，
  排除 `.chunks`/`.parts`/`.incoming-*` 目录及 `*.part/*.tmp/*.partial/*.download`
  半包；池列表不再把上传中的分片算成可选版本。
- `interface_loop.py`（md5 `d3a1d595`）：`create()` 在替换前先查同工位
  `running/pausing/paused` 任务，命中直接 ValueError「工位已被任务 X 占用
  （status），请先停止或等待」，不再静默 stop 正在跑的测试。
- `interface_loop_api.py`（md5 `17aa949f`）：`POST /tasks/batch` 在建任务前检查
  同工位活动任务，命中返回 **409** + 任务 id/状态。
- 单测：池扫描排除 `.chunks/.parts/.incoming/*.part/*.tmp`；同工位占用 create 拒绝。
  全量 `pytest backend/tests` = **606 passed / 1 skipped**。
- 线上 `VERSION/health = 2.2.27`。

### 2026-12-26 21:20 补充：跨线 inode 两级处理 + 固件 UI 暂缓
- `firmware_manager.py`（md5 `0d7df252`）：`evaluate_identity` 新增 `warnings`；
  与 `Firmware/cv84x6/**` 全局模板共 inode → reasons 加 `shared_with_global_template=<path>`、
  `warnings` 返回，但**不阻断**（ok/attested 仍可用）；与另一产品线池/根目录共 inode 仍 `suspect` 阻断。
  `_identity_from_static`/`measure_identity` 缓存也会重新检查跨线，防止「先测 ok 后新增硬链接」漏判。
- `interface_loop.py`（md5 `b7eb9816`）：已 apply 包若带 `shared_with_global_template` 警告，sync 日志打 `[WARN]`。
- `state` warning 追加「已 apply 包与全局模板共用 inode」提示。
- 固件管理 UI：按 PM 顺序「SE13 闭环后再做」，已从导航/路由移除（组件文件保留，M5 再接），
  当前绑定/apply 只走 API。
- 单测：模板只 warn、跨线仍 suspect；sync 对模板共用打 `[WARN]`。全量 608 passed / 1 skipped。

## 2026-12-26 21:40 2.2.27：声明式共享固件（SE13/SM13 共用一份包）

- `firmware_manager.py`（md5 `b408113e`）：新增 `share_version(version, lines, reason, operator)`：
  - meta 写 `shared_lines/shared_reason/shared_by/shared_at`；目标线池目录建**硬链接**（不复制），已存在同 inode 幂等；
  - 同名不同 inode 拒绝覆盖；跨线共享且 meta 未声明目标线 → 仍 `suspect`；声明后 → `attested`，reasons `shared_firmware(declared)`；
  - 已有 identity 的包优先作为 meta 源（PM 手工先建空链接也能正确继承 measured）；审计 action=`share`（source 记录 lines、error 记录 reason）。
- `firmware_api.py`（md5 `6405a53f`）：`POST /api/v1/firmware/share {version,lines,reason,operator}`（幂等）。
- `GET /firmware/pool` 条目新增 `shared_lines/shared_reason/shared_by/shared_at`。
- 绑定：identity ∈ {ok, attested}；attested 仍需 `allow_unverified=true` + reason（共享场景可用 `shared_reason` 作建议值）。
- `apply_version`：共享声明的 attested **仍要求请求级 allow_unverified**（PM 21:41 口径），不因缓存背书放行。
- 单测：未声明跨线 suspect；声明后 attested + 可绑定；share 幂等（inode/nlink 不变）；shared_lines 回显；模板只 warn 不变。
  全量 `pytest backend/tests` = **611 passed / 1 skipped**。
- 现场自测：`POST /share {version:sm13_20261221.tgz, lines:[SM13]}` 两次，inode 1573438、nlink 3、shared_at 不变；`pool?line=SM13` 回显 `shared_lines=["SM13"]`（未写 SE13 池）。

## 2026-12-26 21:55 2.2.27：U 盘 / SD 固件导入（P1，只读挂载 + 拷贝入池）

- 新增 `backend/services/firmware_import.py`（md5 `88b7f016`）：
  - `list_devices()`：`lsblk -J` 枚举，只返回可移动设备/ SD（`rm=1` 或 `mmcblk*`），
    系统盘（含 `/`、`/boot`、`/data`、`ATHENA2_ROOT`、`DATA_DIR` 的分区）整盘排除；
  - `mount_device()`：`mount -o ro,nosuid,nodev,noexec <dev> /mnt/fw-import/<dev>`；
    不在设备列表里拒绝；重复挂载返回 already；
  - `list_files()`：只返回目录 + `.tgz/.tar.gz/.tar`，单文件 ≤8GB，realpath 必须落在挂载点内，
    符号链接不返回；
  - `import_files()`：后台 job，复制到 `pool/.incoming-<job>` → sha256 → rename 入池 →
    写 meta（sha256/bytes/source=usb:<dev>/reason/operator）；拒绝覆盖同名版本；
  - `umount_device()`；`job_progress()` 轮询。
- `firmware_api.py`（md5 `c9bbbe92`）新增：
  `GET /import/devices`、`POST /import/mount`、`GET /import/files?device=&path=`、
  `POST /import`、`GET /import/jobs/{id}`、`POST /import/umount`。
- 单测 `test_firmware_import.py` 7 项：系统盘排除、只读挂载参数、非可移动拒绝、
  路径逃逸、符号链接、后缀/大小过滤、拷贝 sha256+meta、拒绝覆盖。
  全量 `pytest backend/tests` = **618 passed / 1 skipped**。
- 现场：SE9 当前只挂载系统 `mmcblk0`（`/media/root-ro`、`/media/root-rw`），
  `GET /import/devices` 正确返回 `[]`；无 U 盘/SD 可做真机导入，待插入后验证。

### 2026-12-26 22:15 2.2.27：dfss 远程导入（P2）
- `firmware_import.py`（md5 `c44cee19`）：新增 `import_remote(line,url,reason,operator,force_server)` + API `POST /import/remote`。
  - 直接执行 dfss 自带二进制（`dfss-cpp-linux-arm64/amd64`，按 `platform.machine()` 选；可用 `PT_DFSS_BINARY` 覆盖），
    不再走 Python 壳；URL 必须 `open@sophgo.com:product-test/images/<LINE>/...`，禁止 `/open` 前缀、禁止跨线；
  - 工作目录 `pool/.incoming-<sha1(url)>`（同一 URL 复用，dfss 按 `.dfss.part/.dfss.meta` 断点续传）；
  - job 阶段 `probing/downloading/verifying/done`，返回 `bytes/total_bytes/speed_bps/progress`（total 从 `.dfss.meta.size` 解析）；
  - 完成后 sha256 → rename 入池 → meta（`declared_line/source=dfss/url/reason/operator/sha256/bytes`），**不自动 share/绑定**；
  - 超时 3h（慢链路 1.4G），失败保留 `.dfss.part` 供下次续传；拒绝覆盖同名池条目。
- 实测：probe 显示 server 4（106.38.208.114）可达 1.88MiB/s，0/1/3/5 均超时；用 `force_server=4` 从 790MB 断点续传
  （job `cb0c1df268bb`，57.1%，total 1354.7MB，下载中；完成后补最终 sha/meta）。
- 单测：URL 校验、fake dfss 成功（sha/meta）、失败 tail、`PT_DFSS_BINARY` 缺失；import 测试共 11 项。

### 2026-12-26 22:30 2.2.27 修复：导入根路径与已自动挂载设备
- `firmware_import.py`（md5 见下）：
  - `_safe_inside`：`""`/`.`/`./`/`/` 归一化为挂载根；绝对路径按相对挂载点处理（`/foo`→`<mount>/foo`），仍拒绝 `..` 与符号链接逃逸；
  - `mount_device`：若设备已被 OS 自动挂载（如 `/media/storage-hot-sda1`），先逐点 `umount`；busy 时退回 **remount ro** 复用挂载点（`already=true, reused=true, readonly=true`）；`_ACTIVE_MOUNTS` 记录当前挂载点供浏览/导入；
  - `umount_device`：复用挂载 busy 时返回 `warning` 并停止使用，不强杀。
- 现场实测（`/dev/sda1` KINGSTON 61.9G vfat，OS 自动挂 `/media/storage-hot-sda1`）：
  - `POST /import/mount` → `already=true, reused=true, readonly=true, options=ro,nosuid,nodev,noexec`；
  - `GET /import/files?device=/dev/sda1&path=/` → 列出 `se13_testpkg.tgz（selectable=true）`；
  - `POST /import/umount` → 因挂载点被占用返回 `warning`（不强制），remount ro 已生效。
- 单测新增：根路径四种写法、busy→remount ro、auto-umount 顺序；全量 **624 passed / 1 skipped**。

### 2026-12-26 22:30 P2 收口：远程导入可取消，半包不入池
- `firmware_import.py`（md5 `b0ed1a9e`）、`firmware_api.py`（md5 `d43d110e`）新增
  `POST /api/v1/firmware/import/jobs/{job_id}/cancel`：kill dfss 子进程，job 置 `cancelled`，
  **保留 `pool/.incoming-<sha1(url)>/*.dfss.part/.dfss.meta` 供续传**，不 rename 半包入池。
- 已停止 SM13 的 1.4G 远程任务（旧 job 随服务重启终止）：无 dfss 进程；
  `.incoming-2b971177c7d9/tftp.tgz.dfss.part = 857,580,000 B` + meta 保留；
  `pool?line=SM13` 仍只有 `sm13_20261221.tgz`，无 `tftp.tgz`。
- 远程导入强制 `line` 与 URL 路径一致（`/images/<LINE>/`），避免把 SE13 包导入 SM13。
- 单测新增 cancel（kill 后 cancelled、池无文件）；全量 **625 passed / 1 skipped**。

### 2026-12-26 22:35 ffmpeg 永久修复（调机预览屏幕窗口）
- `backend/services/hdmi_camera_service.py`（md5 `f68c911f`）：`_ffmpeg_bin()` 不再回退裸 `ffmpeg`；
  优先级 `PT_FFMPEG`/`HDMI_FFMPEG`（需可执行）→ `/opt/sophon/sophon-ffmpeg-latest/bin/ffmpeg`
  → 旧 `sophon-ffmpeg_2.2.0` → `/usr/local/bin/ffmpeg` → `/usr/bin/ffmpeg` → `shutil.which`；
  全部失败抛 `RuntimeError("找不到 ffmpeg，已搜索: ...")`，API 503 detail 直接可读。
- `install.sh`（md5 `ad1687c1`）：找到 Sophon ffmpeg 时补 `/usr/local/bin/ffmpeg`、`ffprobe` 软链；
  `deploy/systemd/product-test.service` 增加 `Environment=PATH=/opt/sophon/sophon-ffmpeg-latest/bin:...`。
- 新增 `cfg/camera_config.json.example`：`front=.9`、`screen=.10`、`back=.8`（下一批统一读配置用）。
- 单测 `test_ffmpeg_resolver.py` 6 项：env 优先、latest 候选、缺失列路径、snapshot 用绝对路径、
  503 detail、配置示例 IP。全量 **631 passed / 1 skipped**。
- 现场（SE9）：`GET /camera/screen/snapshot` → 200 JPEG 2560x1440（180,162B）；
  `POST /camera/screen/check` → pass=true、rtsp `192.168.150.10:554/stream1`、source=snapshot。

## 2026-12-26 23:00 固件前端页接回 + 相机地址统一读配置

### A. 固件前端页（`/firmware`）
- 导航/路由恢复；池列表 identity 徽标（ok/attested/suspect/unknown）、原因、shared_lines、已 apply；
  unknown 行「可背书」，非 ok/attested 不可「应用」，suspect 只读；
- 烧录配置（开关/绑定版本/allow_unverified/原因/操作人）、清理、审计；
- 新增「导入固件」：U 盘/SD（设备枚举 → 只读挂载 → 浏览 → 勾选导入 → 卸载）与远程 dfss
  （URL/force_server/进度/取消）两个 tab；frontend dist 已重建上机。

### B. 相机地址统一读 `cfg/camera_config.json`
- 新增 `sn_monitor/camera_config.py`（md5 `3b71553d`）：优先级 env（PREVIEW_RTSP_* / PT_CAMERA_*）
  → `cfg/camera_config.json` → 默认值；默认 front=.9/stream2、screen=.10/stream1、back=.8。
- `preview_relay.py`（md5 `de37af70`）：front/back URL 改读配置；
- `preview_supervisor.sh`（md5 `3d3b374c`）：`cfg_rtsp()` 读配置，env 仅作覆盖；
- 新增 `sn_monitor/deploy/apply_camera_config.py`（md5 `3f5e2ee9`）：把配置写入
  `mediamtx.yml`（cam_screen_raw=screen.rtsp、cam_front_passthrough=front.rtsp）与
  systemd drop-in（relay/supervisor 的 FRONT/BACK RTSP）；`install.sh` 已接入调用。
- 现场已执行：mediamtx.yml 备份 `backups/mediamtx.yml.bak-*`；应用后
  `cam_screen_raw = rtsp://192.168.150.10:554/stream1`、`cam_front_passthrough = .9/stream2`；
  relay/supervisor/mediamtx active；`screen/snapshot` 200。front `.9` 未上电仍断流（正常）。
- 单测 `test_camera_config_unify.py` 4 项；全量 **635 passed / 1 skipped**。

### C. Qt 屏幕窗口实时流
- `camera_page.cpp`：配置拉取完成/状态 API 恢复时，只要 live 未运行就补一次 `startScreenLive()`，
  不再只依赖「配置变化」触发；失败仍回退快照并 30s 重试。arm64 构建进行中，完成后上机验帧率。

### 2026-12-26 22:55 Qt 屏幕窗口：启动即实时 RTSP 硬解
- `qt_console/pages/camera_page.cpp`（md5 `7b8bc7e5`）：`fetchScreenConfig()` 不再只按「地址变化」启动；
  后端 `screen.rtsp` 拿到后只要 live 未运行就 `startScreenLive()`；`/camera/status` 恢复时也补一次启动。
  原有 30s `screenLiveRetry`、失败回退快照、live 成功 `screenSnapshotTimer->stop()` 保留。
- 重新交叉编译（docker ubuntu:22.04 arm64 + BMCV/DRM）：`product-test-console` md5 `d113cfc6`（2,560,224 B），
  已部署 `/data/product_test/qt_console/build/product-test-console` 并重启服务。
- 现场日志：`CameraPage: screen RTSP live started "rtsp://192.168.150.10:554/stream1" 824 x 464`，
  随后 `CameraPage: live fps 25 cpu 55`（右上角 fps 应显示 ~25）。
- 说明：ffmpeg 绝对路径修复在上一节 `hdmi_camera_service f68c911f`；本项只改 Qt 启动触发。

### 2026-12-26 23:05 Qt 屏幕窗口实时流上机
- `camera_page.cpp`：配置拉取完成/状态 API 恢复时，只要 live 未运行就补一次 `startScreenLive()`；
- arm64 构建 `product-test-console` md5 `d113cfc6` 已上机（备份 `backups/product-test-console.bak-*`）；
- 现场日志：`CameraPage: screen RTSP live started "rtsp://192.168.150.10:554/stream1" 824 x 464`，
  `CameraPage: live fps 25 cpu ~50`；无 `open RTSP failed` 后续；front `.9` 未上电仍断流（正常）。

### 2026-12-26 23:15 Qt 实时流验收证据（BMCV 构建确认）
- 线上控制台 `product-test-console = d113cfc6`（VERSION 2.2.27）：
  - `grep -ac bm_dev_request <bin>` = **2**；运行进程 `/proc/<pid>/maps | grep -c libbmcv` = **4**；
  - `ldd` → `libbmcv.so => /opt/sophon/libsophon-current/lib/libbmcv.so`；
  - `qt_console/run_console.sh` 增加 `LD_LIBRARY_PATH=$HERE/runtime-libs:...`，进程 environ 已生效；
    `runtime-libs/libbmcv.so -> /opt/sophon/libsophon-current/lib/libbmcv.so` 与 ldd 同版本。
- 页面激活时实测：`ss` 显示 `product-test-co` 到 `192.168.150.10:554` 长连接；
  日志 `CameraPage: screen RTSP live started ... 784 x 442`、`live fps 25`、`/camera/screen/check pass=true`。
- `camera_page.cpp` 保持「启动即尝试 live」逻辑（931 + 1651 行），未回退。

### 2026-12-26 23:35 Qt 控制台：删除 SE13 死入口「产测循环」+ 新增「固件升级」页
- `qt_console/ui/nav_menu.cpp`：删除非 SM13 追加 `Route::Production` 的导航块；
  `ProductionPage`/`Route::Production` 与 goTo/restoreSession 重定向均保留（SM13 工单任务仍可用）。
- 新增 `qt_console/pages/firmware_page.{h,cpp}` + `Route::Firmware` + CMake：
  池列表（identity 徽标/原因/shared_lines/已应用）、校验/背书/应用、烧录配置、清理。
- 导航：SE13 = 工单任务 / 老化测试 / 接口测试 / 测试结果 / OEM 数据 / 外观检测 / 调机预览 / 配置管理 / 固件升级；
  **无「产测循环」**。SM13 主入口仍为「SM13 接口测试」。
- BMCV 构建：`product-test-console = 6ad2cb93e6c35863c0fd3be8cfbe2783`（bm_dev_request×2），已上机；
  屏幕实时流 `live fps 24-26` 正常；备份 `backups/product-test-console.bak-*`。

### 2026-12-26 23:40 Qt 控制台新增「固件升级」页
- 新 `qt_console/pages/firmware_page.{h,cpp}`：池列表（identity 徽标/原因/shared_lines）、
  校验(dry-run)、背书(unknown)、应用(ok/attested)、烧录配置(开关/绑定版本/allow/reason/操作人)、清理；
- `Route::Firmware` + routeKey `firmware` + 左侧导航「固件升级」（配置管理下方）；
- arm64 BMCV 构建 `product-test-console = 6ad2cb93` 已上机（备份 bak-fw-*），服务 active。
- 说明：U 盘/SD 与 dfss 导入对话目前只在 Web/API；Qt 侧如需要下一步补。

### 2026-12-26 23:57 Qt 导航/配置页位置调整（按用户要求）
- 「固件升级」从左侧导航移到 **配置管理 → 标签行**：配置详情 / AI 配置 / 网络配置 / 存储配置 /
  工位/平台 / **固件升级**（内嵌 FirmwarePage，切到该 tab 时 activate 刷新）。
- 「软件升级」从配置标签行移除（tab 隐藏），移到**左下角导航「配置管理」下面**：
  `Route::Software` → 打开配置管理并选中隐藏的 OTA tab。
- arm64 BMCV 构建 `product-test-console = 78e9b814` 已上机（备份 bak-tabs2-*），服务 active。
