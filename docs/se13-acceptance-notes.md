# SE13 产测验收说明（接口/老化）

> 更新：2026-12-26。记录已接受的覆盖缺口和验收时需要人工确认的点。

## 1. RS485 覆盖缺口（已接受）

当前 SE13 工装只有单板：

- `test_phoenix.sh`：RS232（ttyS4 TX/RX 短接）+ CAN0 经 CAN/RS485 转换器、
  RS485 A/B 回环；**板端 ttyS2 RS485 自回环默认 SKIP**。
- 因此平台常规接口测试只覆盖到 CAN/RS485 转换器侧，**板端 ttyS2 RS485 未被验证**。
  该缺口已由 PM 接受并记录。
- SKIP 原因会以 `[SKIP]` 行进入 phoenix 步骤消息（通过也会显示备注），
  结果页/AI 汇总可见，不会静默 PASS。

有双板工装时：

- 配置管理打开 `rs485_dual_board_check`（默认关闭），或在 profile/test_options
  设置 `rs485_dual_board_check: true`；
- DUT 作 tester：`./test_rs485.sh --mode tester --batch`；
- 对端板作 server：`bash test_rs485.sh --mode server --baudrate 115200`；
- 接线 A↔A、B↔B、GND↔GND（半双工，平行不交叉）。

## 2. HDMI 相机检查

- 无人值守 `interface_loop`：直接 SKIP，不 ping/不抓帧/不弹窗。
- 手动工位：自动识别失败转人工确认，等待时间 `min(900, step.timeout)`；
  `hdmi_camera_check` 的 step timeout 已显式设为 900s，保证人工有足够时间。
- `skip`/取消/超时语义见下。

## 3. SKIP 语义（PM 定稿）

- `skip` 不是失败：不计 passed、不置 `_has_failure`，整机仍为 completed；
- 必须可见：整机标签显示 `PASS（含跳过 N 项）`，结果详情列出跳过项；
- IDH 回填带 `skipped` 数量和 `skipped_items` 列表；
- AI 分析 prompt 增加「跳过项（未验证）」并要求报告点名；
- 例外：manual confirm 的 `cancel`/空/未知 action/超时 = FAIL；
- 配置项 `cfg/test_case_config.ini [Global] skip_blocks_flag`（默认 0）：
  置 1 时「有跳过项不设置接口标志」。

## 4. 验收命令

```bash
cd backend
python3 -m pytest tests/test_se13_manual_skip.py tests/test_skip_visibility.py \
  tests/test_rs485_dual_case.py tests/test_skip_flag_and_notes.py \
  tests/test_flow_idh_stopped.py tests/test_idh_terminal_fill.py \
  tests/test_result_export.py tests/test_step_label.py -q
```

设备恢复后需真机复验：HDMI 人工兜底、停止/超时回填、phoenix SKIP 备注、
`rs485_dual_board_check`（如有双板）。

## 5. phoenix 真机复验待工装（2026-12-26）

在 SE13 DUT（192.168.1.9）实跑 `phoenix_check`：结果 `QA_FAIL_PHOENIX`
（PASS 0 / FAIL 2 / SKIP 1），原因为 DUT 侧 RS232 TX/RX 短接与 CAN/RS485
转换器工装未接/未通，非代码问题。平台“PASS 时抓取 `[SKIP]` 写入步骤详情、
500 字截断”已用受控 dry-run 验证通过（detail 为
`[SKIP] RS485: 板端 ttyS2 未覆盖（单板无 local echo，仅测到 CAN/RS485 转换器侧）`）。
待工装接好后真机复验“PASS + RS485 SKIP 备注”。

## 6. stop 语义补充（2026-12-26）

- 整机 stop 时，正在等待的人工确认（HDMI/静态人工项）记 **SKIP**，
  notes 写“测试已停止”，不再记 FAIL；
- 用户主动 cancel / 超时仍记 FAIL；
- `stop_reason` 已加入结果历史表（迁移列 `web_test_records.stop_reason`），
  结果详情 API 返回，前端结果详情展示（由 product_test 下次 build 带上）。

