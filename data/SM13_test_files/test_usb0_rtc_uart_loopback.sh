#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# ============================================================================
# SM13 USB0 + RTC UART 回环测试（寄存器发送）
#
# 接线：RTC UART 的 USB-UART 桥（CP210x 10c4:ea60）插在 USB0（39170000.usb）。
#
# RTC UART 是 RTC 域 DW APB UART：
#   base = 0x05022000, reg-shift=2, reg-io-width=4
#   主核 DTS 中 status="disable"，没有内核驱动占用。
#
# 判据：
#   1. USB0 切到 host，CP210x 枚举成功并由 cp210x 驱动绑定
#   2. 通过 /dev/mem 配置 RTC UART 为 115200 8N1，写 THR 发送唯一字符串
#   3. 在 USB0 对应的 /dev/ttyUSBx 上收到该字符串
#
# 注意：
#   - RTC UART 同时被 C906/MCU 使用；脚本保存/恢复 LCR/MCR/IER/divisor。
#   - 实测每个字节前会固定多出两个 0x00（不是 32 位 THR 高位、不是停止位/FIFO/
#     divisor/写入间隔导致），因此校验时过滤 0x00 填充，只校验有效数据序列。
#   - 脚本默认恢复 USB0 原来的 mode（若原来是 device，会切回 device）。
# ============================================================================

USB_ADDR=39170000.usb
DEBUGFS_USB=/sys/kernel/debug/usb
RTC_UART_BASE=0x05022000
DIVISOR=14
ATTEMPTS=3
PASS_FLAG=QA_PASS_USB0_RTC_UART_LOOP
FAIL_FLAG=QA_FAIL_USB0_RTC_UART_LOOP

TTY=
ORIG_MODE=
CHANGED_MODE=0

