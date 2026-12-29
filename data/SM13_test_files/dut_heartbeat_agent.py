#!/usr/bin/env python3
"""DUT 心跳 agent：从 SD config.txt 读 serverip，每 200ms 发 UDP JSON。

由平台通过 SSH 以 nohup/setsid 启动，SSH 断开不退出；PASS 后继续发送，
随断电消失。读不到 serverip 或 DEVICE_SN 时记录原因并退出（平台回退 TCP
22 快速探测判断离线）。
"""
import argparse
import glob
import json
import os
import re
import socket
import subprocess
import sys
import time

MAGIC = "PT_HB1"
CONFIG_PATHS = [
    "/mnt/sd/config.txt",
    "/media/sd/config.txt",
    "/media/*/config.txt",
    "/run/media/*/*/config.txt",
    "/boot/config.txt",
]


def find_config_files():
    out = []
    for pat in CONFIG_PATHS:
        for p in sorted(glob.glob(pat)):
            if os.path.isfile(p) and p not in out:
                out.append(p)
    return out


def parse_config_file(path):
    values = {}
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip().replace("\r", "")
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                values[k.strip().lower()] = v.strip()
    except Exception:
        return {}
    return values


def read_server_ip(cfg_files=None, cli_server=""):
    """优先 SD config.txt 的 serverip（server_ip 兼容），其次 routeip。"""
    for p in (cfg_files if cfg_files is not None else find_config_files()):
        vals = parse_config_file(p)
        for key in ("serverip", "server_ip", "routeip"):
            ip = str(vals.get(key) or "").strip()
            if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
                return ip, key
    ip = str(cli_server or "").strip()
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
        return ip, "cli"
    return "", ""


def _cmd_out(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def read_device_sn(provided=""):
    sn = str(provided or "").strip()
    if sn:
        return sn
    try:
        with open("/factory/OEMconfig.ini", "r", encoding="utf-8",
                  errors="ignore") as f:
            for line in f:
                if line.strip().startswith("DEVICE_SN="):
                    val = line.split("=", 1)[1].strip()
                    if val:
                        return val
    except Exception:
        pass
    for cmd in (["fw_printenv", "-n", "serial_number"],
                ["fw_printenv", "serial_number"]):
        out = _cmd_out(cmd)
        if out and "=" in out:
            out = out.split("=", 1)[1].strip()
        if out:
            return out
    for p in ("/proc/device-tree/serial-number",
              "/sys/firmware/devicetree/base/serial-number"):
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                val = f.read().strip("\x00 \n\t")
                if val:
                    return val
        except Exception:
            pass
    return ""


def read_boot_id(provided=""):
    if provided:
        return provided
    try:
        with open("/proc/sys/kernel/random/boot_id", "r") as f:
            return f.read().strip()
    except Exception:
        return ""


def read_board_uid():
    for p in ("/sys/class/socinfo/soc_uid", "/proc/device-tree/serial-number",
              "/sys/firmware/devicetree/base/serial-number",
              "/sys/block/mmcblk0/device/cid",
              "/sys/block/mmcblk1/device/cid"):
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                val = f.read().strip("\x00 \n\t")
                if val:
                    return val
        except Exception:
            continue
    return ""


def read_mac():
    for p in ("/sys/class/net/eth0/address", "/sys/class/net/eth1/address"):
        try:
            with open(p, "r") as f:
                val = f.read().strip().upper()
                if val:
                    return val
        except Exception:
            continue
    return ""


def build_packet(args, seq, server_ip="", server_key=""):
    return {
        "magic": MAGIC,
        "test_id": args.test_id,
        "task_id": args.task_id,
        "line": args.line,
        "device_sn": read_device_sn(args.device_sn),
        "boot_id": read_boot_id(args.boot_id),
        "board_uid": read_board_uid(),
        "mac": read_mac(),
        "seq": seq,
        "ts": time.time(),
        "token": args.token,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="DUT UDP heartbeat agent")
    ap.add_argument("--port", type=int, default=18090)
    ap.add_argument("--test-id", default="")
    ap.add_argument("--task-id", default="")
    ap.add_argument("--line", default="SM13")
    ap.add_argument("--device-sn", default="")
    ap.add_argument("--boot-id", default="")
    ap.add_argument("--token", default="")
    ap.add_argument("--server", default="")
    ap.add_argument("--interval-ms", type=int, default=200)
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args(argv)

    server_ip, server_key = read_server_ip(cli_server=args.server)
    if not server_ip:
        sys.stderr.write("dut_heartbeat_agent: 未找到 serverip/routeip，退出\n")
        return 2
    if not args.test_id:
        sys.stderr.write("dut_heartbeat_agent: 缺少 --test-id，退出\n")
        return 2
    dev_sn = read_device_sn(args.device_sn)
    if not dev_sn:
        sys.stderr.write("dut_heartbeat_agent: 无法读取 DEVICE_SN，退出\n")
        return 3

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except Exception as e:
        sys.stderr.write(f"dut_heartbeat_agent: socket 失败: {e}\n")
        return 4
    interval = max(0.05, float(args.interval_ms or 200) / 1000.0)
    seq = 0
    while True:
        pkt = build_packet(args, seq, server_ip, server_key)
        try:
            sock.sendto(json.dumps(pkt, separators=(",", ":")).encode("utf-8"),
                        (server_ip, int(args.port)))
        except Exception as e:
            sys.stderr.write(f"dut_heartbeat_agent: send 失败: {e}\n")
        seq += 1
        if args.once:
            break
        time.sleep(interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
