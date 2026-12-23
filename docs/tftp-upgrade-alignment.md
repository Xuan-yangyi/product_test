# TFTP 升级逻辑对齐（SE13 / SM13 产测）

本文记录 `product_test` 平台与 SDK U-Boot 自动 TFTP 流程的对照、已修漏洞和仍需现场确认的边界。
U-Boot 侧源码：`sdk2.4/u-boot-2021.10/board/cvitek/cv84x6/board.c`、
`sdk2.4/u-boot-2021.10/cmd/cvi_oem_write.c`。
sdk2_4_v1 确认的 U-Boot 提交：`cvi_oem_merge` = `4b0528de14`，`fip_new` 回退 = `216f143e80`，
去掉 SD 卡 `auto_tftp.done` 一次性标记 = `4e1d45fb22`。

## 1. U-Boot 实际顺序

SD 卡根目录存在 `config.txt` 时，`board_late_init()` 调用 `tftp_update_try()`：

1. 解析 `config.txt`（`ipaddr/serverip/netmask/ethact/tftpblocksize/tftpwindowsize/DTS_TYPE/...`）
2. `tftp_make_oem_file()`：按 `ipaddr` 生成 `oem_<ip>.bin`，例如 `10.80.40.150` -> `oem_10_80_40_150.bin`
3. 设置 `bootcmd`：
   - `tftp ${oem_file}` -> `cvi_oem_merge <addr> 0x200 0`
   - `cvi_dts_reload`
   - `tftp boot_fip.scr` -> `fip.bin`
   - `tftp boot_emmc.scr` -> gpt/misc/boot/data/rootfs/rootfs_rw/recovery 及分片
   - 从 eMMC 启动，不 reset

`cvi_oem_merge` 只对平台镜像中**全 0** 的 `SN0`、`MAC0`、`MAC1` 继承设备 boot1 原值；
其它字段（DEVICE_SN、产品字段、flags）以平台 bin 为准。SE13 平台 bin 的 SN/MAC 全 0，
DEVICE_SN 和产品字段有值。

## 2. U-Boot 侧已确认（sdk2_4_v1）

- `216f143e80`：回退 `fip_new.bin` 优先，恢复 `boot_fip.scr` + `fip.bin` 流程。
- `4b0528de14`：`cvi_oem_merge` 合并设备内置 SN/MAC，只继承平台 bin 中全 0 的
  SN0/MAC0/MAC1。
- `4e1d45fb22`：去掉 SD 卡上的 `auto_tftp.done` 一次性标记。

**由此产生的现场约束**：只要产测 SD 卡还插着且根目录有 `config.txt`，每次上电都会
重新进入 TFTP 升级流程。测试完成后必须拔掉 SD 卡（或删除/改名 `config.txt`），
否则会反复刷机。平台侧无法替现场拔卡，需要在作业指导书中明确。

## 3. 平台侧已修

| 问题 | 修法 |
|---|---|
| TFTP 服务器使用 `SO_REUSEADDR`，手工 nohup 实例可与服务内实例同时 bind :69 | 去掉 `SO_REUSEADDR`；第二个实例 bind 直接 `EADDRINUSE` |
| 每个工位 `prepare` 都无条件 `stop()` TFTP，会打断其他工位正在传的固件 | 相同 root（如 `/data/tftp`）复用正在运行的实例；不同 root 且有其他运行流程时直接拒绝；只有最后一个流程退出才停共享服务 |
| auto/manual 的 OEM 文件名不一致：平台按 `device_ip`，U-Boot 按 `ipaddr` | 平台改为 `uboot_ip or device_ip`，与 U-Boot `ipaddr` 对齐 |
| 手动 U-Boot 指令序列写死 `oem_file=oem.bin`，任务级/共享 root 只有 `oem_<ip>.bin` | 会话目录同时写 `oem.bin` 和 `oem_<ip>.bin`，指令变量使用 `flow.oem_file` |
| 手动模式实际多拉一个 `boot.scr`，但进度只统计 `.cmd` 里的文件，永远差 1 个 | `expected_flow_tftp_files()` 仅在 manual 模式补 `boot.scr`；auto 模式不补 |
| 配置了任务级 `tftp_root` 就跳过 TFTP 自检 | 任务级 root 也自检 OEM 与 boot.scr；bind 非 `0.0.0.0` 时用 bind 地址自检 |
| auto TFTP 在 `booting` 阶段传输，但 station loop 只在 `uboot/preparing` 上报进度 | `booting` 阶段也读取文件数进度；传完 100% 后不再覆盖后续启动状态 |
| 多工单使用不同固件包时，TFTP 状态接口拿第一条流程的清单套所有工位 | 按 peer IP/流程各自的 `tftp_expected` 计算 `files_done/files_total` |
| `stop()` 后立即 `start()` 会清 `_stop`，旧传输线程可能继续发包 | stop 给活动传输打 `cancelled` 标记，传输循环检查 |
| 文件被替换/读短时仍标记完成 | 只有 `sent_total == size` 才加入 `completed` |
| SE13 手动 U-Boot 序列仍用 `cvi_oem_write`，会直接写全 0 SN/MAC | `adapt_oem_write_sequence()` 在 SE13 手动流程把 `cvi_oem_write` 改成 `cvi_oem_merge <addr> <size> 0` |
| SE13 创建时只读挑 SN，多工位可能生成同一个 DEVICE_SN 的 `oem_<IP>.bin` | 创建时用 `oem_service.reserve()` 原子预占，写入 `current_sn_id`；worker 第一轮 `_pick_retry()` 直接沿用 |

