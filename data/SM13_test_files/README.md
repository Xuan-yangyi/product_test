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
| `test_usb.sh` | USB 控制器与存储读写 | 复用 SE13 |
| `set_interface_flag.sh` | 写入接口标志 | 复用 SE13 |

## 老化

不单独维护：老化包与 SE13 共用 `data/AGING_test_files/se13_aging/cv84x6_soc_aging.tgz`，
设备侧目录统一为 `/data/cv84x6_soc_aging`，按「老化时间」运行。

## 待办

- [ ] `check_emmc.sh` 当前按 SE13 口径校验 p5≥6GB（SM13 底板实测 p5=7.9G、p6=46.1G），
      分区表若有变动需同步调整
- [ ] SM13 专属接口测试项（其余外设）后续新增脚本时放本目录
