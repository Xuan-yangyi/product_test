#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi
# ============================================================================
# SM13 I2S0 <-> ADAU1372 数字回环测试（无需任何工装/跳线）
#
# 回环点：外部 ADAU1372 codec 内部把 Serial Input（DAC_SDATA，pin33）直接
#         路由到 Serial Output（ADC_SDATA0/1，pin34/35），不经过 DAC/ADC 模拟。
#
# 覆盖：SoC I2S0 TX/RX + DMA + MCLK/BCLK/LRCLK/SDO/SDI0 电气链路 +
#       codec 串行口。不覆盖 DAC/ADC 模拟、HP 放大、J1202 模拟回环。
#
# 判据：播放 1kHz 正弦（48k/32bit/立体声），同时采集同一张卡，
#       对采集数据做 1kHz Goertzel，要求：
#         - peak > 50M（有信号，不是静音）
#         - 1kHz 幅度 > 0.15 * RMS
#         - 1kHz 幅度 > 5 * max(900Hz, 1100Hz)（排除噪声/哼声）
#
# 依赖：kernel 侧 adau1372 驱动已使能 XTAL_DIS / MODE_MP1=0 / MP6=0 /
#       SOUT_CONTROL0；dw_i2s 支持播放+录音同时进行（见 build/linux 改动）。
# ============================================================================

CARD=
RATE=48000
BITS=32
CH=2
CAP_SEC=2
I2C_BUS=2
CODEC_ADDR=0x3c
KO_DIR=/mnt/system/ko
ADAU_KOS="snd-soc-adau-utils snd-soc-adau1372 snd-soc-adau1372-i2c cv186x_adau1372"
WORKDIR=/tmp/audio_digital_loopback
TONE=$WORKDIR/tone_1k_48k_32.wav
CAP=$WORKDIR/capture.wav
SOUT_SRC_REG=0x13
SOUT_SRC_LOOPBACK=0x98   # Serial Input 0/1 -> Serial Output 0/1
SOUT_SRC_NORMAL=0x54     # Output ASRC0/1 (正常 ADC 采集路径)

TINYPLAY=$(command -v tinyplay 2>/dev/null)
[ -n "$TINYPLAY" ] || TINYPLAY=/usr/sbin/tinyplay
TINYCAP=$(command -v tinycap 2>/dev/null)
[ -n "$TINYCAP" ] || TINYCAP=/usr/sbin/tinycap
I2CTRANSFER=$(command -v i2ctransfer 2>/dev/null)
[ -n "$I2CTRANSFER" ] || I2CTRANSFER=/usr/sbin/i2ctransfer

PLAY_PID=""
CAP_PID=""

cleanup() {
    [ -n "$PLAY_PID" ] && kill "$PLAY_PID" 2>/dev/null
    [ -n "$CAP_PID" ] && kill "$CAP_PID" 2>/dev/null
    wait 2>/dev/null
    # 恢复 codec 串行输出到正常 ADC/ASRC 路径
    "$I2CTRANSFER" -y -f $I2C_BUS w3@$CODEC_ADDR 0x00 $SOUT_SRC_REG $SOUT_SRC_NORMAL >/dev/null 2>&1
    rm -f "$CAP"
}

fail() {
    echo "FAIL: $*"
    cleanup
    exit 1
}

# 四个 KO 由 product_test 自己检查/加载，不依赖 bmrt_loadko.sh 的定制
ensure_adau_modules() {
    for _ko in $ADAU_KOS; do
        [ -f "$KO_DIR/$_ko.ko" ] || fail "missing KO: $KO_DIR/$_ko.ko"
    done

    for _ko in $ADAU_KOS; do
        _mod=$(echo "$_ko" | tr '-' '_')
        if lsmod | awk '{print $1}' | grep -qx "$_mod"; then
            echo "module $_mod already loaded"
            continue
        fi
        echo "insmod $KO_DIR/$_ko.ko"
        insmod "$KO_DIR/$_ko.ko" || fail "insmod $KO_DIR/$_ko.ko failed"
    done

    _n=0
    while [ "$_n" -lt 20 ]; do
        if grep -q "cvi_cv186x_dw" /proc/asound/cards 2>/dev/null && \
           [ -e /sys/bus/i2c/devices/2-003c ]; then
            return 0
        fi
        sleep 0.25
        _n=$((_n + 1))
    done
    fail "adau1372 card/i2c not ready after loading modules"
}

trap 'cleanup' INT TERM

# 先确保模块已加载，再识别声卡编号
ensure_adau_modules
CARD=$(awk '/cvi_cv186x_dw/ {print $1; exit}' /proc/asound/cards 2>/dev/null)
[ -n "$CARD" ] || fail "sound card cvi_cv186x_dw not found after loading modules"

echo "=== SM13 I2S0 <-> ADAU1372 Digital Loopback Test ==="
echo "card=$CARD rate=$RATE bits=$BITS ch=$CH capture=${CAP_SEC}s (no fixture required)"

# --- 1. 基本依赖检查 ---------------------------------------------------------
grep -q "cvi_cv186x_dw" /proc/asound/cards 2>/dev/null || \
    fail "sound card cvi_cv186x_dw not found (check sound_ext2 / DTS / codec driver)"
[ -e /sys/bus/i2c/devices/2-003c ] || \
    fail "adau1372 not found on i2c-2 @0x3c"
