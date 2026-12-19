#!/usr/bin/env python3
"""生产流程关键分支自测（不需要真板子）。

覆盖压测中踩过的坑：
1. 就绪判据不能把 u-boot 的 sophon# 当成 Linux 已启动
2. 按 MAC 从 ARP 表反查板子 IP
3. SSH 连不上时自动切换到「扫出来的 IP」
4. 接口测试 start 返回 409 时错误信息带上响应体
5. TFTP 能正确提供 oem.bin 和 <包>/boot.scr，停止后能重建
6. OEM 二进制布局

在盒子 10.80.40.68 上运行：
    python3 /tmp/selftest_production.py
"""
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, "/data/product_test")
from backend.services.production import flow_manager as fm
from backend.services.production.oem_bin import build_oem_bin, parse_oem_bin
from backend.services.production.tftp_server import TFTPServer

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


# 1. 就绪判据
rx = re.compile(fm.load_config()["boot"]["ready_regex"])
check("ready_regex: u-boot sophon# 不算启动", not rx.search("sophon#"), rx.pattern)
check("ready_regex: Linux login 算启动", bool(rx.search("sophon login:")), rx.pattern)

# 2. MAC 归一化
check("mac normalize", fm.FlowManager._mac_colon("E0A5099A003D") == "e0:a5:09:9a:00:3d")

# 3. 按 MAC 反查 IP
orig_run = fm.subprocess.run if hasattr(fm, "subprocess") else None
import subprocess as _sp
orig = _sp.run


def fake_run(args, **kw):
    if args[:2] == ["ip", "neigh"]:
        return SimpleNamespace(stdout="10.80.40.53 dev eth0 lladdr e0:a5:09:9a:00:3d REACHABLE\n",
                               returncode=0, stderr="")
    return SimpleNamespace(stdout="", returncode=0, stderr="")


_sp.run = fake_run
try:
    dummy = object.__new__(fm.FlowManager)          # 不跑 __init__（会清理会话/DB）
    ip = fm.FlowManager._discover_ip_by_mac(dummy, "E0A5099A003D")
finally:
    _sp.run = orig
check("discover_ip_by_mac", ip == "10.80.40.53", ip)

# 4. booting 阶段：SSH 失败 -> 按 MAC 找到新 IP -> 成功
class DummyMcu:
    lines = []
    def __init__(self, *a, **k): pass
    def start(self): pass
    def stop(self): pass


flow = {"flow_id": "selftest", "params": {"device_ip": "192.168.150.1",
                                          "mac0": "E0A5099A003D"},
        "cfg": fm.load_config(), "logs": [], "steps": [], "step": "booting",
        "status": "running", "abort": __import__("threading").Event()}
calls = {"n": 0}


def fake_ssh(self, ip, cmd):
    calls["n"] += 1
    if calls["n"] <= 2:
        return "[ssh 失败] timeout"
    return "SophonSDK(CV84X6) 2.4"


orig_wait = fm.wait_ready
orig_mcu = fm.McuRecorder
orig_ssh = fm.FlowManager._ssh_cmd
orig_disc = fm.FlowManager._discover_ip_by_mac
orig_should = fm.FlowManager._should_stop
try:
    fm.wait_ready = lambda *a, **k: (True, "sophon login:")
    fm.McuRecorder = DummyMcu
    fm.FlowManager._ssh_cmd = fake_ssh
    fm.FlowManager._discover_ip_by_mac = lambda self, mac: "10.80.40.53"
    fm.FlowManager._should_stop = lambda self, f: False
    ok = fm.FlowManager._booting(dummy, flow, flow["cfg"])
finally:
    fm.wait_ready = orig_wait
    fm.McuRecorder = orig_mcu
    fm.FlowManager._ssh_cmd = orig_ssh
    fm.FlowManager._discover_ip_by_mac = orig_disc
    fm.FlowManager._should_stop = orig_should
check("booting 按 MAC 切换 IP 后成功", ok and flow["params"]["device_ip"] == "10.80.40.53",
      flow["params"]["device_ip"])

