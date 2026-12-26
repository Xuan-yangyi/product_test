#!/usr/bin/env python3
"""SE13 / SM13 接口测试反复跑批工具（真实使用场景回归）。

每轮流程（可配置）：
  1) （可选）清 OEM 测试标志 INTERFACE_FLAG/AGING_FLAG —— 模拟“新板/上次测试中断”
  2) POST /api/v1/tests 创建接口测试
  3) POST /api/v1/tests/{id}/start 启动
  4) 轮询直到终态（completed/failed/stopped/interrupted）
  5) 记录 DB/API 证据：steps、skip、stop_reason、leases
  6) 等站点租约释放后进入下一轮

示例（在 SE9 上运行，平台 API 在 127.0.0.1:8099）：

    # SE13 连跑 10 轮，稳定子集，每轮前清测试标志
    python3 scripts/repeat_interface_test.py \
        --line SE13 --device-ip 192.168.1.9 --rounds 10 --clear-oem flags

    # SM13 连跑 5 轮，全量 profile（夹具齐全时用）
    python3 scripts/repeat_interface_test.py \
        --line SM13 --device-ip 192.168.1.10 --rounds 5 --profile full

    # 并发测试：同一块板同时起两个任务，第二个必须 409
    python3 scripts/repeat_interface_test.py \
        --line SE13 --device-ip 192.168.1.9 --rounds 1 --concurrency-check

输出：
    reports/repeat_iface_<line>_<tag>.jsonl   每轮一行
    reports/repeat_iface_<line>_<tag>.md      汇总（通过率/耗时/异常）
退出码：0 全部符合预期；1 有用例不符合预期。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
# 脚本可能被拷到 /tmp 或 /data/product_test/scripts 下运行：以实际存在的后端目录为准
if not (ROOT / "backend").is_dir() and Path("/data/product_test/backend").is_dir():
    ROOT = Path("/data/product_test")
REPORT_DIR = ROOT / "reports"

PROFILES = {
    "SE13": "SE13 S64-A0-A3-10",
    "SM13": "SM13 S64-N3-83-10",
}
TEST_TYPES = {
    "SE13": "se13_interface_test",
    "SM13": "sm13_interface_test",
}

# 无人值守稳定子集：不依赖工装、不触发人工确认
STABLE_OPTIONS = {
    "SE13": {
        "upload_test_files": True,
        "chip_type_check": True,
        "firmware_version_check": True,
        "emmc_check": True,
        "eth_check": True,
        "set_interface_flag": True,
        "remove_test_files": True,
        # 明确关闭：需要工装/人工
        "hdmi_camera_check": False, "hdmi_check": False, "led_check": False,
        "phoenix_check": False, "audio_check": False, "usb_check": False,
        "drive_check": False, "sdcard_check": False, "io_check": False,
        "4g_check": False, "wifi_check": False, "ssd_check": False,
        "rs485_dual_board_check": False,
    },
    "SM13": {
        "upload_test_files": True,
        "chip_type_check": True,
        "firmware_version_check": True,
        "emmc_check": True,
        # eth1 当前未插网线（NO-CARRIER），eth_check 会 FAIL；需要时用 --with-eth 打开
        "eth_check": False,
        "set_interface_flag": True,
        "remove_test_files": True,
        # 明确关闭：夹具/人工
        "hdmi_check": False, "led_check": False, "audio_check": False,
        "audio_digital_loopback_check": False, "fan_tach_check": False,
        "i2c_pmbus_check": False, "i2c_rtc_check": False,
        "uart_loopback_check": False, "pcie_loopback_check": False,
        "usb1_uart0_loopback_check": False, "usb0_rtc_uart_loopback_check": False,
        "sdcard_check": False,
    },
}

TERMINAL = {"completed", "failed", "stopped", "interrupted"}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _tag() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.client = httpx.Client(timeout=30)

    def get(self, path: str) -> dict:
        r = self.client.get(self.base + path)
        r.raise_for_status()
        return r.json()

    def post(self, path: str, body: dict | None = None) -> tuple[int, dict]:
        r = self.client.post(self.base + path, json=body or {})
        try:
            data = r.json()
        except Exception:
            data = {"detail": r.text[:300]}
        return r.status_code, data

    def leases(self) -> list:
        try:
            return self.get("/production/stations/leases").get("leases", [])
        except Exception:
            return []


def wait_lease_free(api: Api, ip: str, timeout: float = 180) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        held = [l for l in api.leases()
                if l.get("resource") == f"station:{ip}" and not l.get("expired")]
        if not held:
            return True
        time.sleep(3)
    return False


def clear_oem_flags(args, log) -> dict:
    cmd = [sys.executable, str(ROOT / "scripts" / "oem_clear.py"), "clear",
           "--ip", args.dut_ip, "--port", str(args.dut_port),
           "--line", args.line, "--fields", "flags"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    out = proc.stdout
    ok = False
    try:
        payload = json.loads(out[out.index("{"):]) if "{" in out else {}
        ok = bool(payload.get("ok"))
    except Exception:
        payload = {"raw": out[-500:]}
    log.append(f"[{_now()}] OEM flags clear exit={proc.returncode} ok={ok}")
    return {"ok": ok, "detail": payload}


def run_round(api: Api, args, round_no: int, log: list) -> dict:
    line = args.line
    record = {
        "round": round_no,
        "line": line,
        "device_ip": args.device_ip,
        "started_at": _now(),
        "expected": "completed",
    }
    # 先等站点租约释放，再做 OEM 清除：否则别人正在跑同一 IP 时清 flags
    # 会触发 force_ro 冲突/写后校验失败，且会把外部占用误记到本轮。
    if not wait_lease_free(api, args.device_ip, timeout=args.lease_wait):
        record["status"] = "skipped"
        record["error"] = (f"等待 station:{args.device_ip} 租约释放超时"
                           f"（{args.lease_wait:g}s）")
        return record

    if args.clear_oem == "flags":
        record["oem_clear"] = clear_oem_flags(args, log)
        if not record["oem_clear"]["ok"]:
            record["status"] = "skipped"
            record["error"] = "OEM 标志清除失败，跳过本轮"
            return record

    options = dict(STABLE_OPTIONS[line])
    if args.profile == "full":
        # 全量：交给 profile 模板（测试选项不覆盖）
        options = None
    if args.options:
        try:
            extra = json.loads(args.options)
        except json.JSONDecodeError as e:
            raise SystemExit(f"--options 不是合法 JSON: {e}")
        if options is None:
            options = dict(extra)
        else:
            options.update(extra)

    params = {"profile": PROFILES[line], "source": "manual",
              "chip_model": "cv84x6"}
    if options is not None:
        if args.with_eth:
            options["eth_check"] = True
        params["test_options"] = options

    body = {"test_type": TEST_TYPES[line], "product_model": line,
            "device_ip": args.device_ip, "params": params}
    code, created = api.post("/tests", body)
    if code != 200:
        record.update(status="create_failed", http=code, detail=created)
        return record
    test_id = created["test_id"]
    record["test_id"] = test_id

    if args.concurrency_check and round_no == 1:
        code2, second = api.post("/tests", body)
        record["concurrency"] = {
            "second_create_http": code2,
            "second_detail": str(second.get("detail", ""))[:200],
            "expected": 409,
            "ok": code2 == 409,
        }

    code, started = api.post(f"/tests/{test_id}/start")
    if code != 200:
        record.update(status="start_failed", http=code, detail=started)
        return record

    deadline = time.time() + args.round_timeout
    status = "running"
    info = {}
    while time.time() < deadline:
        try:
            info = api.get(f"/tests/{test_id}")
        except Exception as e:
            log.append(f"[{_now()}] 查询 {test_id} 失败: {e}")
            time.sleep(3)
            continue
        status = str(info.get("status") or "")
        if status in TERMINAL:
            break
        time.sleep(args.poll)

    record["status"] = status or "unknown"
    record["result_label"] = info.get("result_label")
    record["stop_reason"] = info.get("stop_reason")
    record["skipped"] = info.get("skipped")
    record["duration_seconds"] = info.get("duration_seconds")
    record["steps"] = [
        {"name": s.get("step_name"), "result": s.get("result"),
         "notes": s.get("notes")}
        for s in (info.get("steps") or [])
    ]
    record["failed_steps"] = [s["name"] for s in record["steps"]
                              if str(s.get("result")).lower() == "fail"]
    record["skipped_steps"] = [s["name"] for s in record["steps"]
                               if str(s.get("result")).lower() == "skip"]
    record["finished_at"] = _now()

    # 历史/详情（结果表）作为第二证据源
    try:
        detail = api.get(f"/results/{test_id}")
        record["history"] = {
            "status": detail.get("status"),
            "stop_reason": detail.get("stop_reason"),
            "skipped": detail.get("skipped"),
            "skipped_items": detail.get("skipped_items"),
        }
    except Exception as e:
        record["history"] = {"error": str(e)[:200]}

    # 终态后本任务的租约是异步释放的（实测约 6s 才消失），先等它释放再判定
    # “租约残留”，否则会把正常释放误判成泄漏。外部占用仍单独记 lease_other。
    _own_deadline = time.time() + getattr(args, "lease_release_wait", 25)
    _leases: list = []
    while True:
        _leases = [l for l in api.leases()
                   if l.get("resource") == f"station:{args.device_ip}"]
        _own = [l for l in _leases
                if test_id in str(l.get("owner_id") or "")]
        if not _own or time.time() >= _own_deadline:
            break
        time.sleep(2)
    # 只把「本任务自己没释放的租约」算失败；团队并发跑别的测试占着同 IP
    # 属于外部占用，单独记为 lease_other，便于区分真问题与调度冲突。
    record["lease_after"] = [l.get("owner_id") for l in _leases
                             if test_id in str(l.get("owner_id") or "")]
    record["lease_other"] = [l.get("owner_id") for l in _leases
                             if test_id not in str(l.get("owner_id") or "")]
    record["ok"] = (status == "completed"
                    and not record["failed_steps"]
                    and not record["lease_after"]
                    and (record.get("concurrency", {}) or {}).get("ok", True))
    return record


def main() -> int:
    p = argparse.ArgumentParser(description="SE13/SM13 接口测试反复跑批")
    p.add_argument("--api", default="http://127.0.0.1:8099/api/v1")
    p.add_argument("--line", required=True, choices=["SE13", "SM13"])
    p.add_argument("--device-ip", required=True, help="DUT 局域网 IP")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--profile", choices=["stable", "full"], default="stable")
    p.add_argument("--clear-oem", choices=["none", "flags"], default="flags")
    p.add_argument("--dut-ip", default="",
                   help="oem_clear.py 连 DUT 用的地址；缺省直接用 --device-ip")
    p.add_argument("--dut-port", type=int, default=22,
                   help="oem_clear.py 连 DUT 的 SSH 端口（默认 22；SE9 上直连 DUT 局域网 IP）")
    p.add_argument("--lease-release-wait", type=float, default=25,
                   help="轮次终态后等待本任务租约异步释放的最长秒数")
    p.add_argument("--poll", type=float, default=3)
    p.add_argument("--round-timeout", type=float, default=900)
    p.add_argument("--lease-wait", type=float, default=180)
    p.add_argument("--interval", type=float, default=5)
    p.add_argument("--options", default="",
                   help="JSON 覆盖稳定选项集，如 '{\"eth_check\": false}'")
    p.add_argument("--concurrency-check", action="store_true")
    p.add_argument("--with-eth", action="store_true",
                   help="稳定子集里打开 eth_check（SM13 需 eth1 已接网线）")
    args = p.parse_args()

    if not args.dut_ip:
        args.dut_ip = args.device_ip
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    tag = _tag()
    jsonl = REPORT_DIR / f"repeat_iface_{args.line}_{tag}.jsonl"
    md = REPORT_DIR / f"repeat_iface_{args.line}_{tag}.md"
    log: list[str] = []
    api = Api(args.api)

    records = []
    for i in range(1, args.rounds + 1):
        log.append(f"[{_now()}] ==== Round {i}/{args.rounds} {args.line} {args.device_ip}")
        try:
            rec = run_round(api, args, i, log)
        except Exception as e:
            rec = {"round": i, "line": args.line, "status": "exception",
                   "error": str(e)[:400], "ok": False}
        records.append(rec)
        with open(jsonl, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log.append(f"[{_now()}] round {i}: status={rec.get('status')} "
                   f"failed={rec.get('failed_steps')} ok={rec.get('ok')}")
        if i < args.rounds:
            time.sleep(args.interval)

    total = len(records)
    passed = sum(1 for r in records if r.get("ok"))
    lines = [f"# 反复接口测试报告 {args.line} {args.device_ip}", "",
             f"- 时间：{_now()}",
             f"- 轮数：{total}，符合预期：{passed}，异常：{total - passed}",
             f"- profile：{args.profile}，每轮清 OEM 标志：{args.clear_oem}", "",
             "| 轮次 | test_id | 状态 | 结果 | 失败步骤 | 跳过步骤 | 耗时(s) | 租约残留 | 符合预期 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in records:
        lines.append(
            f"| {r.get('round')} | {r.get('test_id', '-')} | {r.get('status')} | "
            f"{r.get('result_label') or '-'} | "
            f"{', '.join(r.get('failed_steps') or []) or '-'} | "
            f"{', '.join(r.get('skipped_steps') or []) or '-'} | "
            f"{r.get('duration_seconds') or '-'} | "
            f"{', '.join(r.get('lease_after') or []) or '-'}"
            f"{('（外部占用: ' + ','.join(r.get('lease_other') or []) + '）') if r.get('lease_other') else ''} | "
            f"{'✅' if r.get('ok') else '❌'} |")
    conc = [r.get("concurrency") for r in records if r.get("concurrency")]
    if conc:
        lines += ["", "## 并发检查", f"- 第二任务创建 HTTP={conc[0]['second_create_http']}"
                       f"（期望 409）→ {'✅' if conc[0]['ok'] else '❌'}"]
    lines += ["", "## 运行日志", "```", *log[-80:], "```"]
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"jsonl: {jsonl}")
    print(f"report: {md}")
    print(f"rounds={total} ok={passed} bad={total - passed}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
