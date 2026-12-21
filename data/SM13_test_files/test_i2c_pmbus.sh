#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi
# ============================================================================
# SM13 IIC0 GPIO 回环 + PMBUS(DVFS) 电压检测
#
# 硬件连接（产线调试插座，图片 image-20261219-101729.png）：
#   IIC0_SCL 与 IIC0_SDA 直连  -> 一对回环（GPIO 电气测试）
#   PMBUS_SCL 与 I2C0_SCL、PMBUS_SDA 与 I2C0_SDA 直连（DVFS 电压间接验证）
#
# 测法：
#   1) IIC0_SCL <-> IIC0_SDA 用 GPIO 电平读写测物理连通（不改 DTS）
#   2) PMBUS 链路：DVFS 驱动读 CPU 电压 + info 里 pmic=JWH63782 addr=0x20
#      在合理范围内即证明 PMBUS_SCL/SDA 走线端到端可用（PMBUS 引脚无法切 GPIO）
#
# 引脚与 GPIO sysfs 编号（CV84X6 实测）：
#   IIC0_SDA = GPIO59 -> sysfs 475
#   IIC0_SCL = GPIO60 -> sysfs 476
#
# CPU 电压合理范围：890 ~ 970 mV（JWH63782 / MP2985B）
# ============================================================================

echo "=== SM13 IIC0 GPIO Loopback + PMBUS Voltage Test ==="

overall_ok=1
VOLT_MIN=890
VOLT_MAX=970

# ---------- 1. IIC0_SCL <-> IIC0_SDA GPIO 回环 ----------
echo "--- IIC0_SCL <-> IIC0_SDA (GPIO loopback) ---"

GPIO_SDA=475
GPIO_SCL=476

# 切引脚到 GPIO
cvi_pinmux -w IIC0_SDA/GPIO59 >/dev/null 2>&1
cvi_pinmux -w IIC0_SCL/GPIO60 >/dev/null 2>&1

echo $GPIO_SCL > /sys/class/gpio/export 2>/dev/null
echo $GPIO_SDA > /sys/class/gpio/export 2>/dev/null

if [ ! -d /sys/class/gpio/gpio$GPIO_SCL ] || [ ! -d /sys/class/gpio/gpio$GPIO_SDA ]; then
    echo "FAIL: IIC0 GPIO export 失败"
    overall_ok=0
else
    echo out > /sys/class/gpio/gpio$GPIO_SCL/direction
    echo in  > /sys/class/gpio/gpio$GPIO_SDA/direction

    echo 1 > /sys/class/gpio/gpio$GPIO_SCL/value
    sda_high=$(cat /sys/class/gpio/gpio$GPIO_SDA/value)

    echo 0 > /sys/class/gpio/gpio$GPIO_SCL/value
    sda_low=$(cat /sys/class/gpio/gpio$GPIO_SDA/value)

    echo "  SCL=1 -> SDA=$sda_high (期望 1)"
    echo "  SCL=0 -> SDA=$sda_low  (期望 0)"

    if [ "$sda_high" != "1" ] || [ "$sda_low" != "0" ]; then
        echo "FAIL: IIC0 SCL<->SDA 回环失败"
        overall_ok=0
    else
        echo "  IIC0 SCL<->SDA 回环 OK"
    fi

    echo $GPIO_SCL > /sys/class/gpio/unexport 2>/dev/null
    echo $GPIO_SDA > /sys/class/gpio/unexport 2>/dev/null
fi

cvi_pinmux -w IIC0_SDA/IIC0_SDA >/dev/null 2>&1
cvi_pinmux -w IIC0_SCL/IIC0_SCL >/dev/null 2>&1

# ---------- 2. PMBUS 电压检测 ----------
echo "--- PMBUS (DVFS) 电压检测 ---"

DVFS_DIR=/sys/devices/platform/cv84x2-dvfs
CPU_VOLT_FILE=$DVFS_DIR/cpu_volt_mv

if ! lsmod 2>/dev/null | grep -q soph_cv84x2_dvfs_pmbus; then
    echo "FAIL: soph_cv84x2_dvfs_pmbus 模块未加载"
    overall_ok=0
fi

if [ ! -d "$DVFS_DIR" ]; then
    echo "FAIL: 设备节点 $DVFS_DIR 不存在"
    overall_ok=0
fi

# 读 CPU 电压（文件形如 "940 mV (pmic=JWH63782)"，提取首个数字）
cpu_volt=$(cat "$CPU_VOLT_FILE" 2>/dev/null | grep -oE '[0-9]+' | head -1)
if [ -z "$cpu_volt" ]; then
    echo "FAIL: 无法读取 CPU 电压"
    overall_ok=0
else
    echo "  CPU 电压 = ${cpu_volt} mV"
    if [ "$cpu_volt" -ge "$VOLT_MIN" ] && [ "$cpu_volt" -le "$VOLT_MAX" ]; then
        echo "  PMBUS 电压正常 (范围 [${VOLT_MIN}, ${VOLT_MAX}]mV)"
    else
        echo "FAIL: CPU 电压 ${cpu_volt}mV 超出合理范围 [${VOLT_MIN}, ${VOLT_MAX}]mV"
        overall_ok=0
    fi
fi

# 交叉验证：DVFS info 里应能看到 pmic=JWH63782 addr=0x20
INFO_FILE=$(ls /sys/bus/platform/drivers/cv84x2-dvfs-pmbus/*/info 2>/dev/null | head -1)
if [ -n "$INFO_FILE" ]; then
    if grep -q "addr=0x20" "$INFO_FILE" 2>/dev/null; then
        echo "  PMIC 器件应答: $(grep -m1 'pmic=' "$INFO_FILE" | sed 's/^ *//')"
    else
        echo "FAIL: DVFS info 未检测到 PMIC addr=0x20"
        overall_ok=0
    fi
fi

echo ""
if [ "$overall_ok" -eq 1 ]; then
    echo "OK"
    exit 0
else
    echo "FAIL"
    exit 1
fi