## 7. 短时冒烟老化的 AI 判定（2026-12-26）

60s 冒烟只覆盖部分模块（实测 VPU_DECODER/TPU 共 2/7），`ai_level=INCONCLUSIVE`
是设计预期，不是失败，不放宽规则。验收需 ≥600s 且覆盖全模块，才可能出现
`PASS` / `PASS_WITH_RISK`；短时冒烟只验证“上传→运行→监控→分析→归档”
链路和 module-log 可读性。

## 8. 600s 带工单老化验收通过（2026-12-26）

- 创建者/归属：**sdk2_4_v1**（session 093e8f24；`/tmp/wait_then_aging.py` 于 04:10 启动，
  等 140dc74a 结束后创建本测试）。此前“非 sdk2_4_v1 创建”的口头说法已更正。
- test_id `fc315ed1-416`：se13_aging_test，aging_time=600，test_code=AX4C35AZ，
  wo_no=HQSN20261225001-ZB，device_sn=HQDZTE0BFABBE0000。
- status=completed，8/8；temp_samples=292，max 44.3°C，avg 42.5°C。
- module_summary 7 类：VPU_DECODER/TPU/VPU_ENCODER/JPU/VPSS_CONVERTTO/
  cpu/stress-ng/VPSS_CSC；日志含 AGING_PASS_ALL。
- ai_level=PASS；archive_state=complete；idh_sync_status=ok；
  idh_fill_history 已记录（test_type=aging，passed=1，含 log_url）。

## 9. 2.2.9 IDH 首次终态证据（2026-12-26）

- test_id `71bc8c61-f39`：**创建者=代码开发**（05:02:33 通过 SE9 API 创建并 start）；
  se13_aging_test，aging_time=600，test_code=AX4C35AZ，wo_no=HQSN20261225001-ZB，
  device_sn=HQDZTE0BFABBE0000，source=manual。
- 05:19:26 completed（8/8），7 模块含 cpu/stress-ng，ai_level=PASS，archive_state=complete；
  IDH 首次且唯一 POST 即 completed（history_id 798e5496-01b5-4007-a2d5-ac7cdd9427c0，
  summary.zip 10140B），无 running 先导；租约已释放。
- 该条与 `36cd8d5f-594`（60s，2.2.8）、`fc315ed1-416`（600s）共同作为首次终态证据保留。

## 10. P0-6 归档体积与 500MB 降级路径（关闭）

- 2.2.9/2.2.10 四次老化（36cd8d5f 60s、bf7f22b8 60s、fc315ed1 600s、
  71bc8c61 600s）的归档目录总计 20–36KB；单文件：
  `aging_log.log.gz` ~4.5KB、`syslog.log.gz` ~1.9KB、
  `device_aging_summary.log` ~14KB、`meta.json` ~2.3KB。
- 远小于 `idh_file_max_mb=500` / IDH 512MB；`full_url` 为空，当前 full 归档
  不含大 results/logs。2.4GB 是老化测试包，不是归档体积。
- 结论：P0-6 关闭。降级路径已按配置阈值/比例验证；若未来 full 归档包含
  大 results/logs 且接近 500MB，再用真实大包复验。

## 11. P1-5 / P1-9 非破坏性补测

**P1-5 多次运行清理与日志隔离**
- 四次运行日志文件独立：`log/aging_<test_id>.log`（4.9K/5.2K/29.9K/50.1K），
  文件名与 mtime 各自对应，无追加串写。
- 归档目录独立：四个 `..._<test_id>` 目录各 20–36K、4 文件齐全。
- 四次 `remove_aging_files` 步骤均 pass，DUT 老化目录被清理。

**P1-9 上传超时 / 空间不足（mock 压测，不填盘）**
- 新增 `test_aging_upload_failures.py`：
  - 上传连续超时：仅尝试 `AGING_UPLOAD_MAX_ATTEMPTS=5` 次，失败日志明确，
    每次清理远端临时 tgz，不解压、不写 `.deploy_md5`；
  - 解压 `No space left on device`：返回失败、清理临时 tgz、不写部署标记；
  - 旧目录 `rm -rf` 空间不足：在解压前失败并清理。
