#!/bin/sh
# SM13 PCIE 回环测试（live LTSSM，直接读写 PCIe 控制器寄存器）
#
# 移植自 pc-screen-agent/prod_test/test_pcie_loopback_ubuntu.sh。
# 不再依赖 ATF 写入 RTC SRAM 0x05207FFC 的结果字，也不需要特定 fip 版本。
#
# 用法:
#   sh test_pcie_loopback.sh                 # 外部短接，按 ss_mode 自动选端口
#   sh test_pcie_loopback.sh internal        # PHY 内部 TX->RX 回环（无需工装）
#   sh test_pcie_loopback.sh external "0 2"  # 显式指定控制器
#
# 端口自动选择（ss_mode）:
#   1 = 2 x x4  -> ctrl0(PCIE0) + ctrl2(PCIE2)
#   2 = 4 x x2  -> ctrl0(PCIE0) + ctrl1(PCIE1)
#   3 = x8_0 x2 + x2_0 x2 -> ctrl0 + ctrl1
#
# 判据: 选中的控制器都必须已初始化并训练到 L0；SKIP 或 FAIL 均判失败。
#
# 寄存器:
#   SII  = 0x21300000 + ctrl*0x4000 + 0x2000
#   DBI  = 0x20000000 + ctrl*0x400000
#   intf = 0x21300000 + ctrl*0x4000
#   SII+0x58 bit0   LTSSM enable（0=disable，1=enable，重新训练靠 0->1）
#   SII+0xB4 [4:0]  LTSSM state，0x11 = L0（链路训练完成）
#   SII+0xB0        lane status
#   DBI+0x80        低16位 Link Control，高16位 Link Status
#                   Link Status: [3:0] speed code (1=2.5G,2=5G,3=8G,4=16G)
#                                [9:4] negotiated width
#   0x21390240      PHY ASYNC_PWRCH_ACK_REG0，TX->RX loopback 使能:
#                     bit16=ctrl0(X8_0) bit17=ctrl2(X4_0)
#                     bit18=ctrl1(X2_0) bit19=ctrl3(X2_1)
#
# 注意: 未初始化的控制器读 SII 会挂死 AXI，所以先检查 intf+0x60 的 reset 位
#       （bits[1:0]==0x3），不满足直接 SKIP（本用例 SKIP 记为失败）。

if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

MODE=${1:-external}
PORTS=${2:-auto}
case "$MODE" in
    external|internal) ;;
    *) echo "usage: $0 [external|internal] [ctrl list|auto]"; echo FAIL; exit 2 ;;
esac

if ! command -v busybox >/dev/null 2>&1; then
    echo "FAIL: busybox not found (busybox devmem required)"
    echo FAIL
    exit 1
fi

PHY_ACK=0x21390240
L0=17            # 0x11
POLL=50          # 50 x 10ms = 500ms

dm() { busybox devmem "$@"; }
a()  { printf '0x%x' "$1"; }
rd() { dm "$(a "$1")" 32; }
wr() { dm "$(a "$1")" 32 "$2" >/dev/null; }

speed_name() {
    case "$1" in
        1) echo "2.5GT/s(Gen1)" ;;
        2) echo "5GT/s(Gen2)" ;;
        3) echo "8GT/s(Gen3)" ;;
        4) echo "16GT/s(Gen4)" ;;
        *) echo "code$1" ;;
    esac
}

ctrl_name() {
    case "$1" in
        0) echo "PCIE0(ctrl0)" ;;
        1) echo "PCIE1(ctrl1)" ;;
        2) echo "PCIE2(ctrl2)" ;;
        3) echo "PCIE3(ctrl3)" ;;
        *) echo "ctrl$1" ;;
    esac
}

ctrl_lbit() {
    case "$1" in
        0) echo 16 ;;
        1) echo 18 ;;
        2) echo 17 ;;
        3) echo 19 ;;
        *) echo 16 ;;
    esac
}

