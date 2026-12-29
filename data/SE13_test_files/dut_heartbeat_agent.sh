#!/bin/bash
# DUT 心跳 agent 的 shell /dev/udp 回退版本（DUT 无 python3 时由平台启动）。
# 读 SD config.txt 的 serverip/routeip，每 200ms 向平台 UDP 端口发一包。

PORT=18090
TEST_ID=""
TASK_ID=""
LINE="SM13"
DEVICE_SN=""
TOKEN=""
INTERVAL_MS=200
SERVER=""
while [ $# -gt 0 ]; do
    case "$1" in
        --port) PORT="$2"; shift 2 ;;
        --test-id) TEST_ID="$2"; shift 2 ;;
        --task-id) TASK_ID="$2"; shift 2 ;;
        --line) LINE="$2"; shift 2 ;;
        --device-sn) DEVICE_SN="$2"; shift 2 ;;
        --token) TOKEN="$2"; shift 2 ;;
        --interval-ms) INTERVAL_MS="$2"; shift 2 ;;
        --server) SERVER="$2"; shift 2 ;;
        *) shift ;;
    esac
done

cfg_value() {
    key="$1"
    for f in /mnt/sd/config.txt /media/sd/config.txt /media/*/config.txt \
             /run/media/*/*/config.txt /boot/config.txt; do
        [ -f "$f" ] || continue
        v=$(tr -d '\r' < "$f" | awk -F= -v k="$key" 'tolower($1)==tolower(k){gsub(/[ \t]/,"",$2);print $2;exit}')
        if [ -n "$v" ]; then echo "$v"; return 0; fi
    done
    return 1
}

SERVER_IP="$(cfg_value serverip 2>/dev/null || true)"
[ -z "$SERVER_IP" ] && SERVER_IP="$(cfg_value server_ip 2>/dev/null || true)"
[ -z "$SERVER_IP" ] && SERVER_IP="$(cfg_value routeip 2>/dev/null || true)"
[ -z "$SERVER_IP" ] && SERVER_IP="$SERVER"
if [ -z "$SERVER_IP" ]; then
    echo "dut_heartbeat_agent.sh: 未找到 serverip/routeip，退出" >&2
    exit 2
fi
if [ -z "$TEST_ID" ]; then
    echo "dut_heartbeat_agent.sh: 缺少 --test-id，退出" >&2
    exit 2
fi
if [ -z "$DEVICE_SN" ]; then
    DEVICE_SN="$(grep -a -m1 '^DEVICE_SN=' /factory/OEMconfig.ini 2>/dev/null | cut -d= -f2 | tr -d ' \r')"
fi
[ -z "$DEVICE_SN" ] && DEVICE_SN="$(fw_printenv -n serial_number 2>/dev/null)"
if [ -z "$DEVICE_SN" ]; then
    echo "dut_heartbeat_agent.sh: 无法读取 DEVICE_SN，退出" >&2
    exit 3
fi
BOOT_ID="$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)"
BOARD_UID="$(cat /sys/class/socinfo/soc_uid 2>/dev/null || cat /proc/device-tree/serial-number 2>/dev/null | tr -d '\0' || cat /sys/block/mmcblk0/device/cid 2>/dev/null)"
MAC="$(cat /sys/class/net/eth0/address 2>/dev/null | tr 'a-f' 'A-F')"
SLEEP_S=$(awk -v ms="$INTERVAL_MS" 'BEGIN{printf "%.3f", (ms>0?ms:200)/1000}')

# 用文件描述符打开 UDP 目标（busybox/bash 支持 /dev/udp；bash shebang 已保证）
SEQ=0
while true; do
    TS=$(date +%s 2>/dev/null || echo 0)
    PKT=$(printf '{"magic":"PT_HB1","test_id":"%s","task_id":"%s","line":"%s","device_sn":"%s","boot_id":"%s","board_uid":"%s","mac":"%s","seq":%s,"ts":%s,"token":"%s"}' \
        "$TEST_ID" "$TASK_ID" "$LINE" "$DEVICE_SN" "$BOOT_ID" "$BOARD_UID" "$MAC" "$SEQ" "$TS" "$TOKEN")
    printf '%s' "$PKT" > "/dev/udp/$SERVER_IP/$PORT" 2>/dev/null || true
    SEQ=$((SEQ + 1))
    sleep "$SLEEP_S"
done
