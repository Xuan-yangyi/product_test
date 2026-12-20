# SM13 测试脚本（初版）

> 本目录为 SM13 产品线专用脚本目录。当前版本为**框架初版**：接口测试脚本暂从 SE13 复用，
> 仅包含烧录（OEM/SN/MAC）、基础检查（芯片/DDR/固件/eMMC）、以太网、USB；
> 后续 SM13 专属脚本设计完成后直接替换本目录文件，不影响 SE13。

## 脚本清单

| 脚本 | 用途 | 来源 |
|------|------|------|
| `burn_oem.sh` | OEM / SN / MAC 烧录（选号弹窗调用） | 复用 SE13 |
| `check_emmc.sh` | eMMC 分区容量检查 | 复用 SE13（阈值待按 SM13 规格调整） |
| `test_network.sh` | 以太网链路与连通性 | 复用 SE13 |
| `test_usb.sh` | SE13 USB 控制器与存储读写（SM13 不再使用） | 复用 SE13 |
| `test_usb_sm13.sh` | SM13 USB：USB0/USB1 都切 host，两个口各插 U 盘并检查自动挂载到 /media/storage-* | SM13 专属 |
| `test_usb_uvc.sh` | 配置/检查 USB0 UVC gadget（640x480 YUYV 30fps） | SM13 专属 |
| `test_sdcard.sh` | SD 卡检测/读写（挂载 FAT32 后 4MB 写入/回读 md5） | SM13 专属 |
| `set_interface_flag.sh` | 写入接口标志 | 复用 SE13 |
| `test_i2c_pmbus.sh` | I2C0 / PMBus 回环（0x20 JWH63782，J1703/J1704） | SM13 专属 |
| `test_i2c_rtc.sh` | I2C1 / RTC_I2C 回环（0x4C，J1700/J1701） | SM13 专属 |
| `test_uart_loopback.sh` | UART1 自回环（/dev/ttyS1，J1702） | SM13 专属 |
| `test_audio_digital_loopback.sh` | I2S0 ↔ ADAU1372 数字回环（codec Serial Input→Serial Output，1kHz Goertzel 判据） | SM13 专属（无工装） |
| `test_fan_tach.sh` | FAN0 tach 测速（读 pwm-fan hwmon fan1_input） | SM13 专属 |

### 回环测试夹具要求

| 测试项 | 工装 |
|--------|------|
| `test_i2c_pmbus.sh` | J1703、J1704 两处 1x2 座子**都接上** |
| `test_i2c_rtc.sh` | J1700、J1701 两处 1x2 座子**都接上** |
| `test_uart_loopback.sh` | J1702 1x2 座子短接（TX↔RX 自回环） |
| `test_audio_digital_loopback.sh` | 无（回环在 ADAU1372 codec 内部完成，不需要跳线/外部线缆） |

| `test_usb_loopback.sh` | USB0(UVC) ↔ USB1(host) 公对公线，USB1 枚举到 UVC 设备 |
| `test_usb_sm13.sh` | USB0、USB1 各插一个 U 盘（vfat/FAT32），检查 udev 自动挂载 |
| `test_sdcard.sh` | 插入 SD 卡（FAT32，至少 8MB 可用空间） |

> USB 检查：USB0 = `39170000.usb`、USB1 = `391f0000.usb` 都切 host，两个口各插 U 盘，
> 由 `/etc/udev/rules.d/98-hd-mount.rules` -> `/sbin/automount.sh` 自动挂载到
> `/media/storage-hot-sdX1`。
> UVC/ACM device-mode loopback 在 SM13 底板上不可用（USB0 device 模式硬件路径不支持），
> 已关闭对应 case。

> 任一座子未接，对应脚本会因器件无应答而判 FAIL。
> 注意：PMBus（0x20）**不支持 SMBus 读**，禁止用 `i2cget`/`i2cdump` 探测，会把 I2C0 控制器读死，只能 `i2ctransfer`。

## 老化

不单独维护：老化包与 SE13 共用 `data/AGING_test_files/se13_aging/cv84x6_soc_aging.tgz`，
设备侧目录统一为 `/data/cv84x6_soc_aging`，按「老化时间」运行。

## 待办

- [ ] `check_emmc.sh` 当前按 SE13 口径校验 p5≥6GB（SM13 底板实测 p5=7.9G、p6=46.1G），
      分区表若有变动需同步调整
- [ ] SM13 专属接口测试项（其余外设）后续新增脚本时放本目录