## 4. 文件清单与进度

- `expected_tftp_files(root)`：从 TFTP root 的 `*.cmd` 解析所有 `tftp` 目标文件名。
- `expected_flow_tftp_files(root, oem_file, auto_tftp, fw_name)`：
  - 加入 `oem_file`
  - manual 模式（`auto_tftp=false`）若存在 `boot.scr` 或 `<fw>/boot.scr`，补 `boot.scr`
- 当前完整包统计为 **67 个文件**（66 个 `.cmd` 目标 + 1 个 OEM；manual 模式再加 boot.scr）。
- `TFTPServer.completed[peer_ip]` 记录本轮已完成文件；收到 `oem_<ip>.bin` RRQ 时清空该 peer 的上一轮记录。
- 每个流程 `prepare` 时调用 `reset_peer(ip)`，避免上电前显示上一轮 100%。

## 5. 仍需确认/未覆盖

1. **分区跳过**：`boot_emmc-*.cmd` 在 `ota_one_partition` / `load_partition` 设置时会跳过部分分区。
   平台目前按全部 `.cmd` 统计；若现场 `config.txt` 设置这两个变量，进度会停在未拉取的文件上。
   需 U-Boot 侧确认产测 `config.txt` 永远不设置它们，或平台按实际分支动态生成清单。
2. **重复 OEM RRQ**：当前把任意 `oem_<ip>.bin` 请求视为新一轮开始并清空完成记录；如果 U-Boot
   在传完其它文件后又重发 OEM，进度会回退。正常顺序下 OEM 是第一个文件。
3. **external=true**：使用 dnsmasq 时不启动内置 TFTP，也不做本地自检；`tftp_expected` 依赖外部
   root 的 `.cmd`，当前分支未生成清单。
4. **`.cmd` 静态扫描**：若固件包中存在未实际执行的 `.cmd`，文件数会偏大；当前包所有
   `boot_emmc-*.cmd` 都会被执行。
5. **限速**：`tftp.rate_mibps` 配置存在但未启用；10 工位并发时依赖网络自身背压。
6. **U-Boot 版本**：SE13 必须使用带 `cvi_oem_merge` 的 U-Boot；旧版本会直接写平台 bin，
   把设备 SN/MAC 清零。该部分由 sdk2_4_v1 确认现场 SD 镜像版本。
7. **SD 卡必须拔除**：`auto_tftp.done` 标记去掉后，插着带 `config.txt` 的 SD 卡每次上电
   都会重新升级；测试完成必须拔卡或禁用 `config.txt`。`_clean_marker()` 已无必要，保留无害。
8. **SE13 预占 TTL**：创建时预占的 SN 受 `reserve_ttl_seconds` 约束；正常 worker 会立即
   prepare 并续租，若创建后长时间不启动，预占可能过期，第一轮会重新取号并覆盖预生成 bin。

## 6. 验证

```bash
python -m pytest backend/tests/test_tftp_alignment.py \
  backend/tests/test_se13_station_loop.py \
  backend/tests/test_interface_loop.py -q
```

覆盖：manual/auto 文件清单、OEM 文件名优先 uboot_ip、双 TFTP 实例 bind 失败、
多工单不同文件数进度。