sii_ssmode=$(( $(rd 0x213901c0) ))
ssmode=$(( sii_ssmode & 0x7 ))
if [ "$PORTS" = auto ]; then
    case "$ssmode" in
        1) PORTS="0 2" ;;   # 2 x x4：PCIE0(ctrl0) + PCIE2(ctrl2)
        2) PORTS="0 1" ;;   # 4 x x2：PCIE0 + PCIE1
        3) PORTS="0 1" ;;   # x8_0 x2 + x2_0 x2
        *) PORTS="0 1" ;;
    esac
fi
ctrls="$PORTS"

echo "=== PCIE Loopback Test ($MODE) ==="
echo "SS_MODE_REG0=0x$(printf %x $sii_ssmode) -> ss_mode=$ssmode, test ctrls: $ctrls"

pass=0
total=0
skipped=0

for c in $ctrls; do
    intf=$(( 0x21300000 + c * 0x4000 ))
    rst=$(( $(rd $(( intf + 0x60 ))) ))
    total=$(( total + 1 ))

    if [ $(( rst & 3 )) -ne 3 ]; then
        echo "$(ctrl_name $c): SKIP (controller not initialized, reset=0x$(printf %x $rst))"
        skipped=$(( skipped + 1 ))
        continue
    fi

    sii=$(( intf + 0x2000 ))
    dbi=$(( 0x20000000 + c * 0x400000 ))
    lbit=$(ctrl_lbit $c)

    # 选择外部短接 / PHY 内部回环
    ack=$(( $(rd $PHY_ACK) ))
    if [ "$MODE" = internal ]; then
        ack_new=$(( ack | (1 << lbit) ))
    else
        ack_new=$(( ack & ~(0xf << 16) ))
    fi
    wr $PHY_ACK $ack_new

    # 重新训练: SII+0x58 bit0 0 -> 1
    en=$(( $(rd $(( sii + 0x58 ))) ))
    wr $(( sii + 0x58 )) $(( en & ~1 )); sleep 0.2
    wr $(( sii + 0x58 )) $(( en | 1 ))

    # 轮询 LTSSM 到 L0
    i=0
    ok=0
    v=$(( $(rd $(( sii + 0xB4 ))) ))
    while [ $i -lt $POLL ]; do
        v=$(( $(rd $(( sii + 0xB4 ))) ))
        if [ $(( v & 0x1f )) -eq $L0 ]; then ok=1; break; fi
        i=$(( i + 1 )); sleep 0.01
    done

    ls=$(( $(rd $(( dbi + 0x80 ))) ))
    st=$(( (ls >> 16) & 0xffff ))
    sp=$(( st & 0xf ))
    wd=$(( (st >> 4) & 0x3f ))
    lane=$(rd $(( sii + 0xB0 )))

    if [ $ok -eq 1 ]; then
        echo "$(ctrl_name $c): PASS  LTSSM=0x$(printf %x $v) L0  train=$(( i * 10 ))ms  $(speed_name $sp) x$wd  lane=$lane"
        pass=$(( pass + 1 ))
    else
        echo "$(ctrl_name $c): FAIL  LTSSM=0x$(printf %x $v)  $(speed_name $sp) x$wd  lane=$lane"
    fi
done

# 恢复外部短接状态并重新训练，避免把 PHY 留在内部 loopback
ack=$(( $(rd $PHY_ACK) ))
wr $PHY_ACK $(( ack & ~(0xf << 16) ))
for c in $ctrls; do
    intf=$(( 0x21300000 + c * 0x4000 ))
    rst=$(( $(rd $(( intf + 0x60 ))) ))
    [ $(( rst & 3 )) -ne 3 ] && continue
    sii=$(( intf + 0x2000 ))
    en=$(( $(rd $(( sii + 0x58 ))) ))
    wr $(( sii + 0x58 )) $(( en & ~1 )); sleep 0.05
    wr $(( sii + 0x58 )) $(( en | 1 ))
done

echo "=== 结果: $pass/$total PASS, $skipped SKIP ==="
if [ $pass -eq $total ] && [ $total -gt 0 ]; then
    echo OK
    exit 0
fi
echo FAIL
exit 1
