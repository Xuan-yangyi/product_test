#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# ============================================================================
# SM13 USB1 + UART0 回环测试
#
# 接线：UART0 的 USB-UART 桥（CP210x 10c4:ea60）插在 USB1（391f0000.usb）。
# 判据：
#   1. USB1 处于 host 模式，CP210x 枚举成功并由 cp210x 驱动绑定
#   2. 能在 /dev/ttyUSBx 上按 115200 8N1 打开（该 tty 的 sysfs 路径包含 391f0000.usb）
#   3. 从 ttyUSB 发送唯一字符串，UART0 控制台行规程原样回显，收到相同字符串
#
# 说明：UART0 同时是 SoC 控制台（ttyS0），回显来自控制台的 getty/login/shell。
#       发送不带回车，避免在控制台执行命令；测试前后用 Ctrl-C 清理输入行。
# ============================================================================

USB_ADDR=391f0000.usb
DEBUGFS_USB=/sys/kernel/debug/usb
BAUD=115200
ATTEMPTS=3
PASS_FLAG=QA_PASS_USB1_UART0_LOOP
FAIL_FLAG=QA_FAIL_USB1_UART0_LOOP

TTY=
ORIG_MODE=
CHANGED_MODE=0

cleanup() {
    [ -n "$TTY" ] && [ -c "$TTY" ] && printf '\003' > "$TTY" 2>/dev/null
    if [ "$CHANGED_MODE" = "1" ] && [ -n "$ORIG_MODE" ] && [ -f "$DEBUGFS_USB/$USB_ADDR/mode" ]; then
        echo "$ORIG_MODE" > "$DEBUGFS_USB/$USB_ADDR/mode" 2>/dev/null
    fi
}
trap cleanup EXIT INT TERM

fail() { echo "[FAIL] $*"; echo "$FAIL_FLAG"; exit 1; }

find_tty_for_usb() {
    for _t in /dev/ttyUSB*; do
        [ -c "$_t" ] || continue
        _p=$(readlink -f "/sys/class/tty/$(basename "$_t")/device" 2>/dev/null)
        case "$_p" in
            *"$USB_ADDR"*) echo "$_t"; return 0 ;;
        esac
    done
    return 1
}

tty_driver() {
    readlink -f "/sys/class/tty/$(basename "$1")/device/driver" 2>/dev/null
}

echo "=== SM13 USB1 + UART0 loopback ==="
[ -f "$DEBUGFS_USB/$USB_ADDR/mode" ] || fail "debugfs $USB_ADDR/mode 不存在（USB1 控制器未就绪）"
ORIG_MODE=$(cat "$DEBUGFS_USB/$USB_ADDR/mode" 2>/dev/null)
echo "[INFO] USB1 $USB_ADDR 当前 mode: ${ORIG_MODE:-unknown}"
if [ "$ORIG_MODE" != "host" ]; then
    echo host > "$DEBUGFS_USB/$USB_ADDR/mode" 2>/dev/null
    CHANGED_MODE=1
    sleep 0.5
fi
[ "$(cat "$DEBUGFS_USB/$USB_ADDR/mode" 2>/dev/null)" = "host" ] || fail "USB1 无法切到 host"

# 等待 CP210x 枚举（USB1 host 切换后可能需要重新枚举）
WAIT=0
while [ "$WAIT" -lt 20 ]; do
    TTY=$(find_tty_for_usb)
    [ -n "$TTY" ] && break
    sleep 0.5
    WAIT=$((WAIT + 1))
done
if [ -z "$TTY" ]; then
    echo "[INFO] lsusb:"; lsusb 2>/dev/null
    echo "[INFO] lsusb -t:"; lsusb -t 2>/dev/null
    echo "[INFO] dmesg:"; dmesg | tail -12 2>/dev/null
    fail "USB1 下未找到 CP210x ttyUSB（UART0 的 USB-UART 桥是否插在 USB1？）"
fi

DRV=$(tty_driver "$TTY")
echo "[INFO] USB1 $USB_ADDR -> $TTY"
echo "[INFO] sysfs: $(readlink -f "/sys/class/tty/$(basename "$TTY")/device" 2>/dev/null)"
echo "[INFO] driver: ${DRV:-none}"
case "$DRV" in
    *cp210x*) ;;
    *) fail "驱动不是 cp210x: ${DRV:-none}" ;;
esac
lsusb -d 10c4:ea60 >/dev/null 2>&1 || fail "lsusb 未看到 10c4:ea60 CP210x"

OK=0
N=1
while [ "$N" -le "$ATTEMPTS" ]; do
    PAT="USB1UART0_$(date +%s)_$N"
    echo "[INFO] 第 $N 次: 发送 $PAT（等待 UART0 控制台回显）"
    if python3 - "$TTY" "$PAT" <<'PY'
import os, sys, termios, select, time

dev = sys.argv[1]
pat = sys.argv[2].encode()
fd = os.open(dev, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
try:
    a = termios.tcgetattr(fd)
    a[0] = 0
    a[1] = 0
    a[3] = 0
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[4] = termios.B115200
    a[5] = termios.B115200
    a[6][termios.VMIN] = 0
    a[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, a)
    termios.tcflush(fd, termios.TCIOFLUSH)

    # 让 UART0 控制台回到 login/shell 且回显打开：Ctrl-C + CR，丢弃提示符
    os.write(fd, b'\x03')
    time.sleep(0.1)
    os.write(fd, b'\r')
    time.sleep(0.2)
    termios.tcflush(fd, termios.TCIOFLUSH)

    # 不带回车，避免在控制台执行命令；行规程会原样回显字符
    os.write(fd, pat)
    rx = b''
    end = time.time() + 1.5
    while time.time() < end:
        r, _, _ = select.select([fd], [], [], 0.05)
        if r:
            try:
                c = os.read(fd, 4096)
            except BlockingIOError:
                continue
            if c:
                rx += c
    os.write(fd, b'\x03')       # 清掉控制台输入行
    print("RX_HEX=" + rx.hex())
    print("RX_TXT=" + rx.decode(errors="replace"))
    sys.exit(0 if pat in rx else 1)
finally:
    try:
        os.close(fd)
    except Exception:
        pass
PY
    then
        echo "[PASS] 第 $N 次回显匹配: $PAT"
        OK=1
        break
    fi
    echo "[FAIL] 第 $N 次未收到完整回显"
    N=$((N + 1))
    sleep 0.3
done

echo "----------------------------------------------"
if [ "$OK" != "1" ]; then
    echo "  结果: FAIL（$ATTEMPTS 次尝试均未通过）"
    echo "  排查: USB1 是否 host、UART0 桥是否插在 USB1、UART0 控制台 getty 是否运行"
    echo "$FAIL_FLAG"
    exit 1
fi
echo "  结果: PASS"
echo "$PASS_FLAG"
exit 0
