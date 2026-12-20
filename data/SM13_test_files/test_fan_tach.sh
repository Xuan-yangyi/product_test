#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# FAN0 tach 测速测试脚本
# 读 pwm-fan 驱动注册的 hwmon 节点 fan1_input 获取风扇转速
#
# fan0 定义(dts): pwm-fan, PWM0 ch0 调速, FANTACH0 输入 -> PWMX4 fan-speed 捕获 (pwm1 ch0)
# 转速节点由 pwm-fan 驱动通过 hwmon 注册, 编号不固定, 按 name=pwmfan 查找

echo "=== FAN0 Tach Test ==="

# 1. 按 hwmon name 找到 pwmfan 的 fan1_input / pwm1
FAN_INPUT=
FAN_PWM=
for h in /sys/class/hwmon/hwmon*; do
    [ "$(cat "$h/name" 2>/dev/null)" = "pwmfan" ] || continue
    FAN_INPUT="$h/fan1_input"
    FAN_PWM="$h/pwm1"
    break
done
if [ -z "$FAN_INPUT" ] || [ ! -f "$FAN_INPUT" ]; then
    echo "FAIL: 找不到 pwmfan 的 fan1_input 节点（pwm-fan 驱动未加载或未注册 hwmon）"
    echo "FAIL"
    exit 1
fi

# 2. 主动给一个中等占空比，保证风扇在转且转速可测；测完恢复原值
ORIG_PWM=
if [ -w "$FAN_PWM" ]; then
    ORIG_PWM=$(cat "$FAN_PWM" 2>/dev/null)
    echo 128 > "$FAN_PWM" 2>/dev/null
    sleep 3
fi
restore_pwm() {
    if [ -n "$ORIG_PWM" ] && [ -w "$FAN_PWM" ]; then
        echo "$ORIG_PWM" > "$FAN_PWM" 2>/dev/null
    fi
}
trap restore_pwm EXIT HUP INT TERM

# 3. 读转速（读 3 次取平均，避免瞬时抖动）
rpm_sum=0
rpm_cnt=0
for i in 1 2 3; do
    rpm=$(cat "$FAN_INPUT" 2>/dev/null)
    if [ -n "$rpm" ]; then
        rpm_sum=$((rpm_sum + rpm))
        rpm_cnt=$((rpm_cnt + 1))
    fi
    sleep 0.5
done

if [ "$rpm_cnt" -eq 0 ]; then
    echo "FAIL: 无法读取风扇转速"
    echo "FAIL"
    exit 1
fi

rpm_avg=$((rpm_sum / rpm_cnt))
echo "FAN0 转速 = ${rpm_avg} RPM (pwm1=${ORIG_PWM:-未写入} 测试时=128)"

# 4. 判定：合理转速区间表示风扇在转且 tach 通路正常
if [ "$rpm_avg" -ge 300 ] && [ "$rpm_avg" -le 20000 ]; then
    echo "OK"
    exit 0
else
    echo "FAIL: 转速异常 (${rpm_avg} RPM)，风扇未转或 tach 通路异常"
    echo "FAIL"
    exit 1
fi
