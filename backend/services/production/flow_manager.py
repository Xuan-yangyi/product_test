"""生产流程状态机：PREPARE → UBOOT → BOOTING → TESTING → DONE/FAILED。

设计取舍：
- 串口/TFTP 都是阻塞 IO，整条流程跑在独立线程里，接口只做查询与控制；
- 接口测试复用现有 `POST /api/v1/tests` + `start`（走和页面完全一样的路径），
  避免直接操作 TestManager 的内部事件循环；
- 每个流程一个会话目录 `data/production/<flow_id>/`，TFTP 只暴露这个目录。
"""
from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx
import yaml

from ...config import Config
from . import firmware_service, oem_text
from .boot_watcher import McuRecorder, wait_ready
from .tftp_server import get_tftp_server
from .uboot_driver import UbootDriver, UbootError

logger = logging.getLogger(__name__)

CONFIG_PATH = Config.CFG_DIR / "production_config.json"
SESSION_ROOT = Config.DATA_DIR / "production"
LOG_ROOT = Config.LOG_DIR / "production"
API_BASE = "http://127.0.0.1:8099/api/v1"

DEFAULT_CONFIG = {
    "serial": {"soc": "/dev/ttyUSB0", "mcu": "/dev/ttyUSB1", "baudrate": 115200},
    "uboot": {"prompt_regex": "(=>|U-Boot>|cvitek>)", "prompt_timeout": 300,
              "command_sequence": [], "cmd_timeout": 600},
    "boot": {"ready_regex": "(login:|sophon.*#)", "timeout": 300},
    "tftp": {"bind": "0.0.0.0", "port": 69},
    "firmware": {"dir": "data/Firmware/cv84x6", "file": "sdcard.tgz"},
    "verify": {"md5_manifest": ["*.md5", "md5sum.txt"],
               "uboot_md5_regex": "", "post_boot_cmd": "bm_version",
               "post_boot_expect": ""},
    "test": {"test_type": "sm13_interface_test", "profile": ""},
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
        for k, v in data.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.warning(f"读取 production_config.json 失败，用默认值: {e}")
    return cfg


def save_config(payload: dict) -> dict:
    cfg = load_config()
    for k, v in (payload or {}).items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return cfg


def _db():
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=15)
    con.row_factory = sqlite3.Row
    return con


