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
| `test_usb_sm13.sh` | SM13 USB：USB0 device/UVC 虚拟摄像头 + USB1 host；U 盘可选 | SM13 专属 |
| `test_usb_uvc.sh` | 配置/检查 USB0 UVC gadget（640x480 YUYV 30fps） | SM13 专属 |
| `check_sdcard.sh` | SD 设备节点检测（`/dev/mmcblkX` 是否存在，产测 `sdcard_check` 使用） | SM13 专属 |
| `test_sdcard.sh` | SD 卡完整读写（挂载 FAT32 后 4MB 写入/回读 md5，手工调试用） | SM13 专属 |
| `set_interface_flag.sh` | 写入接口标志 | 复用 SE13 |
| `check_audio_all.sh` / `check_audio_loopback.sh` | 音频片内回环（case_a + case_b） | 复用 SE13 |
| `test_i2c_pmbus.sh` | IIC0 SCL↔SDA GPIO 回环 + PMBUS(DVFS) 电压检测 | SM13 专属（GPIO/电压判据版） |
| `test_i2c_rtc.sh` | RTC_IIC ↔ IIC1 GPIO 电气回环（SCL/SDA 两对） | SM13 专属（GPIO 电平读写版） |
| `test_uart_loopback.sh` | UART1 自回环（/dev/ttyS1，J1702） | SM13 专属 |
| `test_can_loopback.sh` | CAN0 TX/RX 回环（GPIO 电平读写，PWM2/PWM3 切 GPIO） | SM13 专属 |
| `test_fan_tach.sh` | FAN0 tach 测速（读 pwm-fan hwmon fan1_input） | SM13 专属 |
| `test_pcie_loopback.sh` | PCIE 回环（直接读写 SII/DBI 寄存器，live LTSSM 判定；按 ss_mode 自动选端口：1→ctrl0/2，2→ctrl0/1） | SM13 专属 |
| `test_usb1_uart0_loopback.sh` | USB1 + UART0：USB1 host，CP210x(ttyUSB) 发送，UART0 控制台回显校验 | SM13 专属 |
| `test_usb0_rtc_uart_loopback.sh` | USB0 + RTC UART：USB0 host，写 RTC UART 0x05022000 THR 发送，CP210x(ttyUSB) 接收校验 | SM13 专属 |
| `test_audio_digital_loopback.sh` | I2S0 ↔ ADAU1372 数字回环（codec Serial Input→Serial Output，1kHz Goertzel 判据） | SM13 专属（无工装） |

> 哨兵：SM13 专属脚本多数输出 `OK` / `FAIL`，在 `cfg/SM13_cfg/script_cmd_cfg.ini`
> 中对应 `pass_flag = OK` / `fail_flag = FAIL`；`test_uart_loopback.sh` 和两个
> USB-UART 回环脚本输出各自的 `QA_PASS_*` / `QA_FAIL_*`，配置时按脚本实际输出填写。
> SE13 复用脚本保持 `QA_PASS_*` / `QA_FAIL_*`。

### 回环测试夹具要求

| 测试项 | 工装 |
|--------|------|
| `test_can_loopback.sh` | CAN0_TX/RX 物理短接（PWM2/PWM3 切 GPIO 电平读写） |
| `test_usb_sm13.sh` / `test_usb_uvc.sh` | USB0 接 PC（UVC 枚举/出图）；不接时只验证 gadget 已绑定 |
| `check_sdcard.sh` | 插入 SD 卡（只检查设备节点） |
| `test_sdcard.sh` | 插入 SD 卡（FAT32，至少 8MB 可用空间，完整读写） |
| `test_uart_loopback.sh` | J1702 1x2 座子短接（TX↔RX 自回环） |
| `test_usb1_uart0_loopback.sh` | UART0 的 USB-UART 桥插 USB1；UART0 控制台 getty/login 正常运行（提供回显） |
| `test_usb0_rtc_uart_loopback.sh` | RTC UART 的 USB-UART 桥插 USB0；USB0 切 host；`/dev/mem` 可访问；C906/MCU 共用 RTC UART，脚本保存/恢复寄存器 |
| `test_i2c_rtc.sh` | RTC_IIC_SCL↔IIC1_SCL、RTC_IIC_SDA↔IIC1_SDA 两对直连（调试插座） |
| `test_i2c_pmbus.sh` | IIC0_SCL↔IIC0_SDA 短接 + PMBUS_SCL/SDA↔I2C0 直连（DVFS 电压验证） |
| `test_audio_digital_loopback.sh` | 无（回环在 ADAU1372 codec 内部完成，不需要跳线/外部线缆） |
| `test_pcie_loopback.sh` | `external` 模式：PCIE0/PCIE1 外部短接（产测夹具）；`internal` 模式无工装 |

> USB 角色：USB0 = `39170000.usb`（默认 device/UVC，可临时切 host），USB1 = `391f0000.usb`（host）。
> `test_usb_uvc.sh` 负责配置 UVC gadget。旧的 USB0↔USB1 公对公回环已由下面两个
> USB-UART 回环 case 取代。
>
> USB-UART 回环：
> - UART0 的 USB-UART 桥接在 **USB1**，对应 `/dev/ttyUSB0`；`test_usb1_uart0_loopback.sh`
>   通过 UART0 控制台行规程回显校验。
> - RTC UART 的 USB-UART 桥接在 **USB0**，对应 `/dev/ttyUSB1`；`test_usb0_rtc_uart_loopback.sh`
>   会临时把 USB0 切 host、写 RTC UART 寄存器发送，结束后恢复原 mode。
> - RTC UART：base `0x05022000`，8N1，divisor=14；实测每字节前固定多两个 `0x00`，
>   脚本在接收侧过滤 `0x00` 后校验有效数据序列。

> 引脚 → GPIO sysfs（CV84X6 实测）：
> IIC0_SDA=475, IIC0_SCL=476, IIC1_SDA=477, IIC1_SCL=478,
> RTC_IIC_SDA(PWR_GPIO14)=238, RTC_IIC_SCL(PWR_GPIO15)=239。
> PMBUS 的 SCL/SDA 引脚无法切 GPIO（SoC 硬件限制），故 PMBUS 用 DVFS 电压间接验证。

## 老化

不单独维护：老化包与 SE13 共用 `data/AGING_test_files/se13_aging/cv84x6_soc_aging.tgz`，
设备侧目录统一为 `/data/cv84x6_soc_aging`，按「老化时间」运行。

## 待办

- [ ] `check_emmc.sh` 当前按 SE13 口径校验 p5≥6GB（SM13 底板实测 p5=7.9G、p6=46.1G），
      分区表若有变动需同步调整
- [ ] SM13 专属接口测试项（其余外设）后续新增脚本时放本目录
