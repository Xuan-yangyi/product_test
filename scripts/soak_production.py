#!/usr/bin/env python3
"""生产测试稳定性压测：循环「回到 u-boot → 起生产流 → 记录」并输出报告。

用法（在盒子 10.80.40.68 上运行）：
    python3 soak_production.py --hours 6 [--max-cycles 60] [--cycle-limit 1]

产物：
    <out>/results.jsonl      每轮一行
    <out>/cycle_<n>.log      每轮流程日志
    <out>/report.md          汇总报告
"""
import argparse
import json
import os
import sys
import time
import threading
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import serial

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.engine.ssh_client import SSHClient

API = "http://127.0.0.1:8099/api/v1"
PORTS = ["/dev/ttyUSB0", "/dev/ttyUSB1"]
BAUD = 115200
DEVICE_IP = "192.168.150.1"       # 系统 IP（SSH/接口测试，eth1 固定）
UBOOT_IP = "192.168.150.1"        # u-boot ipaddr（eth1，与产线一致）
ETHACT = "ethernet@290e0000"
SOAK_BATCH = "SOAK-20261218"

FLOW_BODY = {
    "line": "SM13", "product_type": "0x16", "module_type": "S64-N3-83-10",
    "dts_type": "cv84x6_sm13f1_8G", "restore_dts": "cv84x6_sm13v1_32G",
    "product": "SM13", "chip": "CV84X6", "hw_version": "V1.0",
    "device_ip": DEVICE_IP, "uboot_ip": UBOOT_IP, "ethact": ETHACT, "firmware": "tftp",
    "test_type": "sm13_interface_test", "profile": "SM13 S64-N3-83-10",
    "test_timeout": 1800,
}


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str, out: Path) -> None:
    line = f"[{now()}] {msg}"
    print(line, flush=True)
    with open(out / "runner.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def _read_until(ser, pattern: str, timeout: float, poke: bool = False) -> str:
    buf = ""
    end = time.time() + timeout
    while time.time() < end:
        if poke:
            try:
                ser.write(b"\r")
            except Exception:
                pass
        d = ser.read(4096)
        if d:
            buf += d.decode("utf-8", "replace")
            if pattern in buf:
                break
    return buf


def find_uboot_port() -> str:
    """并发探测两个串口：返回第一个回 `U-Boot 20xx.xx` 的端口。"""
    # 先 Ctrl-C：上一轮异常中止可能把板子留在 tftp 重试/脚本里，不回敲就永远等不到提示符
    for p in PORTS:
        try:
            s = serial.Serial(p, BAUD, timeout=0.2)
            s.write(b"\x03" * 6)
            time.sleep(0.3)
            s.close()
        except Exception:
            pass
    found = {}

    def probe(port):
        try:
            s = serial.Serial(port, BAUD, timeout=0.2)
            time.sleep(0.15)
            s.reset_input_buffer()
            s.write(b"version\r")
            txt = _read_until(s, "U-Boot", 4)
            s.close()
            if "U-Boot" in txt:
                found[port] = True
        except Exception:
            pass

    threads = [threading.Thread(target=probe, args=(p,), daemon=True) for p in PORTS]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return next(iter(found), "")


def enter_uboot(out: Path) -> str:
    """确保板子停在 u-boot；返回 SOC 串口路径（找不到返回空）。"""
    port = find_uboot_port()
    if port:
        log(f"板子已在 u-boot（{port}）", out)
        return port

    log("板子不在 u-boot，尝试重启并抢停…", out)
    c = SSHClient()
    if c.connect(DEVICE_IP, user="linaro", password="linaro", timeout=8):
        try:
            c.exec_cmd("echo linaro | sudo -S reboot", timeout=8)
        except Exception:
            pass
        c.close()

    # 两个口都持续回敲 Ctrl-C，抢 autoboot
    stop = threading.Event()
    def spam(p):
        try:
            s = serial.Serial(p, BAUD, timeout=0.2)
            while not stop.is_set():
                s.write(b"\x03")
                time.sleep(0.05)
            s.close()
        except Exception:
            pass
    threads = [threading.Thread(target=spam, args=(p,), daemon=True) for p in PORTS]
    for t in threads:
        t.start()
    time.sleep(35)
    stop.set()
    time.sleep(0.5)

    port = find_uboot_port()
    log(f"重启后 u-boot 端口: {port or '未找到'}", out)
    return port


def get_pair() -> tuple:
    with httpx.Client(timeout=15) as c:
        sn = c.get(f"{API}/oem/pool/sn",
                   params={"line": "SM13", "batch": SOAK_BATCH, "status": "unused",
                           "page_size": 1}).json()
        mac = c.get(f"{API}/oem/pool/mac",
                    params={"line": "SM13", "batch": SOAK_BATCH, "status": "unused",
                            "page_size": 1}).json()
    if not sn.get("items") or not mac.get("items"):
        return None, None
    return sn["items"][0], mac["items"][0]


def wait_flow(flow_id: str, out: Path, cycle: int, timeout: float) -> dict:
    end = time.time() + timeout
    last_step = ""
    with httpx.Client(timeout=10) as c:
        while time.time() < end:
            try:
                d = c.get(f"{API}/production/flow/{flow_id}").json()
            except Exception:
                time.sleep(5)
                continue
            if d.get("step") != last_step:
                last_step = d.get("step")
                log(f"  step -> {last_step}", out)
            if d.get("status") != "running":
                with open(out / f"cycle_{cycle}.log", "w", encoding="utf-8") as f:
                    f.write("\n".join(d.get("logs") or []))
                return d
            time.sleep(5)
    try:
        with httpx.Client(timeout=10) as c:
            c.post(f"{API}/production/flow/{flow_id}/abort")
    except Exception:
        pass
    return {"status": "timeout", "step": last_step, "error": "压测等待超时", "logs": []}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=6.0)
    ap.add_argument("--max-cycles", type=int, default=60)
    ap.add_argument("--cycle-limit", type=int, default=0, help="只跑 N 轮（pilot 用）")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = Path(args.out or f"/data/product_test/log/soak-{stamp}")
    out.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + args.hours * 3600
    log(f"压测开始：{args.hours}h，输出 {out}", out)

    results = []
    cycle = 0
    while time.time() < deadline and cycle < args.max_cycles:
        if args.cycle_limit and cycle >= args.cycle_limit:
            break
        cycle += 1
        log(f"===== 第 {cycle} 轮 =====", out)
        port = enter_uboot(out)
        if not port:
            rec = {"cycle": cycle, "at": now(), "flow_id": "", "sn": "", "mac": "",
                   "status": "prep_failed", "step": "enter_uboot",
                   "error": "无法进入 u-boot（串口无提示符）", "seconds": 0}
            results.append(rec)
            with open(out / "results.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            log("进入 u-boot 失败，本轮记失败", out)
            if len(results) >= 3 and all(r["status"] == "prep_failed" for r in results[-3:]):
                log("连续 3 轮无法进入 u-boot，暂停压测", out)
                break
            time.sleep(20)   # 给板子/操作员一点恢复时间
            continue

        sn, mac = get_pair()
        if not sn or not mac:
            log("SOAK 号池耗尽，停止压测", out)
            break
        log(f"用号 SN={sn['sn0']} MAC={mac['mac0']}", out)

        body = dict(FLOW_BODY, sn_id=sn["id"], mac_id=mac["id"])
        t0 = time.time()
        try:
            with httpx.Client(timeout=20) as c:
                r = c.post(f"{API}/production/flow", json=body)
                r.raise_for_status()
                flow_id = r.json()["data"]["flow_id"]
            log(f"flow_id={flow_id}", out)
            d = wait_flow(flow_id, out, cycle, 1500)
        except Exception as e:
            d = {"status": "start_failed", "step": "", "error": str(e), "logs": []}

        rec = {
            "cycle": cycle, "at": now(),
            "flow_id": d.get("flow_id", ""), "sn": sn["sn0"], "mac": mac["mac0"],
            "status": d.get("status"), "step": d.get("step"),
            "error": (d.get("error") or "")[:500],
            "seconds": round(time.time() - t0, 1),
        }
        results.append(rec)
        with open(out / "results.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log(f"本轮结果: {rec['status']} step={rec['step']} {rec['seconds']}s", out)

    # 汇总报告
    ok = [r for r in results if r.get("status") == "done"]
    fail = [r for r in results if r.get("status") != "done"]
    secs = [r["seconds"] for r in ok if r.get("seconds")]
    lines = [
        "# SM13 生产流稳定性压测报告", "",
        f"- 开始：{stamp}", f"- 轮数：{len(results)}（成功 {len(ok)} / 失败 {len(fail)}）",
        f"- 成功率：{(len(ok) / len(results) * 100) if results else 0:.1f}%",
    ]
    if secs:
        lines += [f"- 单轮耗时：min {min(secs):.0f}s / avg {sum(secs)/len(secs):.0f}s / max {max(secs):.0f}s"]
    lines += ["", "## 逐轮结果", "", "| 轮次 | SN | 状态 | 阶段 | 耗时(s) | 错误 |",
              "|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['cycle']} | {r.get('sn','-')} | {r.get('status')} | "
                     f"{r.get('step','-')} | {r.get('seconds','-')} | {r.get('error','')} |")
    if fail:
        lines += ["", "## 失败汇总", ""]
        for r in fail:
            lines.append(f"- 第 {r['cycle']} 轮：{r.get('status')} / {r.get('step')} / {r.get('error')}")
    lines += ["", "## 说明", "",
              f"- 测试类型 `{FLOW_BODY['test_type']}`，配置模板 `{FLOW_BODY['profile']}`。",
              f"- 号源批次 `{SOAK_BATCH}`。具体用例及执行结果见逐轮日志。"]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    log(f"压测结束，报告：{out / 'report.md'}", out)


if __name__ == "__main__":
    main()