def ensure_runs_table() -> None:
    con = _db()
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS production_runs (
                id TEXT PRIMARY KEY,
                line TEXT, test_type TEXT, profile TEXT,
                sn0 TEXT, sn1 TEXT, mac0 TEXT, mac1 TEXT,
                device_ip TEXT, firmware TEXT, firmware_md5 TEXT,
                status TEXT, step TEXT, error TEXT,
                test_id TEXT, log_path TEXT,
                started_at TEXT, finished_at TEXT
            )
        """)
        con.commit()
    finally:
        con.close()


class FlowManager:
    def __init__(self):
        self._flows: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._tftp = get_tftp_server()

    # ------------------------------------------------------------------ 配置
    def config(self) -> dict:
        cfg = load_config()
        cfg["_serial_ports"] = self._scan_ports()
        cfg["_tftp"] = self._tftp.status()
        return cfg

    @staticmethod
    def _scan_ports() -> dict:
        try:
            from .uboot_driver import scan_ports
            ports = scan_ports()
        except Exception:
            ports = []
        return {"available": ports}

    # ------------------------------------------------------------------ 查询
    def get(self, flow_id: str) -> dict | None:
        with self._lock:
            flow = self._flows.get(flow_id)
            return self._public(flow) if flow else None

    def list(self, limit: int = 20) -> list[dict]:
        with self._lock:
            items = sorted(self._flows.values(), key=lambda f: f["started_at"], reverse=True)
        return [self._public(f) for f in items[:limit]]

    def _public(self, flow: dict) -> dict:
        return {
            "flow_id": flow["flow_id"],
            "status": flow["status"],
            "step": flow["step"],
            "params": flow["params"],
            "steps": flow["steps"],
            "logs": list(flow["logs"])[-200:],
            "error": flow["error"],
            "test_id": flow["test_id"],
            "firmware": flow.get("firmware", {}),
            "md5": flow.get("md5", {}),
            "started_at": flow["started_at"],
            "finished_at": flow["finished_at"],
        }

    # ------------------------------------------------------------------ 控制
    def start(self, params: dict) -> dict:
        cfg = load_config()
        flow_id = uuid.uuid4().hex[:12]
        flow = {
            "flow_id": flow_id,
            "status": "running",
            "step": "prepare",
            "params": params,
            "steps": [],
            "logs": [],
            "error": "",
            "test_id": "",
            "started_at": _now(),
            "finished_at": "",
            "abort": threading.Event(),
            "cfg": cfg,
        }
        with self._lock:
            self._flows[flow_id] = flow
        ensure_runs_table()
        self._persist(flow)
        threading.Thread(target=self._run, args=(flow,), daemon=True,
                         name=f"production-{flow_id}").start()
        return self._public(flow)

    def abort(self, flow_id: str) -> bool:
        with self._lock:
            flow = self._flows.get(flow_id)
        if not flow:
            return False
        flow["abort"].set()
        self._log(flow, "收到中止请求")
        return True

    # ------------------------------------------------------------------ 内部
    def _log(self, flow: dict, msg: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
        flow["logs"].append(line)
        if len(flow["logs"]) > 800:
            del flow["logs"][:200]
        try:
            path = LOG_ROOT / f"{flow['flow_id']}.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def _step(self, flow: dict, name: str, detail: str = "") -> None:
        flow["step"] = name
        flow["steps"].append({"name": name, "status": "running",
                              "started": _now(), "detail": detail})
        self._log(flow, f"=== 阶段 {name} 开始 {detail}".rstrip())

    def _step_done(self, flow: dict, ok: bool = True, detail: str = "") -> None:
        if flow["steps"]:
            flow["steps"][-1].update({"status": "done" if ok else "failed",
                                      "finished": _now(), "detail": detail or flow["steps"][-1].get("detail", "")})
        self._log(flow, f"=== 阶段 {flow['step']} {'完成' if ok else '失败'} {detail}".rstrip())

    def _fail(self, flow: dict, error: str) -> None:
        flow["status"] = "failed"
        flow["error"] = error
        flow["finished_at"] = _now()
        self._step_done(flow, ok=False, detail=error)
        self._log(flow, f"流程失败: {error}")
        self._persist(flow)

    # -- 主流程 ---------------------------------------------------------
    def _run(self, flow: dict) -> None:
        cfg = flow["cfg"]
        try:
            if not self._prepare(flow, cfg):
                return
            if not self._uboot(flow, cfg):
                return
            if not self._booting(flow, cfg):
                return
            if not self._testing(flow, cfg):
                return
            flow["status"] = "done"
            flow["finished_at"] = _now()
            self._step(flow, "done")
            self._step_done(flow)
            self._persist(flow)
        except Exception as e:
            logger.exception("生产流程异常")
            self._fail(flow, f"异常: {e}")

    def _prepare(self, flow: dict, cfg: dict) -> bool:
        self._step(flow, "prepare")
        params = flow["params"]
        try:
            # 1) 取号池里的 SN/MAC
            sn = self._pool_row("sn", params.get("sn_id"))
            mac = self._pool_row("mac", params.get("mac_id"))
            if not sn or not mac:
                raise ValueError("请先选择 SN 与 MAC")
            flow["params"].update({"sn0": sn["sn0"], "sn1": sn["sn1"],
                                   "mac0": mac["mac0"], "mac1": mac["mac1"]})

            # 2) 固件校验
            fw_dir = firmware_service.firmware_dir(cfg)
            fw_name = params.get("firmware") or cfg.get("firmware", {}).get("file", "")
            fw_path = fw_dir / fw_name
            check = firmware_service.verify(fw_path, cfg)
            flow["firmware"] = {"name": fw_name, "path": str(fw_path),
                                "size": fw_path.stat().st_size if fw_path.is_file() else 0}
            flow["md5"] = {"firmware": check.get("md5", ""),
                           "expected": check.get("expected", ""),
                           "ok": check["ok"], "reason": check["reason"]}
            self._log(flow, f"固件 {fw_name} md5={check.get('md5','')} ({check['reason']})")
            if not check["ok"]:
                raise ValueError(check["reason"])

            # 3) 生成 OEM.txt 到会话目录
            session = SESSION_ROOT / flow["flow_id"]
            session.mkdir(parents=True, exist_ok=True)
            fields = oem_text.default_fields(
                sn["sn0"], sn["sn1"], mac["mac0"], mac["mac1"],
                {
                    "product_type": params.get("product_type", ""),
                    "module_type": params.get("module_type", ""),
                    "dts_type": params.get("dts_type", ""),
                    "product": params.get("product", ""),
                    "chip": params.get("chip", ""),
                    "hw_version": params.get("hw_version", "V1"),
                    "vender": "SOPHGO",
                })
            text = oem_text.build_oem_text(fields)
            (session / "OEM.txt").write_text(text, encoding="utf-8")
            oem_md5 = firmware_service.md5_of(session / "OEM.txt", use_cache=False)
            flow["md5"]["oem"] = oem_md5
            self._log(flow, f"已生成 OEM.txt (md5={oem_md5})")

            # 4) 固件软链进会话目录（TFTP 只暴露会话目录）
            link = session / fw_name
            if link.exists() or link.is_symlink():
                link.unlink()
            link.symlink_to(fw_path.resolve())

            # 5) 启动 TFTP
            self._tftp.set_root(session)
            if not self._tftp.start():
                raise RuntimeError(self._tftp.status().get("error") or "TFTP 启动失败")
            self._log(flow, f"TFTP 就绪 {self._tftp.status()['bind']}:{self._tftp.status()['port']} -> {session}")
        except Exception as e:
            self._fail(flow, f"准备失败: {e}")
            return False

        self._step_done(flow, detail=f"SN={flow['params'].get('sn0')} MAC={flow['params'].get('mac0')}")
        return True

    def _uboot(self, flow: dict, cfg: dict) -> bool:
        self._step(flow, "uboot")
        params = flow["params"]
        ub = cfg.get("uboot", {})
        ser_cfg = cfg.get("serial", {})
        log_path = LOG_ROOT / f"{flow['flow_id']}.log"
        drv = UbootDriver(ser_cfg.get("soc", "/dev/ttyUSB0"),
                          int(ser_cfg.get("baudrate", 115200)),
                          log_path=log_path, on_log=lambda t: flow["logs"].append(t))
        try:
            drv.open()
            self._log(flow, f"等待 u-boot 提示符（{ub.get('prompt_regex')}）…")
            ok, _ = drv.wait_for(ub.get("prompt_regex", "=>"),
                                 float(ub.get("prompt_timeout", 300)), poke_every=3)
            if not ok:
                raise UbootError("未检测到 u-boot 提示符")
            self._log(flow, "已进入 u-boot")

            variables = {
                "device_ip": params.get("device_ip", ""),
                "server_ip": params.get("server_ip", ""),
                "firmware_file": flow["firmware"]["name"],
                "firmware_md5": flow["md5"].get("firmware", ""),
                "oem_md5": flow["md5"].get("oem", ""),
                "sn": flow["params"].get("sn0", ""),
                "mac": flow["params"].get("mac0", ""),
            }
            seq = ub.get("command_sequence") or []
            if not seq:
                raise UbootError("尚未配置 u-boot 指令序列（等硬件同事提供后填入配置）")
            res = drv.run_sequence(seq, variables, ub.get("prompt_regex", "=>"),
                                   float(ub.get("cmd_timeout", 600)),
                                   md5_regex=cfg.get("verify", {}).get("uboot_md5_regex", ""),
                                   expected_md5=flow["md5"].get("firmware", ""),
                                   last_marker=ub.get("expect_marker", "") or "")
            self._log(flow, f"u-boot 指令执行完成（{len(res)} 条）")
        except Exception as e:
            self._fail(flow, f"u-boot 阶段失败: {e}")
            return False
        finally:
            drv.close()

        self._step_done(flow)
        return True

    def _booting(self, flow: dict, cfg: dict) -> bool:
        self._step(flow, "booting")
        ser_cfg = cfg.get("serial", {})
        boot = cfg.get("boot", {})
        log_path = LOG_ROOT / f"{flow['flow_id']}.log"
        mcu = McuRecorder(ser_cfg.get("mcu", "/dev/ttyUSB1"),
                          int(ser_cfg.get("baudrate", 115200)),
                          on_log=lambda t: flow["logs"].append(t))
        mcu.start()
        try:
            ok, _ = wait_ready(ser_cfg.get("soc", "/dev/ttyUSB0"),
                               int(ser_cfg.get("baudrate", 115200)),
                               boot.get("ready_regex", "login:"),
                               float(boot.get("timeout", 300)),
                               log_path=log_path,
                               on_log=lambda t: flow["logs"].append(t))
            if not ok:
                raise RuntimeError("等待系统启动超时")
            self._log(flow, "串口检测到系统已启动")

            # 升级后校验：SSH 读版本（可选，配了才做）
            verify = cfg.get("verify", {})
            cmd, expect = verify.get("post_boot_cmd", ""), verify.get("post_boot_expect", "")
            device_ip = flow["params"].get("device_ip", "")
            if cmd and device_ip:
                out = self._ssh_cmd(device_ip, cmd)
                self._log(flow, f"{cmd} -> {out[:200]}")
                if expect and expect not in out:
                    raise RuntimeError(f"升级后校验失败：{cmd} 输出不含 {expect}")
        except Exception as e:
            self._fail(flow, f"启动检测失败: {e}")
            return False
        finally:
            mcu.stop()

        self._step_done(flow, detail=f"MCU 输出 {len(mcu.lines)} 行")
        return True

    def _testing(self, flow: dict, cfg: dict) -> bool:
        self._step(flow, "testing")
        params = flow["params"]
        test_type = params.get("test_type") or cfg.get("test", {}).get("test_type", "")
        device_ip = params.get("device_ip", "")
        try:
            with httpx.Client(timeout=30) as client:
                r = client.post(f"{API_BASE}/tests", json={
                    "test_type": test_type,
                    "product_model": params.get("product", ""),
                    "device_ip": device_ip,
                    "params": {"profile": params.get("profile", "")},
                })
                r.raise_for_status()
                test_id = r.json()["test_id"]
                flow["test_id"] = test_id
                self._log(flow, f"已创建接口测试 {test_id}")
                client.post(f"{API_BASE}/tests/{test_id}/start").raise_for_status()

                deadline = time.time() + float(params.get("test_timeout", 3600))
                status = "running"
                while time.time() < deadline:
                    if flow["abort"].is_set():
                        raise RuntimeError("已中止")
                    time.sleep(5)
                    info = client.get(f"{API_BASE}/tests/{test_id}").json()
                    status = info.get("status", "")
                    if status in ("completed", "failed", "stopped"):
                        break
                self._log(flow, f"接口测试结束: {status}")
                if status != "completed":
                    raise RuntimeError(f"接口测试未通过（{status}）")
        except Exception as e:
            self._fail(flow, f"接口测试失败: {e}")
            return False

        self._step_done(flow, detail=f"test_id={flow['test_id']}")
        return True

    # -- 工具 -----------------------------------------------------------
    @staticmethod
    def _pool_row(kind: str, row_id) -> dict | None:
        if not row_id:
            return None
        table = "oem_sn_pool" if kind == "sn" else "oem_mac_pool"
        con = _db()
        try:
            row = con.execute(f"SELECT * FROM {table} WHERE id=?", (int(row_id),)).fetchone()
            return dict(row) if row else None
        finally:
            con.close()

    @staticmethod
    def _ssh_cmd(ip: str, cmd: str) -> str:
        try:
            from ...engine.ssh_client import SSHClient
            ssh = SSHClient()
            if not ssh.connect(ip, user="linaro", password="linaro", timeout=10):
                return ""
            try:
                out, err, _ = ssh.exec_cmd(cmd, timeout=30, sudo=True, sudo_password="linaro")
                return (out or "") + (err or "")
            finally:
                ssh.close()
        except Exception as e:
            return f"[ssh 失败] {e}"

    def _persist(self, flow: dict) -> None:
        try:
            con = _db()
            try:
                p = flow["params"]
                con.execute(
                    "INSERT OR REPLACE INTO production_runs "
                    "(id,line,test_type,profile,sn0,sn1,mac0,mac1,device_ip,firmware,"
                    " firmware_md5,status,step,error,test_id,log_path,started_at,finished_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (flow["flow_id"], p.get("line", ""), p.get("test_type", ""), p.get("profile", ""),
                     p.get("sn0", ""), p.get("sn1", ""), p.get("mac0", ""), p.get("mac1", ""),
                     p.get("device_ip", ""), flow.get("firmware", {}).get("name", ""),
                     flow.get("md5", {}).get("firmware", ""), flow["status"], flow["step"],
                     flow["error"], flow["test_id"], str(LOG_ROOT / f"{flow['flow_id']}.log"),
                     flow["started_at"], flow["finished_at"]))
                con.commit()
            finally:
                con.close()
        except Exception as e:
            logger.warning(f"写 production_runs 失败（忽略）: {e}")


_manager: FlowManager | None = None


def get_flow_manager() -> FlowManager:
    global _manager
    if _manager is None:
        _manager = FlowManager()
    return _manager
