# cp210x 驱动（BM1688/SE9 盒子 USB 转串口）

## 为什么需要

BM1688 盒子（SE9）自带内核 `5.10.4-f79e79f5c-sophon-custom` **没有编译任何 USB 转串口驱动**：

```
CONFIG_MODULES=y
CONFIG_MODVERSIONS=y
# CONFIG_USB_SERIAL_CP210X is not set
# CONFIG_USB_SERIAL_CH341    is not set
# CONFIG_USB_SERIAL_FTDI_SIO is not set
# CONFIG_USB_SERIAL_PL2303   is not set
```

CP210x 适配器插上后 `lsusb` 能看到 `10c4:ea60`，但不会生成 `/dev/ttyUSB*`，生产测试的
SOC/MCU 串口就用不了。这里放一个与内核完全匹配的 `cp210x.ko`，装机脚本一跑即可。

## 一键安装

```bash
sudo ./install.sh
```

脚本会：
1. 校验内核版本是否为 `5.10.4-f79e79f5c-sophon-custom`（不匹配会拒绝，避免装错内核模块）；
2. 复制到 `/lib/modules/$(uname -r)/kernel/drivers/usb/serial/cp210x.ko`；
3. `depmod -a`，写 `/etc/modules-load.d/cp210x.conf`，实现开机自动加载；
4. 立即 `modprobe`，并打印 `/dev/ttyUSB*`。

装好后：**`/dev/ttyUSB0` = MCU，`/dev/ttyUSB1` = SOC**（在 SM13 测试板上实测）。

## 重新编译（换内核或换盒子时）

`build.sh` 里是完整过程，核心是**用盒子自己的内核基线 + 自己的 /proc/config.gz**：

```bash
BOX=10.80.40.68
SRC=/media/sophgo/xiaohao.liu/cv84x2_sdk/linux_5.10
KVER=$(ssh $BOX uname -r)              # 5.10.4-f79e79f5c-sophon-custom
COMMIT=${KVER#5.10.4-}; COMMIT=${COMMIT%-sophon-custom}   # f79e79f5c

git -C $SRC archive $COMMIT | tar -x -C /tmp/kbuild
cd /tmp/kbuild
sed -i "s/^EXTRAVERSION = .*/EXTRAVERSION = -$COMMIT/" Makefile
ssh $BOX 'zcat /proc/config.gz' > .config
scripts/config --module USB_SERIAL_CP210X
scripts/config --set-str LOCALVERSION "-sophon-custom"
scripts/config --disable STACKPROTECTOR --disable STACKPROTECTOR_STRONG --disable STACKPROTECTOR_PER_TASK
make ARCH=arm64 CROSS_COMPILE=<toolchain>/bin/aarch64-linux-gnu- olddefconfig
make ARCH=arm64 CROSS_COMPILE=... modules_prepare -j
make ARCH=arm64 CROSS_COMPILE=... M=drivers/usb/serial modules \
     KBUILD_MODPOST_WARN=1 KCFLAGS=-fno-stack-protector
```

### 两个坑

| 现象 | 原因 / 处理 |
|---|---|
| `Unknown symbol __stack_chk_guard` | 内核 config 里有 `CONFIG_STACKPROTECTOR=y`，但该内核没导出这个符号；必须禁掉 stack protector，或编译时加 `-fno-stack-protector` |
| `version magic ... should be ...` | `EXTRAVERSION` 必须是内核 commit 短哈希、`LOCALVERSION=-sophon-custom`，否则 vermagic 对不上 |

编出来的模块 vermagic 与内核完全一致，`insmod` / `modprobe` 都**不需要 `-f`**。

## 兼容性

- 模块仅适用于内核 `5.10.4-f79e79f5c-sophon-custom`（aarch64）。换内核后必须按上面步骤重编。
- 如果目标盒子内核已带 cp210x，`install.sh` 会检测到已加载并跳过。
- 平台侧串口同时支持 `socket://host:port`，实在装不了驱动时可以走串口服务器。