- 3 passed。当前无上传前磁盘余量预检（见 E-05 方案）。

## 12. E-05 / E-10 方案（待排期）

**E-05 磁盘空间不足**
- 上传前 `df -Pk /data` 预检：要求 `可用空间 >= 包大小*2.5 + 1GB`；不足直接失败，
  步骤详情写“磁盘空间不足（需要 X，可用 Y）”，不删除现有结果/DB。
- 解压前再查一次；失败清理临时 tgz、保留旧归档。
- 单测用 mock `df`/`rm`/`tar` 输出验证，不真实填盘；真机仅在专门窗口用临时
  小分区/限额验证。

**E-10 老化进程被 kill / 重复启动**
- 启动老化前 `pgrep -f cv84x6_soc_aging`：已存在则拒绝重复启动/接管并记录；
  启动后写 pid 文件。
- monitor 发现进程消失且无终态日志 → failed/interrupted，不自动重启。
- 单测 mock `pgrep`/pid；真机 kill 测试需单独窗口并与产线错开。

## 13. C-08 老化中途 stop 补归档（2.2.10 发现 bug，已修待部署）

- 2.2.10 实测：test `9305d5d8-d95`（60s 老化）在 `monitor_aging` 中手动 stop
  （reason=aborted），结果 `archive_state=none`、`archive_dir` 为空——未补归档。
- 根因：`stop_test()` 直接置 `stopped`，不经过 `_on_status_change`；而
  `_archive_aging_if_missing` 只在 `_on_status_change` 里调用。
- 修复：`stop_test()` 对 `aging_test` 在置终态后调用
  `_archive_aging_if_missing`（设备日志可能因 SSH abort 失败 → partial）。
  新增 `test_c08_stop_archive.py`（老化 stop 触发归档、接口 stop 不触发）。
- 本地 `test_manager.py` md5 `41471648`；待 2.2.11 部署后真机复验
  `archive_state=partial`、归档含平台 aging/syslog 日志与 meta。
- 测试清理：DUT `/data/cv84x6_soc_aging` 已用 sudo 删除。

## 14. C-05 并发取号（2026-12-26 真机平台验证）

- 新增单测 `test_claim_first_sn_concurrent_threads_unique`、
  `test_claim_first_pair_concurrent_threads_unique`：6 线程同时
  `_claim_first_sn` / `_claim_first_pair`，SN/MAC id 与值均不重复，
  号池最终均为 `used`；`test_se13_station_loop.py` 25 passed。
- 真机平台（2.2.11）用 3 个假工位 `192.0.2.95/96/97` 同时 POST
  `/api/v1/production/loop/tasks`：
  - 3 个任务均创建成功，拿到的 SN 分别为
    `HQDZTE0BFABBC0000/0001/0002`（id 400/401/402），无重复；
    SE13 不占 MAC，`current_mac=null`，符合预期。
  - 创建时各自生成 `oem_192_0_2_9x.bin`（512B）。
  - 立即 DELETE 三个任务：全部 200 deleted；号池 400/401/402 回到 `unused`，
    SE13 unused 计数回到 32，`station_tasks` 无残留；
    三处 `oem_192_0_2_9x.bin` 已删除。
- 结论：并发 create 取号唯一性通过；清理无残留。

## 15. E-01 DUT 网络中断（2026-12-26 真机 2.2.12）

- 用例 `54979f5f-e49`：SE13 接口测试，启用 upload/chip/audio/usb/eth 等；
  启动 20s 后（audio_check 执行中）在 DUT 用 root 定时脚本
  `sleep 150; ip link set eth0 up` 并立即 `ip link set eth0 down`，
  网络中断约 150s，随后自动恢复。