cleanup() {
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

echo "=== SM13 USB0 + RTC UART loopback (register TX) ==="
[ -f "$DEBUGFS_USB/$USB_ADDR/mode" ] || fail "debugfs $USB_ADDR/mode 不存在（USB0 控制器未就绪）"
command -v python3 >/dev/null 2>&1 || fail "缺少 python3"
[ -e /dev/mem ] || fail "缺少 /dev/mem"

ORIG_MODE=$(cat "$DEBUGFS_USB/$USB_ADDR/mode" 2>/dev/null)
echo "[INFO] USB0 $USB_ADDR 当前 mode: ${ORIG_MODE:-unknown}"
if [ "$ORIG_MODE" != "host" ]; then
    echo host > "$DEBUGFS_USB/$USB_ADDR/mode" 2>/dev/null
    CHANGED_MODE=1
    sleep 0.5
fi
[ "$(cat "$DEBUGFS_USB/$USB_ADDR/mode" 2>/dev/null)" = "host" ] || fail "USB0 无法切到 host"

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
    fail "USB0 下未找到 CP210x ttyUSB（RTC UART 的 USB-UART 桥是否插在 USB0？）"
fi

DRV=$(tty_driver "$TTY")
echo "[INFO] USB0 $USB_ADDR -> $TTY"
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
    PAT="RTCUART_USB0_$(date +%s)_$N"
    echo "[INFO] 第 $N 次: RTC UART 寄存器发送 $PAT，等待 $TTY 接收"
    if python3 - "$TTY" "$PAT" "$RTC_UART_BASE" "$DIVISOR" <<'PY'
import os, sys, mmap, struct, time, termios, select

dev = sys.argv[1]
pat = sys.argv[2].encode()
base = int(sys.argv[3], 0)
div = int(sys.argv[4], 0)

RBR = 0x00
IER = 0x04
IIR = 0x08
LCR = 0x0c
MCR = 0x10
LSR = 0x14
DR = 1 << 0
THRE = 1 << 5
TEMT = 1 << 6

tfd = os.open(dev, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
fd = None
m = None
try:
    a = termios.tcgetattr(tfd)
    a[0] = 0
    a[1] = 0
    a[3] = 0
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[4] = termios.B115200
    a[5] = termios.B115200
    a[6][termios.VMIN] = 0
    a[6][termios.VTIME] = 0
    termios.tcsetattr(tfd, termios.TCSANOW, a)
    termios.tcflush(tfd, termios.TCIOFLUSH)

    fd = os.open('/dev/mem', os.O_RDWR | os.O_SYNC)
    m = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED,
                  mmap.PROT_READ | mmap.PROT_WRITE, offset=base)

    def rd(o):
        return struct.unpack_from('<I', m, o)[0]

    def wr(o, v):
        struct.pack_into('<I', m, o, v & 0xffffffff)

    def wait_lsr(mask, timeout=0.3):
        t = time.time()
        while time.time() - t < timeout:
            if rd(LSR) & mask:
                return True
        return False

    lcr0 = rd(LCR)
    mcr0 = rd(MCR)
    ier0 = rd(IER)
    iir0 = rd(IIR)

    # 读取当前 divisor（DLAB=1 时 0x00=DLL, 0x04=DLM）
    wr(LCR, lcr0 | 0x80)
    dll0 = rd(RBR) & 0xff
    dlm0 = rd(IER) & 0xff
    wr(LCR, lcr0)

    # 配置 115200 8N1、复位 FIFO、正常模式（清 loopback bit）
    wr(IER, 0)
    wr(LCR, 0x83)
    wr(RBR, div & 0xff)
    wr(IER, (div >> 8) & 0xff)
    wr(LCR, 0x03)
    wr(IIR, 0x07)                 # FCR: enable + reset RX/TX FIFO
    wr(MCR, mcr0 & ~0x10)
    time.sleep(0.005)

    # 清掉可能残留的 RX 数据
    n = 0
    while (rd(LSR) & DR) and n < 256:
        rd(RBR)
        n += 1

    # 写 THR 发送
    for b in pat:
        if not wait_lsr(THRE, 0.2):
            break
        wr(RBR, b)
    wait_lsr(TEMT, 0.5)
    time.sleep(0.05)

    # 从 USB0 的 tty 接收
    rx = b''
    end = time.time() + 1.5
    while time.time() < end:
        r, _, _ = select.select([tfd], [], [], 0.05)
        if r:
            try:
                c = os.read(tfd, 4096)
            except BlockingIOError:
                continue
            if c:
                rx += c

    # 过滤实测固定出现的 0x00 填充
    filtered = bytes(b for b in rx if b != 0)
    print("RX_HEX=" + rx.hex())
    print("RX_FILTERED=" + filtered.decode(errors="replace"))
    sys.exit(0 if pat in filtered else 1)
finally:
    if m is not None:
        try:
            # 恢复 RTC UART 原寄存器
            wr(MCR, mcr0)
            wr(LCR, 0x83)
            wr(RBR, dll0)
            wr(IER, dlm0)
            wr(LCR, lcr0)
            wr(IER, ier0)
            wr(IIR, (iir0 & 0xc0) | 0x07)
        except Exception:
            pass
        try:
            m.close()
        except Exception:
            pass
    if fd is not None:
        try:
            os.close(fd)
        except Exception:
            pass
    try:
        os.close(tfd)
    except Exception:
        pass
PY
    then
        echo "[PASS] 第 $N 次接收并校验成功: $PAT"
        OK=1
        break
    fi
    echo "[FAIL] 第 $N 次未收到有效数据（已过滤 0x00 填充）"
    N=$((N + 1))
    sleep 0.3
done

echo "----------------------------------------------"
if [ "$OK" != "1" ]; then
    echo "  结果: FAIL（$ATTEMPTS 次尝试均未通过）"
    echo "  排查: USB0 是否 host、RTC UART 桥是否插在 USB0、RTC UART 是否被 C906/MCU 占用"
    echo "$FAIL_FLAG"
    exit 1
fi
echo "  结果: PASS"
echo "$PASS_FLAG"
exit 0