# 5. 接口测试 start 409：错误里要带响应体
class FakeResp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body or {}
        self.text = text
    def json(self): return self._body
    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeClient:
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def post(self, url, json=None, timeout=None):
        if url.endswith("/tests"):
            return FakeResp(200, {"test_id": "selftest-1"})
        return FakeResp(409, text='{"detail":"设备正在测试中"}')
    def get(self, url, timeout=None):
        return FakeResp(200, {"status": "failed"})


flow2 = {"flow_id": "selftest2", "test_id": "", "params": {"device_ip": "10.80.40.53",
          "test_type": "sm13_interface_test", "product": "SM13", "test_timeout": 10},
         "cfg": fm.load_config(), "logs": [], "steps": [], "step": "testing",
         "status": "running", "abort": __import__("threading").Event()}
orig_client = fm.httpx.Client
try:
    fm.httpx.Client = FakeClient
    ok2 = fm.FlowManager._testing(dummy, flow2, flow2["cfg"])
finally:
    fm.httpx.Client = orig_client
check("testing 409 带响应体", (not ok2) and "设备正在测试中" in (flow2.get("error") or ""),
      (flow2.get("error") or "")[:60])

# 6. TFTP 提供 oem.bin 与 <包>/boot.scr，stop/start 可重建
root = Path(tempfile.mkdtemp())
pkg = root / "pkg"; pkg.mkdir()
(pkg / "boot.scr").write_bytes(b"S" * 972)
sess = root / "sess"; sess.mkdir()
(sess / "oem.bin").write_bytes(b"O" * 512)   # 与流程一致：oem.bin 放会话根目录
os.symlink(pkg, sess / "pkg")


def fetch(port, name):
    import socket
    import struct
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(3)
    try:
        s.sendto(struct.pack(">H", 1) + name.encode() + b"\x00octet\x00blksize\x001468\x00",
                 ("127.0.0.1", port))
        pkt, addr = s.recvfrom(4096)
        if struct.unpack(">H", pkt[:2])[0] != 6:
            return -1
        s.sendto(struct.pack(">HH", 4, 0), addr)
        total = 0
        while True:
            pkt, addr = s.recvfrom(4096)
            op, blk = struct.unpack(">HH", pkt[:4])
            if op != 3:
                continue
            total += len(pkt) - 4
            s.sendto(struct.pack(">HH", 4, blk), addr)
            if len(pkt) - 4 < 1468:
                return total
    except Exception:
        return -1
    finally:
        s.close()


srv = TFTPServer(root=sess, bind="127.0.0.1", port=6980)
srv.set_extra_root(pkg); assert srv.start()
time.sleep(0.2)
n1 = fetch(6980, "pkg/boot.scr")
n2 = fetch(6980, "oem.bin")
srv.stop()
ok3 = srv.start(); time.sleep(0.2)
n3 = fetch(6980, "pkg/boot.scr") if ok3 else -1
srv.stop()
check("TFTP 服务 boot.scr/oem.bin + 重启可重建", (n1 == 972 and n2 == 512 and n3 == 972),
      f"{n1}/{n2}/{n3}")

# 7. OEM 二进制布局
fields = {"SN": "SOAKSM13202612180001", "DEVICE_SN": "SOAKSM13202612180001",
          "MAC0": "E0A5099A0001", "MAC1": "000000000000", "PRODUCT_TYPE": "0x16",
          "MODULE_TYPE": "S64-N3-83-10", "VENDER": "SOPHGO",
          "DTS_TYPE": "cv84x6_sm13f1_8G", "HW_VERSION": "V1.0", "PRODUCT": "SM13", "CHIP": "CV84X6"}
blob = build_oem_bin(fields)
back = parse_oem_bin(blob)
check("OEM bin 512B 布局", len(blob) == 512 and back["MAC0"] == "e0a5099a0001"
      and back["DTS_TYPE"] == "cv84x6_sm13f1_8G" and blob[0xF0:0x110] == b"\x00" * 32)

# 汇总
failed = [r for r in RESULTS if not r[1]]
print("\n==== SELFTEST:", "ALL PASS" if not failed else f"{len(failed)} FAILED", "====")
sys.exit(0 if not failed else 1)