- 结果：
  - `audio_check` 在断网期间无法完成，180s 步骤超时，
    step message=`步骤 音频检查 失败: 步骤执行超时（180s）`；
  - 测试终态 `failed`（非 running），`result_label` 为空但 error 字段含
    各失败步骤原因；后续 usb/eth 等按实际硬件状态失败；
  - 本测试 `station:192.168.1.9` 租约已释放（leases 中已无
    `manual:54979f5f-e49`），未卡 running；
  - DUT `eth0` 恢复 192.168.1.9，`/proc/uptime` 28081s，未重启。
- 说明：第一次尝试（499fe03b-fc4）断网 45s 落在 audio_check 尾部，
  恢复后步骤仍通过，未能暴露 SSH 失败；第二次把断网时间拉长到
  150s，覆盖整个步骤超时窗口后才得到确定性失败证据。
- 结论：E-01 通过——断网时步骤明确失败、任务终态失败、租约释放。

## 16. E-10 老化进程被 kill（2026-12-26 真机 2.2.12 实测）

- 线上 2.2.12 的 `config_service.py`（md5 f5e78543）已含 E-10 进程存活检查
  `aging_process_alive()`（`pgrep -f '[c]v84x6_soc_aging --aging_time'`）。
- 用例 `cdc95aef-76a`（SE13 aging_time=600，monitor_aging）运行中进程被 kill：
  - 07:47:18 最后一条 aging 日志后无输出；
  - 07:47:51（约 30s 无日志）记录
    `ERROR aging 老化进程已不存在（被 kill/崩溃），判定失败`；
  - 07:48:31 归档 `process_killed，full` → archive_state=complete；
  - 测试终态 failed，monitor_aging 步骤失败（90083ms），租约已释放。
- 重复启动：启动前 `pkill -9 -f "[c]v84x6_soc_aging --aging_time"` 清理旧实例，
  不产生双进程；单测 `test_aging_process_alive.py` 3 passed。
- 结论：E-10 通过（进程消失不再让 monitor 空等到 3 天超时）。

## 17. upload 阶段 stop→stopped/skip（2026-12-26 真机 2.2.12）

- 用例 `9c4d1002-845`（SE13 aging_time=600）：在 `upload_aging_files`
  （第 5/8 步，正在算包 MD5）调用 stop，reason=pm_upload_stop。
- 结果（result API + DB 一致）：
  - test status=`stopped`，stop_reason=`pm_upload_stop`；
  - `upload_aging_files` 步骤 result=`skip`，notes=`测试已停止`，
    `skipped=1`、`failed=0`、`passed=4`；
  - 归档 `archive_state=partial`，archive_dir 存在；
  - `station:192.168.1.9` 租约已释放。
- 说明：executor 在收到 `_stopped` 后把上传阶段的返回/异常统一转 SKIP；
  前端/详情 API 的 `skipped_items` 同一条可见。2.2.12 包内
  `test_executor.py` md5=4f1fda02 为必需。

### 17.1 2.2.14 复验与观察

- 2.2.14（2026-12-26 07:49 部署，VERSION=2.2.14，
  test_manager=de96f0f4、test_executor=c4bb0e96、aging_analysis=82192754、
  aging_archive=6376fcd）复验 upload stop：
  - `57bbc9b7-d51`：stop 落在 upload_aging_files 开始后约 2s，
    结果为 stopped，但该步骤未落记录（skipped=0）。
  - `3f68a013-a0a`：stop 落在 upload 开始后约 6s，结果为 stopped，
    skipped=2：index4 upload_aging_files skip、index5 也写 skip 但
    `step_name` 仍为 upload_aging_files、`step_label` 为 Run Aging Test
    （应为 run_aging_test）。notes 均为“测试已停止”，archive_state=partial。
- 结论：2.2.14 满足“不记 FAIL、终态 stopped、skip 可见”的主口径；
  但存在两个待修小问题：
  1) stop 距步骤开始很近时该步骤可能完全不落记录；
  2) 停止时补记的下一个步骤 name/label 不一致（index5 name 错为
     upload_aging_files）。
- 另：stopped 任务在 `_find_active_device_test()` 中仍会阻塞同 IP 新任务，
  直到后台线程结束（现场约 30–90s），停止后立刻重建会 409。