[ -x "$TINYPLAY" ] || fail "tinyplay not found"
[ -x "$TINYCAP" ] || fail "tinycap not found"
[ -x "$I2CTRANSFER" ] || fail "i2ctransfer not found"
command -v python3 >/dev/null 2>&1 || fail "python3 not found"

mkdir -p "$WORKDIR" || fail "cannot create $WORKDIR"

# --- 2. 生成 1kHz 测试音（48k / 32bit / 立体声 / 3s） -----------------------
python3 - "$TONE" <<'PY' || fail "generate 1kHz tone failed"
import wave, struct, math, sys
path = sys.argv[1]
rate, sec, amp = 48000, 3, 0.3
w = wave.open(path, 'wb')
w.setnchannels(2)
w.setsampwidth(4)
w.setframerate(rate)
buf = bytearray()
for i in range(rate * sec):
    v = int(amp * 2147483647 * math.sin(2 * math.pi * 1000 * i / rate))
    buf += struct.pack('<ii', v, v)
w.writeframes(bytes(buf))
w.close()
PY

# --- 3. 播放 + 采集（同时） --------------------------------------------------
"$TINYPLAY" "$TONE" -D $CARD -d 0 >/tmp/audio_dl_play.log 2>&1 &
PLAY_PID=$!
sleep 0.4
[ -d /proc/$PLAY_PID ] || fail "playback exited early: $(cat /tmp/audio_dl_play.log 2>/dev/null)"

"$TINYCAP" "$CAP" -D $CARD -d 0 -c $CH -r $RATE -b $BITS -T $CAP_SEC >/tmp/audio_dl_cap.log 2>&1 &
CAP_PID=$!
sleep 0.3

# --- 4. codec 切到数字回环 ---------------------------------------------------
# MODE_MP1/MP6=0 使能 Serial Output 0/1（驱动 reg_init 也会做，这里兜底），
# SOUT_CONTROL0=0xFC 使能 TDM0/1，SOUT_SOURCE_0_1=0x98 选择 Serial Input。
"$I2CTRANSFER" -y -f $I2C_BUS w3@$CODEC_ADDR 0x00 0x39 0x00 >/dev/null 2>&1
"$I2CTRANSFER" -y -f $I2C_BUS w3@$CODEC_ADDR 0x00 0x3e 0x00 >/dev/null 2>&1
"$I2CTRANSFER" -y -f $I2C_BUS w3@$CODEC_ADDR 0x00 0x34 0xfc >/dev/null 2>&1
"$I2CTRANSFER" -y -f $I2C_BUS w3@$CODEC_ADDR 0x00 $SOUT_SRC_REG $SOUT_SRC_LOOPBACK >/dev/null 2>&1 || \
    fail "set SOUT_SOURCE_0_1=0x98 failed"

wait $CAP_PID 2>/dev/null
CAP_RC=$?
CAP_PID=""
kill $PLAY_PID 2>/dev/null
PLAY_PID=""
[ -f "$CAP" ] || fail "capture file missing"
[ $CAP_RC -eq 0 ] || echo "WARN: tinycap rc=$CAP_RC"

# --- 5. 1kHz 判据 ------------------------------------------------------------
ANALYZE_OUT=$(python3 - "$CAP" "$RATE" <<'PY'
import wave, struct, math, sys

path, rate = sys.argv[1], int(sys.argv[2])
try:
    w = wave.open(path, 'rb')
except Exception as e:
    print("ERR open: %s" % e)
    sys.exit(2)

n, ch, sw = w.getnframes(), w.getnchannels(), w.getsampwidth()
if n <= 0 or sw != 4:
    print("ERR frames=%d sw=%d" % (n, sw))
    sys.exit(2)
data = w.readframes(n)
w.close()
s = struct.unpack('<%di' % (len(data) // 4), data)
x = s[0::ch]
if len(x) < rate:
    print("ERR capture too short: %d frames" % len(x))
    sys.exit(2)

# 取播放稳定后的 1s 窗口
start = rate // 2
seg = x[start:start + rate]

def goertzel(sig, f):
    N = len(sig)
    k = int(0.5 + N * f / float(rate))
    w0 = 2 * math.pi * k / N
    c = 2 * math.cos(w0)
    s1 = s2 = 0.0
    for v in sig:
        s0 = v + c * s1 - s2
        s2 = s1
        s1 = s0
    return math.sqrt(s1 * s1 + s2 * s2 - c * s1 * s2) / N

m1k = goertzel(seg, 1000)
m900 = goertzel(seg, 900)
m1100 = goertzel(seg, 1100)
rms = math.sqrt(sum(v * v for v in seg) / len(seg))
peak = max(abs(v) for v in seg)
print("frames=%d rms=%.0f peak=%d m1k=%.0f m900=%.0f m1100=%.0f"
      % (n, rms, peak, m1k, m900, m1100))
ok = (peak > 50000000) and (m1k > 0.15 * rms) and (m1k > 5 * max(m900, m1100))
sys.exit(0 if ok else 1)
PY
)
ANALYZE_RC=$?
echo "$ANALYZE_OUT"

cleanup
trap - INT TERM

if [ $ANALYZE_RC -eq 0 ]; then
    echo "OK"
    exit 0
fi
echo "FAIL"
exit 1
