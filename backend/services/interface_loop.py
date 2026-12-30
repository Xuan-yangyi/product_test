"""接口测试按工位循环任务

每个工位一个独立 worker：
  读取 DEVICE_SN → 判断是否换板 → 创建/启动接口测试 → 等待结果 → 记录 run → 下一轮

设计取舍：
- 测试任务仍走本机现有 REST `/api/v1/tests`，避免直接操作 TestManager 的事件循环；
- 任务持久化到 results.db，服务重启后恢复 running 任务；
- 与生产循环不同：不需要号池/TFTP，只按工位固定 IP 读取 Device SN。
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

import httpx

from ..config import Config
from . import idh_service
from .oem_service import get_oem_service

logger = logging.getLogger(__name__)

API_BASE = os.environ.get(
    "PT_API_BASE", "http://127.0.0.1:8099/api/v1").rstrip("/")
MAX_TASKS = 10
# 接口循环等待设备 SSH：每次连接 5s，超时后 5s 重试，累计 5 分钟判网络失败
SSH_PROBE_TIMEOUT = 5
SSH_PROBE_INTERVAL = 5
SSH_PROBE_TOTAL = 300

# stop/resume 接口快速返回：网络/SSH 清理进后台线程，每次调用单独收紧超时。
# SN 是否已烧录的 SSH 回读总预算 <= 2s；读不到/超时一律按“已烧录保留”。
STOP_TEST_HTTP_TIMEOUT = 1.5
STOP_SN_CHECK_TIMEOUT = 1.0
STOP_IDH_TIMEOUT = 1.5
STOP_HEARTBEAT_SSH_TIMEOUT = 1.5
RESUME_IDH_TIMEOUT = 1.5
BG_JOIN_TIMEOUT = 5.0

# 循环任务无人值守，人工确认项会一直等 interaction（900s）导致整轮卡死；
# 这些用例只保留给单次接口测试，循环里直接跳过。
MANUAL_CASES = {"led_check", "hdmi_check", "power_key_check",
                "reset_key_check", "rtc_cell_check"}

# ---------------------------------------------------------------------------
# 工位互斥（station_lease）
#
# 资源键 `station:<ip>`，与 production/station_loop 共用 station_leases 表。
# station_lease.py 由 product_test 合并中：未就绪时 fail-open（不阻塞现场），
# 合并后自动按 acquire/heartbeat/release 契约生效；本模块只做适配，不重复
# 实现租约存储/冲突判断。
# ---------------------------------------------------------------------------
LEASE_TTL_SECONDS = 120
LEASE_KIND_INTERFACE = "interface"


def _station_lease_module():
    # 先看 sys.modules：单测会注入假模块或显式置 None；生产首次调用后两者是同一对象。
    import sys
    if "backend.services.station_lease" in sys.modules:
        return sys.modules["backend.services.station_lease"]
    try:
        from . import station_lease
        return station_lease
    except Exception:
        return None


def _lease_result_ok(result) -> bool:
    """兼容 bool / {"ok"|"acquired"|"success"} / 带占用方信息的返回值。"""
    if isinstance(result, bool):
        return result
    if isinstance(result, dict):
        for key in ("ok", "acquired", "success"):
            if key in result:
                return bool(result[key])
        if any(result.get(k) for k in (
                "owner", "owner_id", "conflict", "conflicts",
                "holder", "holders")):
            return False
        return True
    return bool(result)


def _lease_owner_text(result) -> str:
    if not isinstance(result, dict):
        return ""
    for key in ("owner", "owner_id", "conflict", "conflicts",
                "holder", "holders", "message", "reason"):
        value = result.get(key)
        if not value:
            continue
        if isinstance(value, dict):
            return str(value.get("owner_id") or value.get("owner")
                       or value.get("kind") or value)
        if isinstance(value, (list, tuple)):
            parts = []
            for item in value:
                if isinstance(item, dict):
                    parts.append(str(item.get("owner_id")
                                     or item.get("owner") or item))
                else:
                    parts.append(str(item))
            return ", ".join(p for p in parts if p)
        return str(value)
    return ""


class OemCheckError(RuntimeError):
    """设备 OEM 内容与工单/号池不一致：必须停止任务，不能继续测试。"""



def filter_manual_options(opts) -> dict:
    """循环任务必须无人值守：把人工确认项显式关闭。

    只删除 key 不够：profile 里可能默认启用 led_check/hdmi_check，任务
    test_options 没有该 key 时会被 profile 重新打开。必须写 false 覆盖。
    """
    if not isinstance(opts, dict):
        opts = {}
    out = dict(opts)
    for name in MANUAL_CASES:
        out[name] = False
    return out


def expand_test_options(test_type: str, opts) -> dict:
    """把任务的勾选项展开成完整 {case: bool}。

    工单平台/界面只保存 true 的勾选项；配置服务的优先级是
    profile 默认值 < 任务 test_options。缺失的 key 会被 profile 重新打开
    （例如 SE13 的 4g_check/wifi_check），所以这里先把本测试类型的用例
    全部写 false，再叠加任务选择。
    """
    base = dict(opts) if isinstance(opts, dict) else {}
    try:
        from .config_service import ConfigService
        cases = ConfigService().get_test_cases(
            test_type or "se13_interface_test")
        full = {c["name"]: False for c in cases}
        full.update({k: bool(v) for k, v in base.items()})
        return full
    except Exception:
        return base


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _db():
    import sqlite3
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=20)
    con.row_factory = sqlite3.Row
    return con


def ensure_tables() -> None:
    con = _db()
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS interface_loop_tasks (
                id TEXT PRIMARY KEY,
                name TEXT,
                station_no TEXT,
                station_ip TEXT,
                test_code TEXT,
                wo_no TEXT,
                profile TEXT,
                test_type TEXT,
                product_model TEXT,
                test_options TEXT,
                oem_config TEXT,
                max_cycles INTEGER DEFAULT 0,
                max_consecutive_failures INTEGER DEFAULT 3,
                sn_same_wait_seconds INTEGER DEFAULT 30,
                sn_same_retries INTEGER DEFAULT 3,
                test_timeout INTEGER DEFAULT 3600,
                status TEXT DEFAULT 'running',
                pause_requested INTEGER DEFAULT 0,
                hidden INTEGER DEFAULT 0,
                current_cycle INTEGER DEFAULT 0,
                current_device_sn TEXT,
                last_passed_sn TEXT,
                current_test_id TEXT,
                current_step TEXT,
                message TEXT,
                oem_transfer_seen INTEGER DEFAULT 0,
                total_pass INTEGER DEFAULT 0,
                total_fail INTEGER DEFAULT 0,
                consecutive_failures INTEGER DEFAULT 0,
                last_result TEXT,
                last_error TEXT,
                order_type TEXT DEFAULT 'production',
                identity_policy TEXT DEFAULT 'keep',
                flash_policy TEXT DEFAULT 'flash',
                relabel_required INTEGER DEFAULT 0,
                claim_key TEXT DEFAULT '',
                current_ref_sn TEXT DEFAULT '',
                version_warning TEXT DEFAULT '',
                created_at TEXT,
                updated_at TEXT,
                started_at TEXT,
                finished_at TEXT
            )
        """)
        cols = [r[1] for r in con.execute(
            "PRAGMA table_info(interface_loop_tasks)").fetchall()]
        if "oem_config" not in cols:
            con.execute("ALTER TABLE interface_loop_tasks ADD COLUMN oem_config TEXT")
        if "oem_transfer_seen" not in cols:
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN oem_transfer_seen INTEGER DEFAULT 0")
        if "order_type" not in cols:
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN order_type TEXT DEFAULT 'production'")
        if "identity_policy" not in cols:
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN identity_policy TEXT DEFAULT 'keep'")
        if "flash_policy" not in cols:
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN flash_policy TEXT DEFAULT 'flash'")
        if "relabel_required" not in cols:
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN relabel_required INTEGER DEFAULT 0")
        if "claim_key" not in cols:
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN claim_key TEXT DEFAULT ''")
        if "current_ref_sn" not in cols:
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN current_ref_sn TEXT DEFAULT ''")
        if "version_warning" not in cols:
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN version_warning TEXT DEFAULT ''")
        if "serial_session" not in cols:
            # 任务启动时按工位绑定的串口开会话（watch_boot），Qt 用 tail 增量取 log/进度
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN serial_session TEXT DEFAULT ''")
        if "serial_port" not in cols:
            # 绑定的 by-id（配置里已绑但打开失败时，UI 要能区分"未绑定"和"没打开"）
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN serial_port TEXT DEFAULT ''")
        if "serial_error" not in cols:
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN serial_error TEXT DEFAULT ''")
        if "reserve_token" not in cols:
            # 当前 SN 在 IDH 的占用 token（心跳续租/回填/释放都要带）
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN reserve_token TEXT DEFAULT ''")
        if "serial_tail" not in cols:
            # 任务结束时会话被释放；留最后一段 log 供失败后复盘（尤其 boot_stuck）
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN serial_tail TEXT DEFAULT ''")
        if "stop_cleanup_state" not in cols:
            # stop 后台清理状态（'' | pending:1/0 | done:1/0）；重复点停止按它幂等
            con.execute("ALTER TABLE interface_loop_tasks "
                        "ADD COLUMN stop_cleanup_state TEXT DEFAULT ''")
        con.execute("""
            CREATE TABLE IF NOT EXISTS interface_loop_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT,
                cycle INTEGER,
                device_sn TEXT,
                test_id TEXT,
                passed INTEGER,
                fail_items TEXT,
                error TEXT,
                started_at TEXT,
                finished_at TEXT
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_if_loop_runs_task "
                    "ON interface_loop_runs(task_id, id)")
        # stop 后台清理动作落 outbox：进程退出/重启不丢 SN claim/SN 占用释放
        con.execute("""
            CREATE TABLE IF NOT EXISTS interface_loop_cleanup_outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                op TEXT NOT NULL,
                payload_json TEXT DEFAULT '{}',
                status TEXT DEFAULT 'pending',
                attempts INTEGER DEFAULT 0,
                last_error TEXT DEFAULT '',
                created_at TEXT,
                updated_at TEXT
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_if_loop_outbox_status "
                    "ON interface_loop_cleanup_outbox(status, id)")
        con.commit()
    finally:
        con.close()


def _outbox_add(task_id: str, op: str, payload: dict) -> Optional[int]:
    """把后台清理动作落库（停止请求线程只做本地 SQLite 写入，几十 ms）。"""
    now = _now()
    con = _db()
    try:
        cur = con.execute(
            "INSERT INTO interface_loop_cleanup_outbox"
            "(task_id, op, payload_json, status, attempts, last_error, "
            "created_at, updated_at) VALUES(?,?,?, 'pending', 0, '', ?, ?)",
            (task_id, op, json.dumps(payload or {}, ensure_ascii=False),
             now, now))
        con.commit()
        return int(cur.lastrowid)
    finally:
        con.close()


def _outbox_pending_for_task(task_id: str, op: str = "stop_cleanup") -> list[dict]:
    con = _db()
    try:
        rows = con.execute(
            "SELECT * FROM interface_loop_cleanup_outbox "
            "WHERE task_id=? AND op=? AND status='pending' ORDER BY id",
            (task_id, op)).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def _outbox_pending_all() -> list[dict]:
    con = _db()
    try:
        rows = con.execute(
            "SELECT * FROM interface_loop_cleanup_outbox "
            "WHERE status='pending' ORDER BY id").fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def _outbox_update(row_id: int, status: str, error: str = "",
                   bump_attempts: bool = False) -> None:
    now = _now()
    con = _db()
    try:
        if bump_attempts:
            con.execute(
                "UPDATE interface_loop_cleanup_outbox SET status=?, "
                "attempts=COALESCE(attempts,0)+1, last_error=?, updated_at=? "
                "WHERE id=?", (status, str(error or "")[:500], now, int(row_id)))
        else:
            con.execute(
                "UPDATE interface_loop_cleanup_outbox SET status=?, "
                "last_error=?, updated_at=? WHERE id=?",
                (status, str(error or "")[:500], now, int(row_id)))
        con.commit()
    finally:
        con.close()


def _outbox_payload(row: dict) -> dict:
    try:
        data = json.loads(str(row.get("payload_json") or "{}"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _ssh_cmd_bounded(ip: str, cmd: str, timeout: float) -> str:
    """后台清理用 SSH：建连+执行共享同一个总预算，超时立即放弃。"""
    t0 = time.monotonic()
    budget = max(0.5, float(timeout))
    try:
        from ..engine.ssh_client import SSHClient
        ssh = SSHClient()
        conn_timeout = max(1.0, min(budget, 1.5))
        if not ssh.connect(ip, user="linaro", password="linaro",
                           timeout=conn_timeout):
            return "[ssh 失败] connect timeout"
        try:
            remaining = budget - (time.monotonic() - t0)
            if remaining <= 0.1:
                return "[ssh 失败] 总预算耗尽"
            try:
                ssh.begin_step_budget(remaining)
            except Exception:
                pass
            out, err, _ = ssh.exec_cmd(cmd, timeout=remaining, sudo=True,
                                       sudo_password="linaro")
            return (out or "") + (err or "")
        finally:
            try:
                ssh.end_step_budget()
            except Exception:
                pass
            ssh.close()
    except Exception as e:
        return f"[ssh 失败] {e}"


def decide_device_sn(last_passed_sn: str, observations: list[str]) -> tuple[str, str]:
    """纯函数：根据连续读取到的 Device SN 判断继续还是暂停。

    返回 (decision, device_sn)：
    - observations 中出现与上次通过不同的 SN → ("continue", 新SN)
    - 全部与上次通过相同 → ("pause", 相同SN)
    - 没有上次通过记录 → ("continue", 第一次读数)
    """
    obs = [str(x or "").strip() for x in observations if str(x or "").strip()]
    if not obs:
        return "pause", ""
    if not str(last_passed_sn or "").strip():
        return "continue", obs[0]
    for sn in obs:
        if sn != str(last_passed_sn).strip():
            return "continue", sn
    return "pause", obs[-1]


# ---------------------------------------------------------------- 工位互斥补登记
def backfill_interface_leases(rows: list) -> int:
    """服务启动时为已在跑的 interface_loop 任务补登记 lease。

    调用 station_lease 的公共 helper（兼容 backfill_leases/backfill/
    register_running/register_leases），不在这里重复实现补登记逻辑。
    """
    mod = _station_lease_module()
    if mod is None:
        return 0
    fn = None
    for name in ("backfill_leases", "backfill", "register_running",
                 "register_leases"):
        fn = getattr(mod, name, None)
        if callable(fn):
            break
    if not callable(fn):
        logger.warning("station_lease 未提供补登记 helper，跳过 interface_loop 启动补登记")
        return 0
    items = []
    for row in rows or []:
        d = dict(row or {})
        ip = str(d.get("station_ip") or "").strip()
        tid = str(d.get("id") or "").strip()
        if not ip or not tid:
            continue
        items.append({
            "resources": [f"station:{ip}"],
            "kind": LEASE_KIND_INTERFACE,
            "owner_id": f"interface_loop:{tid}",
        })
    if not items:
        return 0
    try:
        res = fn(items)
        return int(res) if isinstance(res, int) else len(items)
    except Exception as e:
        logger.warning(f"interface_loop 启动补登记 lease 失败（忽略）: {e}")
        return 0


def _boot1_set_device_sn(ip: str, value: str, line: str = "SM13") -> dict:
    """调用 scripts/oem_clear.py set-device-sn 写 boot1 DEVICE_SN（备份+回读+失败 restore）。"""
    import importlib.util
    import sys
    try:
        from scripts import oem_clear  # type: ignore
    except Exception:
        path = Config.ATHENA2_ROOT / "scripts" / "oem_clear.py"
        spec = importlib.util.spec_from_file_location("oem_clear", str(path))
        if spec is None or spec.loader is None:
            return {"ok": False, "error": f"无法加载 oem_clear.py: {path}"}
        oem_clear = importlib.util.module_from_spec(spec)
        sys.modules.setdefault("oem_clear", oem_clear)
        spec.loader.exec_module(oem_clear)
    local_dir = Config.ATHENA2_ROOT / "backups" / "oem"
    rc, result = oem_clear.set_device_sn_result(
        ip=ip, value=value, line=line, yes=True,
        local_dir=str(local_dir))
    result = dict(result or {})
    result.setdefault("ok", rc == 0)
    result["exit"] = rc
    return result


class InterfaceLoopTask:
    def __init__(self, manager: "InterfaceLoopManager", row: dict):
        self.manager = manager
        self.task_id = row["id"]
        self.cfg = dict(row)
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._resume = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._current_test_id = ""
        self._tftp_listener_added = False
        # 当前 SN 是否已确认烧录；以及本轮是否看到过该 OEM 文件被 TFTP 拉取
        self._burned_sn = ""
        # 服务重启后内存 token 会丢：从 DB 行恢复，暂停/继续期间续租与停止释放
        # 都依赖它（否则 reserved 无人续租且无法释放）
        self._reserve_token = str(row.get("reserve_token") or "")
        self._oem_transfer_seen = bool(row.get("oem_transfer_seen") or 0)
        self._oem_transfer_active = False
        # stop 后 worker 不能再把状态改回 running/paused，也不能重新打开 TFTP
        self._stop_requested = False
        self._tftp_op_lock = threading.RLock()
        self._tftp_allow_ident = None
        # PASS 后预取的下一轮工单 item；下一轮循环直接复用，不重复 claim
        self._prefetched_item = None
        # FAIL 后暂停，恢复时继续使用同一 Device SN/item
        self._retry_item = None
        self._heartbeat_agent_started = False
        # 工位互斥：owner_id 固定为本循环任务；暂停不释放，stop/结束/异常释放
        self._lease_owner = f"interface_loop:{self.task_id}"
        self._lease_held = False
        self._leased_resources: list[str] = []
        self._shared_lease = ""
        # stop/resume 请求线程只落状态+后台线程执行清理/恢复；同任务并发点击只跑一次
        self._state_lock = threading.RLock()
        self._bg_lock = threading.RLock()
        self._op_generation = 0
        self._bg_stop_thread: Optional[threading.Thread] = None
        self._bg_resume_thread: Optional[threading.Thread] = None
        self._resume_again = False
        self._resume_requested_gen = 0
        self._resume_was_stopped = False
        self._sn_heartbeat_stop = False

    # ---------------------------------------------------------------- 状态
    def _update(self, **kw) -> None:
        # stop 已请求后，worker 的迟到回调不能把 stopped 覆盖回 running/paused
        if (kw.get("status") in ("running", "pausing", "paused")
                and getattr(self, "_stop_requested", False)):
            kw.pop("status", None)
        kw["updated_at"] = _now()
        self.cfg.update(kw)
        sets = ",".join(f"{k}=?" for k in kw)
        con = _db()
        try:
            con.execute(f"UPDATE interface_loop_tasks SET {sets} WHERE id=?",
                        list(kw.values()) + [self.task_id])
            con.commit()
        finally:
            con.close()

    def _log(self, msg: str) -> None:
        logger.info("[%s] %s", self.task_id, msg)

    def _state_guard(self) -> threading.RLock:
        lock = getattr(self, "_state_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._state_lock = lock
        return lock

    def _bg_guard(self) -> threading.RLock:
        lock = getattr(self, "_bg_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._bg_lock = lock
        return lock

    def _bump_op_generation(self) -> int:
        self._op_generation = int(getattr(self, "_op_generation", 0) or 0) + 1
        return self._op_generation

    # ------------------------------------------------------------ SN 占用
    def _start_sn_heartbeat(self) -> None:
        """每 60s 向 IDH 续租一次，避免测试期间被别的工位/租约回收抢走。"""
        if not str(getattr(self, "_reserve_token", "") or ""):
            return
        th = getattr(self, "_sn_hb_thread", None)
        if th is not None and th.is_alive():
            return

        self._sn_heartbeat_stop = False

        def _loop():
            from . import idh_service
            while not self._stop.is_set() and not getattr(
                    self, "_sn_heartbeat_stop", False):
                for _ in range(60):
                    if self._stop.is_set() or getattr(
                            self, "_sn_heartbeat_stop", False):
                        return
                    time.sleep(1)
                tok = str(getattr(self, "_reserve_token", "") or "")
                ds = str(self.cfg.get("current_device_sn") or "")
                if not tok or not ds:
                    return
                try:
                    idh_service.sn_pool_renew(
                        str(self.cfg.get("test_code") or ""), ds, tok)
                except Exception as e:
                    self._log(f"SN 续租失败（等下次重试）: {e}")

        self._sn_hb_thread = threading.Thread(
            target=_loop, daemon=True, name=f"sn-hb-{self.task_id}")
        self._sn_hb_thread.start()

    def _release_sn_token(self, reason: str = "cancel") -> None:
        """任务结束/取消：把未出结果的占用还给池子；已 passed 的会被 IDH 拒绝，忽略。"""
        with self._state_guard():
            tok = str(getattr(self, "_reserve_token", "") or
                      self.cfg.get("reserve_token") or "")
            if not tok:
                return
            ds = str(self.cfg.get("current_device_sn") or "")
            # 先清 token，避免后台清理与 worker finally 并发重复释放
            self._reserve_token = ""
            try:
                self._update(reserve_token="")
            except Exception:
                pass
        t0 = time.monotonic()
        try:
            from . import idh_service
            idh_service.sn_pool_release(
                str(self.cfg.get("test_code") or ""), ds, tok, reason=reason)
            self._log(f"SN 占用已释放：{ds}（{reason}）"
                      f"（{(time.monotonic() - t0) * 1000:.0f}ms）")
        except Exception as e:
            logger.debug("[%s] 释放 SN 占用失败（忽略，%0.0fms）: %s",
                         self.task_id, (time.monotonic() - t0) * 1000, e)

    # ------------------------------------------------------------ 工位串口
    def _station_serial(self) -> dict:
        """取工位绑定的串口（配置管理 → 工位）。未绑定返回 {}，不报错。"""
        try:
            from .production import station_config
        except Exception:
            return {}
        st = None
        no = str(self.cfg.get("station_no") or "").strip()
        if no:
            st = station_config.get_station(no)
        if not st:
            ip = str(self.cfg.get("station_ip") or "").strip()
            for item in station_config.load().get("stations") or []:
                if ip and str(item.get("ip")) == ip:
                    st = item
                    break
        ser = (st or {}).get("serial") or {}
        if not ser.get("enabled", True) or not ser.get("port_id"):
            return {}
        try:
            baud = int(ser.get("baudrate") or 115200)
        except (TypeError, ValueError):
            baud = 115200
        return {"port_id": str(ser["port_id"]), "baudrate": baud}

    def _open_station_serial(self) -> None:
        """任务启动时挂上串口：后面每块板上电都能在 Qt 里直接看启动过程。"""
        ser = self._station_serial()
        if not ser:
            self._update(serial_session="", serial_port="", serial_error="")
            return
        try:
            from .serial_monitor import open_session
            info = open_session(ser["port_id"], ser["baudrate"], watch_boot=True)
        except Exception as e:
            self._log(f"串口监视未开启（{ser['port_id']}）：{e}")
            self._update(serial_session="", serial_port=ser["port_id"],
                         serial_error=str(e)[:300])
            return
        self._serial_session = info["session"]
        self._update(serial_session=self._serial_session,
                     serial_port=ser["port_id"], serial_error="")
        self._log(f"串口监视已开启：{info.get('tty')} @ {info.get('baudrate')}")

    def _ensure_station_serial(self) -> None:
        """每块板子前确保串口会话在：任务跑起来后才绑串口、或转换器重插，都要能自愈。

        以前只在 start() 打开一次，配置晚于任务创建时会一直显示"未绑定串口"。
        """
        sid = str(getattr(self, "_serial_session", "") or
                  self.cfg.get("serial_session") or "")
        if sid:
            try:
                from .serial_monitor import session_alive
                if session_alive(sid):
                    return
            except Exception:
                pass
            # 会话已失效：清掉再重开
            self._serial_session = ""
            self._update(serial_session="")
        self._open_station_serial()

    def _reset_serial_watch(self) -> None:
        """新板子上电前重置启动进度，避免沿用上一块的阶段/失败态。"""
        self._ensure_station_serial()
        sid = str(getattr(self, "_serial_session", "") or "")
        if not sid:
            return
        try:
            from .serial_monitor import reset_watch
            reset_watch(sid)
        except Exception as e:
            self._log(f"重置串口启动进度失败（忽略）: {e}")

    def _close_station_serial(self) -> None:
        sid = str(getattr(self, "_serial_session", "") or
                  self.cfg.get("serial_session") or "")
        if not sid:
            return
        # 先抓最后一段 log 落库：任务因 boot/OEM 失败停止时，这一段就是复盘依据
        tail_text = ""
        try:
            from .serial_monitor import tail as serial_tail
            data = serial_tail(sid, 0)
            tail_text = str(data.get("data") or "")[-8000:]
        except Exception:
            pass
        try:
            from .serial_monitor import close_session
            close_session(sid)
        except Exception:
            pass
        self._serial_session = ""
        try:
            self._update(serial_session="", serial_tail=tail_text)
        except Exception:
            pass

    # ------------------------------------------------------------ 工位互斥
    def _auto_flash(self) -> bool:
        """SM13 产测每轮都要刷机；返工 no_flash 批次一律不刷。"""
        if self._flash_policy() == "no_flash":
            return False
        if self._line() != "SM13":
            return False
        try:
            from .production.flow_manager import load_config
            return bool((load_config().get("uboot") or {}).get(
                "sm13_auto_flash", True))
        except Exception:
            return True

    def _play_prompt(self, ok: bool, fails: list[str]) -> None:
        """工位语音播报：复用产测流程的 audio_prompt（USB/i2s 自动识别）。

        接口循环原来不播报，这里在出结果后入队；播报失败只记日志，不影响测试。
        """
        try:
            from .production import audio_prompt
            flow = {
                "params": {
                    "station_no": str(self.cfg.get("station_no") or ""),
                    "station_id": str(self.cfg.get("station_ip") or ""),
                    "device_ip": str(self.cfg.get("station_ip") or ""),
                },
                "progress": {
                    "error": "\n".join(str(x) for x in (fails or [])),
                    "last_step": str(self.cfg.get("current_step") or ""),
                },
            }
            audio_prompt.play_result(flow, ok)
            self._log(f"语音播报已入队 ok={ok}"
                      f" station={flow['params']['station_no'] or '-'}"
                      f" fails={','.join(fails[:3]) if fails else '-'}")
        except Exception as e:
            self._log(f"语音播报失败（忽略）: {e}")

    def _lease_resource_list(self) -> list[str]:
        ip = str(self.cfg.get("station_ip") or "").strip()
        return [f"station:{ip}"] if ip else []

    def _lease_acquire_or_block(self) -> bool:
        """启动前获取工位租约；冲突返回 False 并写清占用方。"""
        resources = self._lease_resource_list()
        if not resources:
            self._lease_held = False
            self._leased_resources = []
            return True
        # 启动补登记已经拿到同一工位：直接沿用，避免重复 acquire
        if (getattr(self, "_lease_held", False)
                and resources == self._leased_resources):
            return True
        mod = _station_lease_module()
        if mod is None:
            # station_lease 尚未合并：fail-open，不阻塞现场
            self._lease_held = False
            self._leased_resources = []
            return True
        device_ip = str(self.cfg.get("station_ip") or "").strip()
        try:
            try:
                result = mod.acquire(resources, LEASE_KIND_INTERFACE,
                                     self._lease_owner,
                                     ttl=LEASE_TTL_SECONDS,
                                     device_ip=device_ip)
            except TypeError:
                result = mod.acquire(resources, LEASE_KIND_INTERFACE,
                                     self._lease_owner, LEASE_TTL_SECONDS)
        except Exception as e:
            # 租约服务异常不能把循环拦死；记录后按无租约继续
            self._log(f"工位互斥 acquire 异常（忽略，继续启动）: {e}")
            self._lease_held = False
            self._leased_resources = []
            return True
        if not _lease_result_ok(result):
            owner = _lease_owner_text(result) or "未知占用方"
            station = resources[0].split(":", 1)[-1]
            msg = f"工位 {station} 已被 {owner} 占用，接口循环未启动"
            self._update(status="stopped", current_step="station_busy",
                         message=msg, last_error=msg, finished_at=_now())
            self._log(msg)
            return False
        self._lease_held = True
        self._leased_resources = resources
        self._lease_acquire_shared(mod, device_ip)
        return True

    def _lease_shared_resource(self) -> str:
        """接口循环也占用本产品线的 TFTP root（同线多工位共享登记）。"""
        try:
            from .production.flow_manager import product_tftp_dir
            return f"tftp:{product_tftp_dir(self._line()).resolve()}"
        except Exception:
            return ""

    def _lease_acquire_shared(self, mod, device_ip: str = "") -> None:
        fn = getattr(mod, "acquire_shared", None)
        if not callable(fn):
            return
        res = self._lease_shared_resource()
        if not res:
            return
        try:
            fn(res, LEASE_KIND_INTERFACE, self._lease_owner,
               device_ip=device_ip, ttl=LEASE_TTL_SECONDS)
            self._shared_lease = res
        except Exception as e:
            self._log(f"TFTP 共享租约登记异常（忽略）: {e}")

    def _lease_heartbeat_round(self) -> bool:
        """每轮开始续租；工位 IP 变了先释放旧租约再抢新工位。"""
        if not getattr(self, "_lease_held", False):
            return True
        current = self._lease_resource_list()
        if current != self._leased_resources:
            self._lease_release()
            return self._lease_acquire_or_block()
        mod = _station_lease_module()
        if mod is None:
            return True
        try:
            try:
                mod.heartbeat(self._leased_resources, LEASE_KIND_INTERFACE,
                              self._lease_owner)
            except TypeError:
                mod.heartbeat(self._lease_owner)
            if self._shared_lease:
                hb = getattr(mod, "heartbeat_shared", None)
                if callable(hb):
                    hb(self._shared_lease, self._lease_owner,
                       ttl=LEASE_TTL_SECONDS)
        except Exception as e:
            self._log(f"工位互斥 heartbeat 异常（忽略）: {e}")
        return True

    def _lease_release(self) -> None:
        """释放租约（stop/正常结束/异常）；暂停不调用。"""
        resources = list(getattr(self, "_leased_resources", []))
        shared = getattr(self, "_shared_lease", "")
        if not getattr(self, "_lease_held", False):
            return
        self._lease_held = False
        self._leased_resources = []
        self._shared_lease = ""
        mod = _station_lease_module()
        if mod is None:
            return
        try:
            if resources:
                try:
                    mod.release(resources, LEASE_KIND_INTERFACE, self._lease_owner)
                except TypeError:
                    mod.release(self._lease_owner)
            if shared:
                rel = getattr(mod, "release_shared", None)
                if callable(rel):
                    rel(shared, self._lease_owner)
        except Exception as e:
            self._log(f"工位互斥 release 异常（忽略）: {e}")

    # ---------------------------------------------------------------- 预算
    def _budget_done(self, max_cycles: Optional[int] = None) -> bool:
        """本轮预算是否已用完：max_cycles>0 且 current_cycle>=max_cycles。"""
        try:
            mx = int(self.cfg.get("max_cycles") if max_cycles is None else max_cycles) or 0
            cyc = int(self.cfg.get("current_cycle") or 0)
        except (TypeError, ValueError):
            return False
        return bool(mx and cyc >= mx)

    def _budget_error(self, action: str = "恢复") -> str:
        mx = int(self.cfg.get("max_cycles") or 0)
        cyc = int(self.cfg.get("current_cycle") or 0)
        return (f"任务已完成计划轮次（{cyc}/{mx}），不能再{action}；"
                f"如需继续请新建任务，或显式提高 max_cycles 后再{action}")

    # ---------------------------------------------------------------- 控制
    def start(self, message: str = "接口循环任务运行中") -> None:
        if self._thread and self._thread.is_alive():
            return
        # 预算守卫：已完成计划轮次的任务不能再次启动，否则会「领号→烧板→
        # 立刻因 cycle>=max_cycles 停止」，产生有身份无测试的设备。
        if self._budget_done():
            raise ValueError(self._budget_error("启动"))
        # 工位互斥：拿不到 station:<ip> 就不启动，状态里写明占用方
        if not self._lease_acquire_or_block():
            return
        self._stop.clear()
        self._pause.clear()
        self._resume.clear()
        self._stop_requested = False
        self._sn_heartbeat_stop = False
        self._tftp_allow_ident = None
        # 服务重启/暂停恢复后内存 token 从 DB 还原：重新拉起 60s 续租心跳
        try:
            self._start_sn_heartbeat()
        except Exception:
            pass
        # 返工 no_flash：启动 worker / 打开 TFTP 前先隔离当前工位旧 oem_<IP>.bin
        try:
            self._quarantine_station_oem()
        except Exception as e:
            logger.debug("[%s] OEM 隔离异常（忽略）: %s", self.task_id, e)
        self._update(status="running", message=message,
                     finished_at=None, last_error="", consecutive_failures=0,
                     serial_tail="")  # 新的一轮不复用上一轮的最后 log
        self._ensure_station_serial()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f"if-loop-{self.task_id}")
        self._thread.start()

    def _reset_failed_run(self) -> None:
        """失败后恢复：清掉上一轮失败记录，详情页从零重新显示。"""
        con = _db()
        try:
            con.execute("DELETE FROM interface_loop_runs WHERE task_id=?",
                        (self.task_id,))
            con.commit()
        finally:
            con.close()
        self._current_test_id = ""
        self._update(current_test_id="", current_step="starting",
                     last_result="", last_error="", current_cycle=0,
                     total_pass=0, total_fail=0, consecutive_failures=0,
                     message="已恢复，重新开始")

    def pause(self) -> dict:
        t0 = time.monotonic()
        with self._state_guard():
            # stop/resume 后台进行中不允许把状态改回 pausing/paused
            if str(self.cfg.get("status") or "") == "starting":
                return self.manager.get(self.task_id) or {}
            self._resume.clear()
            self._pause.set()
            st = str(self.cfg.get("status") or "")
            cleanup = str(getattr(self, "_stop_cleanup_state", "")
                          or self.cfg.get("stop_cleanup_state") or "")
            if st == "stopped" and cleanup.startswith("pending:"):
                self._log(f"pause 幂等命中（stop 清理中 {cleanup}），直接返回")
                return self.manager.get(self.task_id) or {}
            status = "pausing" if self._thread and self._thread.is_alive() else "paused"
            self._update(pause_requested=1,
                         status="paused" if st == "paused" else status,
                         message=("当前测试完成后暂停"
                                  if st != "paused" and status == "pausing"
                                  else "已暂停"))
        self._log(f"pause 响应耗时 {(time.monotonic() - t0) * 1000:.1f}ms")
        return self.manager.get(self.task_id) or {}

    def refresh_work_order(self) -> None:
        """从工单平台刷新测试项和 OEM 配置（创建/恢复任务时调用）。"""
        code = str(self.cfg.get("test_code") or "").strip()
        wo = str(self.cfg.get("wo_no") or "").strip()
        if not code:
            return
        try:
            from . import idh_service
            order = idh_service.fetch_work_order(wo, code)
        except Exception as e:
            self._log(f"刷新工单测试项/OEM 失败（沿用本地配置）: {e}")
            return
        changes = {}
        opts = order.get("test_options") or {}
        if opts:
            self.cfg["test_options"] = opts
            changes["test_options"] = json.dumps(opts, ensure_ascii=False)
            self._log("工单测试项已刷新: "
                      f"{sum(1 for v in opts.values() if v)} 项启用")
        oem = order.get("oem_config") or {}
        if oem:
            self.cfg["oem_config"] = oem
            changes["oem_config"] = json.dumps(oem, ensure_ascii=False)
        if changes:
            self._update(**changes)

    def refresh_station_config(self) -> bool:
        """恢复时重新读取工位配置（配置管理里的工位号/IP），IP 变了立刻生效。

        任务创建后现场可能改了「配置管理 → 工位 IP」；恢复时按 station_no
        取最新 IP，更新任务并返回 True，让后续检查/生成 OEM 落到新工位。
        """
        try:
            from .production import station_config
        except Exception:
            return False
        cfg = self.cfg
        no = str(cfg.get("station_no") or "").strip()
        st = station_config.get_station(no) if no else None
        if st is None:
            # 没有 station_no（旧任务）时按旧 IP 反查工位号
            old_ip = str(cfg.get("station_ip") or "").strip()
            for item in station_config.load().get("stations") or []:
                if str(item.get("ip") or "").strip() == old_ip:
                    st = item
                    break
        if not st:
            return False
        new_ip = str(st.get("ip") or "").strip()
        old_ip = str(cfg.get("station_ip") or "").strip()
        changed = bool(new_ip and new_ip != old_ip)
        updates = {}
        if new_ip and new_ip != old_ip:
            updates["station_ip"] = new_ip
        if str(st.get("no") or "").strip() and str(st.get("no")) != str(cfg.get("station_no") or ""):
            updates["station_no"] = str(st.get("no"))
        if st.get("name") and st.get("name") != cfg.get("name"):
            updates["name"] = st.get("name")
        if updates:
            self._update(**updates)
            cfg.update(updates)
        if changed:
            self._log(f"恢复时刷新工位配置：IP {old_ip} → {new_ip}")
            # 工位 IP 变更：返工 no_flash 立刻隔离新工位旧 oem_<IP>.bin
            try:
                self._quarantine_station_oem()
            except Exception as e:
                logger.debug("[%s] OEM 隔离异常（忽略）: %s", self.task_id, e)
        return changed

    def _restore_inflight_item_on_resume(self) -> None:
        """服务重启后内存 _retry_item/_prefetched_item 丢失：按 DB 当前 SN 还原。

        - 失败暂停（last_result=fail / waiting_retry）：恢复时继续用 current_device_sn；
        - PASS 后预取等待换板（waiting_unplug/waiting_plug）：还原预取的下一号；
        - 仅生产单（IDH reserve token 语义）；返工单保持原有 claim 流程。
        不发起网络请求，只读本地工单快照；找不到条目则保持原行为由 _claim_item 领取。
        """
        if self._is_rework():
            return
        if getattr(self, "_retry_item", None) or getattr(self, "_prefetched_item", None):
            return
        ds = str(self.cfg.get("current_device_sn") or "").strip()
        if not ds:
            return
        if ds == str(self.cfg.get("last_passed_sn") or "").strip():
            return
        step = str(self.cfg.get("current_step") or "")
        last = str(self.cfg.get("last_result") or "").lower()
        status = str(self.cfg.get("status") or "")
        is_prefetch = step in ("waiting_unplug", "waiting_plug")
        is_retry = (last == "fail" or step == "waiting_retry"
                    or (not is_prefetch and status in ("paused", "pausing")
                        and step != "waiting_sn"))
        if not (is_retry or is_prefetch):
            return
        try:
            from . import idh_service
            snap = idh_service.get_work_order_snapshot(
                str(self.cfg.get("test_code") or "").strip(),
                str(self.cfg.get("wo_no") or "").strip())
        except Exception:
            snap = {}
        item = None
        for it in snap.get("items") or []:
            if not isinstance(it, dict):
                continue
            cand = str(it.get("device_sn") or it.get("sn") or "").strip()
            if cand == ds:
                item = {
                    "device_sn": ds,
                    "sn": str(it.get("sn") or ds).strip(),
                    "mac0": str(it.get("mac0") or "").strip(),
                    "mac1": str(it.get("mac1") or "").strip(),
                }
                break
        if item is None:
            item = {"device_sn": ds, "sn": ds, "mac0": "", "mac1": ""}
        if is_prefetch:
            self._prefetched_item = item
            self._log(f"服务重启恢复：还原预取 Device SN={ds}")
        else:
            self._retry_item = item
            self._log(f"服务重启恢复：还原失败重试 Device SN={ds}")

    def _regenerate_oem_on_resume(self) -> None:
        """失败停止/手动停止后恢复：按最新工单与产品配置重新生成 oem_<IP>.bin。

        先按当前 Device SN 去最新工单快照里找对应条目（SN/MAC/设备字段），
        找不到再按顺序领取；工单平台/配置刷新后的新内容会写进 OEM。
        """
        try:
            item = None
            cur = str(self.cfg.get("current_device_sn") or "").strip()
            code = str(self.cfg.get("test_code") or "").strip()
            wo = str(self.cfg.get("wo_no") or "").strip()
            if cur and code:
                try:
                    from . import idh_service
                    items = idh_service._work_order_claim_items(code, wo)
                    item = next((x for x in items
                                 if str(x.get("device_sn") or "") == cur), None)
                except Exception as e:
                    self._log(f"恢复时读取工单条目失败（回退重新领取）: {e}")
                    item = None
            if item is None:
                # 重启后内存还原的当前/预取 SN 优先，绝不因快照缺失就重新领新号
                item = (getattr(self, "_retry_item", None)
                        or getattr(self, "_prefetched_item", None))
            if item is None:
                item = self._claim_item()
            if not item:
                self._log("恢复时重新生成 OEM 跳过：工单没有可用 Device SN")
                return
            self._update(current_device_sn=item["device_sn"],
                         claim_key=str(item.get("claim_key") or ""),
                         current_ref_sn=str(item.get("ref_device_sn") or ""))
            self._write_oem_item(item)
            self._log(f"恢复时已重新生成 OEM：Device SN={item['device_sn']}")
        except Exception as e:
            self._log(f"恢复时重新生成 OEM 失败: {e}")

    def _claim_status(self, device_sn: str) -> str:
        ds = self._claim_key_for(device_sn)
        code = str(self.cfg.get("test_code") or "").strip()
        if not ds or not code:
            return ""
        try:
            from . import idh_service
            return idh_service.get_work_order_sn_claim_status(
                code, ds, self.task_id)
        except Exception:
            return ""

    def _mark_sn_burned(self, device_sn: str) -> None:
        """OEM 回读确认写入后，把 claim 置 burned，防止停止/删除时被释放。"""
        ds = str(device_sn or "").strip()
        if not ds:
            return
        self._burned_sn = ds
        code = str(self.cfg.get("test_code") or "").strip()
        if not code:
            return
        try:
            from . import idh_service
            idh_service.set_work_order_sn_claim(
                code, self._claim_key_for(ds), self.task_id, "burned")
        except Exception as e:
            self._log(f"标记 SN {ds} 已烧录失败（停止时将按保守策略保留）: {e}")

    def _is_sn_burned(self, device_sn: str, *,
                      read_timeout: Optional[float] = None,
                      exec_timeout: Optional[float] = None) -> bool:
        """确认当前 SN 是否可能已经烧进设备。

        只有能明确证明“这块板当前的 DEVICE_SN 不是该 SN，且本轮没有看到
        OEM 被 TFTP 拉取”时才返回 False；其余情况一律按已烧录/不确定保留。
        后台停止清理传入收紧后的 SSH 预算（建连+读 OEM 总计 <= 2s）。
        """
        ds = str(device_sn or "").strip()
        if not ds:
            return False
        if getattr(self, "_burned_sn", "") == ds:
            return True

        status = self._claim_status(ds)
        if status in ("burned", "passed"):
            return True
        step = str(self.cfg.get("current_step") or "")
        last = str(self.cfg.get("last_result") or "").lower()
        if status == "failed" and last in ("pass", "fail") and step != "oem_failed":
            # 已经跑到测试阶段，说明 OEM 检查已通过
            return True
        if (not status and last == "pass"
                and str(self.cfg.get("last_passed_sn") or "") == ds):
            return True

        if getattr(self, "_oem_transfer_active", False):
            self._log("OEM 传输仍在进行中，无法确认未烧录，保留 SN claim")
            return True
        if getattr(self, "_oem_transfer_seen", False):
            self._log("本轮已真实发出 OEM DATA，无法确认未烧录，保留 SN claim")
            return True

        # 最后的确认手段：读设备当前 DEVICE_SN（停止清理收紧 SSH 总预算）
        ip = str(self.cfg.get("station_ip") or "").strip()
        ssh_timeout = float(read_timeout or SSH_PROBE_TIMEOUT)
        t0 = time.monotonic()
        try:
            svc = get_oem_service()

            def _read():
                try:
                    return svc.read_device_oem(
                        ip, timeout=max(1, int(ssh_timeout)),
                        require_fields=False,
                        exec_timeout=exec_timeout or ssh_timeout)
                except TypeError:
                    # 兼容只接受 timeout/require_fields 的旧实现/单测替身
                    return svc.read_device_oem(
                        ip, timeout=max(1, int(ssh_timeout)),
                        require_fields=False)

            if exec_timeout:
                # 后台停止清理路径：总预算硬上限 2s，超时/读不到按“已烧录保留”
                box = {}

                def _worker():
                    try:
                        box["oem"] = _read()
                    except Exception as exc:      # noqa: BLE001
                        box["err"] = exc

                th = threading.Thread(target=_worker, daemon=True,
                                      name=f"if-sn-probe-{self.task_id}")
                th.start()
                th.join(timeout=2.0)
                if th.is_alive():
                    self._log("回读设备 DEVICE_SN 超时（>2s，按已烧录保留 claim）")
                    return True
                if "err" in box:
                    raise box["err"]
                oem = box.get("oem") or {}
            else:
                oem = _read()
        except Exception as e:
            self._log(f"确认 SN 是否已烧录失败（{(time.monotonic() - t0) * 1000:.0f}ms，"
                      f"按已烧录保留 claim）: {e}")
            return True
        self._log(f"回读设备 DEVICE_SN 耗时 {(time.monotonic() - t0) * 1000:.0f}ms")
        actual = str(oem.get("sn1") or "").strip()
        read_ok = bool(oem.get("read_ok"))
        if read_ok and actual and actual == ds:
            self._mark_sn_burned(ds)
            return True
        if read_ok and actual:
            self._log(f"设备当前 DEVICE_SN={actual}，与 {ds} 不同，"
                      "确认本 SN 未烧录")
            return False
        if read_ok and not actual:
            self._log("OEM 可读但设备没有 DEVICE_SN，确认本 SN 未烧录")
            return False
        self._log("OEM 读取失败或为空，无法确认未烧录，按已烧录保留 claim")
        return True

    def _spawn_stop_cleanup(self, payload: dict, gen: int,
                            outbox_id: Optional[int] = None) -> None:
        """请求线程调用：outbox 落库 + 起后台线程（同任务并发点击只跑一次）。"""
        with self._bg_guard():
            th = getattr(self, "_bg_stop_thread", None)
            if th is not None and th.is_alive():
                return
            row_id = outbox_id
            if row_id is None:
                try:
                    row_id = _outbox_add(self.task_id, "stop_cleanup", payload)
                except Exception as e:
                    self._log(f"stop 清理写入 outbox 失败（仍执行后台清理）: {e}")
            th = threading.Thread(
                target=self._stop_cleanup_worker,
                args=(payload, gen, row_id),
                daemon=True, name=f"if-stop-bg-{self.task_id}")
            self._bg_stop_thread = th
            th.start()

    def _stop_cleanup_worker(self, payload: dict, gen: int,
                             outbox_id: Optional[int]) -> None:
        try:
            # 依次消费 outbox 里该任务所有 pending 行（顺序执行，幂等）
            while True:
                row_gen = int(payload.get("generation") or gen or 0)
                try:
                    self._run_stop_cleanup_steps(payload, row_gen)
                    if outbox_id:
                        try:
                            _outbox_update(outbox_id, "done")
                        except Exception:
                            pass
                except Exception as e:
                    self._log(f"stop 后台清理异常: {e}")
                    if outbox_id:
                        try:
                            _outbox_update(outbox_id, "failed", str(e),
                                           bump_attempts=True)
                        except Exception:
                            pass
                try:
                    rows = _outbox_pending_for_task(self.task_id, "stop_cleanup")
                except Exception:
                    rows = []
                if not rows:
                    return
                row = rows[0]
                payload = _outbox_payload(row)
                outbox_id = int(row["id"])
                gen = row_gen
        finally:
            with self._bg_guard():
                if getattr(self, "_bg_stop_thread", None) is threading.current_thread():
                    self._bg_stop_thread = None

    def _run_stop_cleanup_steps(self, payload: dict, gen: int) -> None:
        """后台顺序执行停止清理（不阻塞 stop API 请求线程）。"""
        with self._bg_guard():
            t_all = time.monotonic()
            steps: list[str] = []

            def _step_t(name: str, t0: float) -> float:
                now = time.monotonic()
                steps.append(f"{name}={(now - t0) * 1000.0:.0f}ms")
                return now

            def _superseded() -> bool:
                # 新操作（resume/再次 stop）已接管：放弃剩余破坏性清理，避免
                # 在恢复过程中释放刚重新占用的 claim/SN。
                return int(getattr(self, "_op_generation", 0) or 0) != gen

            if _superseded():
                self._log("stop 后台清理被新操作接管，跳过")
                return
            # 1) 中止正在运行的接口测试（短超时）
            tid = str(payload.get("test_id") or "")
            if tid:
                t0 = time.monotonic()
                try:
                    httpx.post(f"{API_BASE}/tests/{tid}/stop",
                               params={"reason": "aborted"},
                               timeout=STOP_TEST_HTTP_TIMEOUT)
                except Exception:
                    pass
                _step_t("abort_test", t0)

            release_claim = bool(payload.get("release_claim", True))
            ds = str(payload.get("device_sn") or "").strip()
            code = str(payload.get("test_code") or "").strip()
            key = str(payload.get("claim_key") or "").strip() or ds
            last_passed = str(payload.get("last_passed_sn") or "").strip()
            # keep=True：已烧录/不确定（读不到也按已烧录）→ claim 与 IDH pool 占用都保留
            keep: Optional[bool] = None

            if _superseded():
                self._log("stop 后台清理被新操作接管，停止剩余步骤")
                return
            # 2) DEVICE_SN 读取 + 当前 claim 释放（不确认未烧录就保留）
            if release_claim and ds:
                t0 = time.monotonic()
                try:
                    keep = self._is_sn_burned(
                        ds, read_timeout=STOP_SN_CHECK_TIMEOUT,
                        exec_timeout=STOP_SN_CHECK_TIMEOUT)
                except Exception as e:
                    self._log(f"确认 SN 是否已烧录异常（按已烧录保留 claim）: {e}")
                    keep = True
                _step_t("burn_check", t0)
                t0 = time.monotonic()
                if keep:
                    self._log(f"停止时保留 SN {ds} 的 claim（已烧录或无法确认未烧录）")
                elif _superseded():
                    self._log("stop 后台清理被新操作接管，不释放当前 SN claim")
                else:
                    self._log(f"停止时确认 SN {ds} 未烧录，释放 claim")
                    try:
                        from . import idh_service
                        idh_service.release_work_order_sn_claim(code, key, self.task_id)
                    except Exception as e:
                        self._log(f"释放当前 SN claim 失败: {e}")
                _step_t("claim_release", t0)

            if _superseded():
                self._log("stop 后台清理被新操作接管，停止剩余步骤")
                return
            # 3) 预取未烧录的下一号：任务停止时直接释放；已 PASS/burned 保留
            if release_claim:
                t0 = time.monotonic()
                prefetched = payload.get("prefetched")
                if isinstance(prefetched, dict) and prefetched:
                    next_ds = str(prefetched.get("device_sn") or "").strip()
                    if next_ds and next_ds != last_passed:
                        next_key = (str(prefetched.get("claim_key") or "").strip()
                                    or next_ds)
                        try:
                            from . import idh_service
                            st = idh_service.get_work_order_sn_claim_status(
                                code, next_key, self.task_id)
                            if st not in ("passed", "burned"):
                                self._log(
                                    f"停止时释放未烧录的预取 SN {next_ds} 的 claim")
                                idh_service.release_work_order_sn_claim(
                                    code, next_key, self.task_id)
                        except Exception as e:
                            self._log(f"释放预取 SN claim 失败: {e}")
                try:
                    self._prefetched_item = None
                except Exception:
                    pass
                _step_t("release_prefetched", t0)

            if _superseded():
                self._log("stop 后台清理被新操作接管，停止剩余步骤")
                return
            # 4) IDH SN 占用释放（收紧 HTTP/限流预算）
            #    与 claim 同一原则：已烧录/不确定时不得释放 pool 占用（保持
            #    reserved，由 IDH 租约到期回收或人工处置），避免 SN 被重复领用。
            if release_claim:
                t0 = time.monotonic()
                tok = str(payload.get("reserve_token") or "")
                if tok and not str(getattr(self, "_reserve_token", "")
                                   or self.cfg.get("reserve_token") or ""):
                    self._reserve_token = tok
                if keep is True:
                    self._log(f"停止时保留 SN {ds} 的 IDH pool 占用"
                              "（已烧录或无法确认未烧录，不调用 sn_pool_release）")
                elif _superseded():
                    self._log("stop 后台清理被新操作接管，跳过 SN 占用释放")
                else:
                    try:
                        from . import idh_service
                        with idh_service.request_budget(
                                timeout=STOP_IDH_TIMEOUT, max_wait=0.5):
                            self._release_sn_token("cancel")
                    except Exception as e:
                        self._log(f"释放 SN 占用异常（忽略）: {e}")
                _step_t("release_sn_token", t0)

            if _superseded():
                self._log("stop 后台清理被新操作接管，停止剩余步骤")
                return
            # 5) 停 DUT 心跳 agent（SSH 收紧）
            t0 = time.monotonic()
            try:
                try:
                    self._stop_dut_heartbeat(ssh_timeout=STOP_HEARTBEAT_SSH_TIMEOUT)
                except TypeError:
                    self._stop_dut_heartbeat()
            except Exception as e:
                self._log(f"停 DUT 心跳异常（忽略）: {e}")
            _step_t("stop_heartbeat", t0)

            if _superseded():
                self._log("stop 后台清理被新操作接管，停止剩余步骤")
                return
            # 6) TFTP 释放（本地文件/服务操作，同样放后台）
            t0 = time.monotonic()
            try:
                self._release_tftp()
            except Exception as e:
                self._log(f"释放 TFTP 异常（忽略）: {e}")
            _step_t("release_tftp", t0)

            # 7) 后台完成：更新最终状态（若期间被 resume 新请求接管则不覆盖）
            cleanup_state = "done:1" if release_claim else "done:0"
            try:
                if int(getattr(self, "_op_generation", 0) or 0) == gen:
                    with self._state_guard():
                        self._stop_cleanup_state = cleanup_state
                        self._update(
                            status="stopped", message="已停止",
                            current_step="stopped", current_test_id="",
                            stop_cleanup_state=cleanup_state)
                else:
                    self._stop_cleanup_state = cleanup_state
                    self._update(stop_cleanup_state=cleanup_state)
            except Exception:
                pass
            total_ms = (time.monotonic() - t_all) * 1000.0
            self._log("stop 后台清理完成（gen=%s total=%.0fms: %s）"
                      % (gen, total_ms, " ".join(steps)))

    def resume_sync(self, max_cycles: Optional[int] = None,
                    timeout: float = BG_JOIN_TIMEOUT) -> dict:
        """测试/内部兼容：恢复并等待后台步骤完成。"""
        out = self.resume(max_cycles=max_cycles)
        self._wait_background(timeout=timeout)
        return out

    def stop_sync(self, release_claim: bool = True,
                  timeout: float = BG_JOIN_TIMEOUT) -> dict:
        """测试/内部兼容：停止并等待后台清理完成。"""
        out = self.stop(release_claim=release_claim)
        self._wait_background(timeout=timeout)
        return out

    def _wait_background(self, timeout: float = BG_JOIN_TIMEOUT) -> None:
        """等待 stop 清理 / resume 恢复后台线程结束（测试与删除前收口用）。"""
        deadline = time.monotonic() + max(0.0, float(timeout))
        ths = []
        th = getattr(self, "_bg_stop_thread", None)
        if th is not None and th is not threading.current_thread():
            ths.append(th)
        rth = getattr(self, "_bg_resume_thread", None)
        if rth is not None and rth is not threading.current_thread():
            ths.append(rth)
        for th in ths:
            remain = deadline - time.monotonic()
            if remain <= 0:
                break
            try:
                th.join(timeout=remain)
            except Exception:
                pass

    def resume(self, max_cycles: Optional[int] = None) -> dict:
        # 准入：已完成计划轮次的任务默认拒绝恢复（409），避免「领号→烧板→立即停」。
        # 允许显式提高 max_cycles 后恢复（产品确需继续跑的场景）。
        if max_cycles is not None:
            try:
                new_max = int(max_cycles)
            except (TypeError, ValueError):
                raise ValueError("max_cycles 必须是正整数")
            cyc = int(self.cfg.get("current_cycle") or 0)
            if new_max <= cyc:
                raise ValueError(
                    f"max_cycles 必须大于已完成轮次 {cyc}（收到 {new_max}）")
            self._update(max_cycles=new_max)
            self._log(f"恢复前提高计划轮次：max_cycles={new_max}（已完成 {cyc}）")
        elif self._budget_done():
            raise ValueError(self._budget_error("恢复"))

        t_req = time.monotonic()
        with self._state_guard():
            status = str(self.cfg.get("status") or "")
            rth = getattr(self, "_bg_resume_thread", None)
            # 幂等：正在恢复（starting 且后台恢复线程存活）或恢复中重复点击，
            # 直接返回当前状态，不重复刷新/不重复 claim。
            if status == "starting" and rth is not None and rth.is_alive():
                self._log("resume 幂等命中（后台恢复中），直接返回")
                return self.manager.get(self.task_id) or {}
            was_stopped = bool(status == "stopped" or self._stop.is_set())
            gen = self._bump_op_generation()
            self._resume_requested_gen = gen
            self._resume_was_stopped = was_stopped
            self._stop_cleanup_state = ""
            self._log("resume 请求受理：状态先落 starting，后台刷新工单/OEM")
            self._update(status="starting", current_step="starting",
                         message="正在恢复（后台刷新工单/OEM…）",
                         pause_requested=0, stop_cleanup_state="")
            if rth is not None and rth.is_alive():
                self._resume_again = True
                snap = self.manager.get(self.task_id) or {}
                self._log(f"resume 请求受理耗时 {(time.monotonic() - t_req) * 1000:.1f}ms")
                return snap
            self._resume_again = False
            snap = self.manager.get(self.task_id) or {}
            th = threading.Thread(
                target=self._resume_bg_worker, args=(gen, was_stopped),
                daemon=True, name=f"if-resume-bg-{self.task_id}")
            self._bg_resume_thread = th
            th.start()
        self._log(f"resume 请求受理耗时 {(time.monotonic() - t_req) * 1000:.1f}ms")
        return snap

    def _resume_bg_worker(self, gen: int, was_stopped: bool) -> None:
        while True:
            try:
                self._run_resume_bg_steps(gen, was_stopped)
            except Exception as e:
                self._log(f"resume 后台恢复异常: {e}")
                try:
                    if int(getattr(self, "_op_generation", 0) or 0) == gen:
                        with self._state_guard():
                            self._update(
                                status="paused" if not was_stopped else "stopped",
                                current_step="error",
                                message=f"恢复失败：{e}", last_error=str(e))
                except Exception:
                    pass
            with self._bg_guard():
                if not getattr(self, "_resume_again", False):
                    rth = getattr(self, "_bg_resume_thread", None)
                    if rth is threading.current_thread():
                        self._bg_resume_thread = None
                    return
                self._resume_again = False
                gen = int(getattr(self, "_resume_requested_gen", gen) or gen)
                was_stopped = bool(getattr(self, "_resume_was_stopped", was_stopped))

    def _run_resume_bg_steps(self, gen: int, was_stopped: bool) -> None:
        with self._bg_guard():
            t_all = time.monotonic()
            steps: list[str] = []

            def _step_t(name: str, t0: float) -> float:
                now = time.monotonic()
                steps.append(f"{name}={(now - t0) * 1000.0:.0f}ms")
                return now

            def _cancelled() -> bool:
                return int(getattr(self, "_op_generation", 0) or 0) != gen

            # 恢复时重新拉工单和工位配置（IDH 请求收紧到后台预算）
            t0 = time.monotonic()
            try:
                from . import idh_service
                with idh_service.request_budget(
                        timeout=RESUME_IDH_TIMEOUT, max_wait=0.5):
                    self.refresh_work_order()
            except Exception as e:
                self._log(f"恢复时刷新工单异常（沿用本地配置）: {e}")
            _step_t("refresh_work_order", t0)
            if _cancelled():
                return

            t0 = time.monotonic()
            ip_changed = False
            try:
                ip_changed = bool(self.refresh_station_config())
            except Exception as e:
                self._log(f"恢复时刷新工位配置异常（忽略）: {e}")
            _step_t("refresh_station_config", t0)

            # 重启后内存 _retry_item/_prefetched_item 丢失：按 DB 当前 SN 还原，
            # 必须在 _reset_failed_run 清空 last_result/current_step 之前执行。
            t0 = time.monotonic()
            try:
                self._restore_inflight_item_on_resume()
            except Exception as e:
                self._log(f"恢复时还原在途 SN 失败（忽略）: {e}")
            _step_t("restore_inflight", t0)

            # 暂停/重启期间租约没有续租：恢复时 best-effort 续一次（仍有效则延
            # 长 lease_until，已过期则记录告警，不在此处换号）
            tok_now = str(getattr(self, "_reserve_token", "")
                          or self.cfg.get("reserve_token") or "").strip()
            ds_now = str(self.cfg.get("current_device_sn") or "").strip()
            if tok_now and ds_now:
                t0 = time.monotonic()
                try:
                    from . import idh_service
                    with idh_service.request_budget(
                            timeout=RESUME_IDH_TIMEOUT, max_wait=0.5):
                        idh_service.sn_pool_renew(
                            str(self.cfg.get("test_code") or ""),
                            ds_now, tok_now)
                    self._log(f"恢复时续租 SN 占用成功：{ds_now}")
                except Exception as e:
                    self._log(f"[WARN] 恢复时续租 SN 占用失败（{ds_now}）：{e}；"
                              "若租约已过期需人工确认该 SN 状态")
                _step_t("renew_sn_token", t0)

            # 上一轮失败后恢复：视为重新开始，先清空失败状态和历史记录
            failed = (str(self.cfg.get("last_result") or "").lower() == "fail"
                      or str(self.cfg.get("current_step") or "") == "failed")
            t0 = time.monotonic()
            if failed:
                self._reset_failed_run()
            _step_t("reset_failed_run", t0)

            no_flash_rework = self._is_rework() and self._flash_policy() == "no_flash"
            self._tftp_allow_ident = threading.get_ident()
            t0 = time.monotonic()
            try:
                if no_flash_rework:
                    try:
                        self._quarantine_station_oem()
                    except Exception as e:
                        logger.debug("[%s] OEM 隔离异常（忽略）: %s", self.task_id, e)
                else:
                    try:
                        self._ensure_tftp()
                    except Exception as e:
                        self._log(f"恢复时打开 TFTP 失败: {e}")
                _step_t("tftp_prepare", t0)
                t0 = time.monotonic()
                # 失败停止、人工停止或工位 IP 变更后恢复：重新生成 oem_<IP>.bin
                if (failed or was_stopped or ip_changed) and not no_flash_rework:
                    try:
                        from . import idh_service
                        with idh_service.request_budget(
                                timeout=RESUME_IDH_TIMEOUT, max_wait=0.5):
                            self._regenerate_oem_on_resume()
                    except Exception as e:
                        self._log(f"恢复时重新生成 OEM 异常（忽略）: {e}")
                _step_t("regenerate_oem", t0)
            finally:
                self._tftp_allow_ident = None
            if _cancelled():
                return

            self._pause.clear()
            self._resume.set()
            # 旧线程可能正在退出（stop 后还没走到 finally）：先等它结束再清 _stop
            # 重新起线程，否则线程看到 _stop 直接退出，任务会卡在 running 且不写 OEM。
            old = self._thread
            if self._stop.is_set() and old and old.is_alive() and                     old is not threading.current_thread():
                t0 = time.monotonic()
                old.join(timeout=5)
                _step_t("join_old_worker", t0)
            if _cancelled():
                return
            t0 = time.monotonic()
            if self._stop.is_set() or not self._thread or not self._thread.is_alive():
                self._stop.clear()
                self.start(message="已恢复，重新开始")
            else:
                self._stop_requested = False
                self._update(status="running", pause_requested=0, message="已恢复")
            _step_t("start_worker", t0)
            total_ms = (time.monotonic() - t_all) * 1000.0
            self._log("resume 后台恢复完成（gen=%s total=%.0fms: %s）"
                      % (gen, total_ms, " ".join(steps)))

    def stop(self, release_claim: bool = True) -> dict:
        # 先标记“人工停止”，worker 后续任何 paused/running 写入都会被忽略
        with self._state_guard():
            self._stop_requested = True
            self._stop.set()
            self._resume.set()
            self._sn_heartbeat_stop = True
            cur_status = str(self.cfg.get("status") or "")
            cleanup_state = str(getattr(self, "_stop_cleanup_state", "")
                                or self.cfg.get("stop_cleanup_state") or "")
            # 重复点击/已由 stop 清理完成：幂等直接返回，不再重复释放
            if cur_status == "stopped" and cleanup_state.startswith(("pending:", "done:")):
                try:
                    self._lease_release()
                except Exception:
                    pass
                self._log(f"stop 幂等命中（{cleanup_state}），直接返回")
                return self.manager.get(self.task_id) or {}

            tid = str(getattr(self, "_current_test_id", "")
                      or self.cfg.get("current_test_id") or "")
            prefetched = getattr(self, "_prefetched_item", None)
            prefetched_snap = dict(prefetched) if isinstance(prefetched, dict) else None
            tok = str(getattr(self, "_reserve_token", "")
                      or self.cfg.get("reserve_token") or "")
            payload = {
                "release_claim": bool(release_claim),
                "test_id": tid,
                "device_sn": str(self.cfg.get("current_device_sn") or "").strip(),
                "claim_key": str(self.cfg.get("claim_key") or "").strip(),
                "test_code": str(self.cfg.get("test_code") or "").strip(),
                "station_ip": str(self.cfg.get("station_ip") or "").strip(),
                "last_passed_sn": str(self.cfg.get("last_passed_sn") or "").strip(),
                "reserve_token": tok,
                "prefetched": prefetched_snap,
                "cfg": {str(k): v for k, v in dict(self.cfg).items()},
            }
            gen = self._bump_op_generation()
            payload["generation"] = gen
            state = f"pending:{1 if release_claim else 0}"
            self._stop_cleanup_state = state
            t_req = time.monotonic()
            # 注意：reserve_token 留给后台按“未烧录确认”结果决定是否释放，
            # 已烧录/不确定时保留 pool 占用，不提前清空。
            self._update(status="stopped", message="已停止（后台清理中）",
                         finished_at=_now(), current_step="stopped",
                         current_test_id="",
                         stop_cleanup_state=state)
            # 人工停止立即释放工位，避免工位被占用到 worker 退出
            try:
                self._lease_release()
            except Exception:
                pass
            snap = self.manager.get(self.task_id) or {}
            self._spawn_stop_cleanup(payload, gen)
            elapsed_ms = (time.monotonic() - t_req) * 1000.0
            self._log(f"stop 请求受理：status=stopped 耗时 {elapsed_ms:.1f}ms（后台清理）")
        return snap

    def delete(self) -> None:
        """删除任务并清空本任务的运行数据（不可恢复）。"""
        self.stop()
        # 先等停止后台清理（claim 判定/释放、SN 占用、TFTP）完成再删行，
        # 否则删除会早于「确认未烧录」导致误删已烧录 claim。
        try:
            self._wait_background()
        except Exception:
            pass
        con = _db()
        try:
            con.execute("DELETE FROM interface_loop_runs WHERE task_id=?",
                        (self.task_id,))
            # 已经测试过（pass/fail）或 OEM 已确认烧录（burned）的 claim 必须保留，
            # 删除任务也不能把 SN 放回去复用。oem_failed 只释放未烧录的 claim。
            keep_claims = (
                str(self.cfg.get("last_result") or "").lower() in ("pass", "fail")
                and str(self.cfg.get("current_step") or "") != "oem_failed")
            allowed = ("passed", "burned", "failed") if keep_claims else ("passed", "burned")
            try:
                con.execute(
                    "DELETE FROM interface_loop_sn_claims WHERE task_id=? "
                    f"AND status NOT IN ({','.join('?' for _ in allowed)})",
                    (self.task_id, *allowed))
            except Exception:
                pass  # 老库可能还没有 claim 表
            con.execute("DELETE FROM interface_loop_tasks WHERE id=?",
                        (self.task_id,))
            con.commit()
        finally:
            con.close()

    def mark_defective(self) -> None:
        """标记当前产品不良：当前 SN claim 置 defective，不再复用；停止任务。"""
        ds = str(self.cfg.get("current_device_sn") or "").strip()
        code = str(self.cfg.get("test_code") or "").strip()
        if ds and code:
            try:
                from . import idh_service
                idh_service.set_work_order_sn_claim(
                    code, self._claim_key_for(ds), self.task_id, "defective")
            except Exception as e:
                self._log(f"标记 SN {ds} 不良失败: {e}")
        self.stop(release_claim=False)
        self._log(f"已标记产品不良: SN={ds}")

    def _wait_if_paused(self) -> bool:
        if not self._pause.is_set():
            return not self._stop.is_set()
        self._update(status="paused", message="已暂停")
        self._log("任务暂停，等待恢复")
        self._resume.wait()
        if self._stop.is_set():
            return False
        self._pause.clear()
        self._update(status="running", pause_requested=0, message="已恢复")
        return True

    def _sleep(self, seconds: float) -> bool:
        end = time.time() + max(0, seconds)
        while time.time() < end:
            if self._stop.is_set():
                return False
            time.sleep(min(0.5, end - time.time()))
        return not self._stop.is_set()

    # ---------------------------------------------------------------- 设备
    def _line(self) -> str:
        text = (str(self.cfg.get("test_type") or "") + " " +
                str(self.cfg.get("product_model") or "")).upper()
        return "SE13" if "SE13" in text else "SM13"

    def _product_fields(self) -> dict:
        """优先按 profile 的 OEMconfig.ini 取产品字段，缺省用型号默认值。"""
        defaults = {
            "SE13": {"product_type": "0x01", "module_type": "S64-A0-A3-10",
                     "dts_type": "cv84x6_se13v1_32G", "product": "SE13",
                     "chip": "CV84X6", "hw_version": "V1.0", "vender": "SOPHGO"},
            "SM13": {"product_type": "0x16", "module_type": "S64-N3-83-10",
                     "dts_type": "cv84x6_sm13v1_32G", "product": "SM13",
                     "chip": "CV84X6", "hw_version": "V1.0", "vender": "SOPHGO"},
        }
        line = self._line()
        out = dict(defaults.get(line, defaults["SM13"]))
        # 工单平台的 OEM 配置优先于型号默认值和 profile
        raw_oem = self.cfg.get("oem_config")
        if isinstance(raw_oem, str):
            try:
                raw_oem = json.loads(raw_oem or "{}")
            except Exception:
                raw_oem = {}
        if isinstance(raw_oem, dict):
            for key in ("product_type", "module_type", "dts_type", "product",
                        "chip", "hw_version", "vender"):
                val = str(raw_oem.get(key) or "").strip()
                if val:
                    out[key] = val
        profile = str(self.cfg.get("profile") or "").strip()
        if not profile:
            return out
        try:
            from .config_service import ConfigService
            p = ConfigService().get_profile(profile) or {}
            content = str(p.get("oem_content") or "")
            vals = {}
            for ln in content.splitlines():
                m = re.match(r"^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$", ln)
                if m:
                    vals[m.group(1).upper()] = m.group(2).strip()
            mapping = {
                "PRODUCT_TYPE": "product_type", "MODULE_TYPE": "module_type",
                "DTS_TYPE": "dts_type", "PRODUCT": "product", "CHIP": "chip",
                "HW_VERSION": "hw_version", "VENDER": "vender",
            }
            for key, target in mapping.items():
                if vals.get(key):
                    out[target] = vals[key]
        except Exception as e:
            logger.warning("接口循环读取 profile %s 失败（用默认值）: %s", profile, e)
        return out

    def _write_oem(self, oem: dict, device_sn: str) -> None:
        """接口循环也按设备实际 SN/MAC 刷新 oem_<工位IP>.bin。"""
        try:
            from .production.oem_file import write_station_oem
            written, errors = write_station_oem(
                self._line(), str(self.cfg.get("station_ip") or ""),
                str(oem.get("sn0") or ""), str(oem.get("sn1") or device_sn or ""),
                str(oem.get("mac0") or ""), str(oem.get("mac1") or ""),
                self._product_fields())
            if written:
                self._log("已生成 OEM: " + ", ".join(written))
                try:
                    from .oem_service import get_oem_service
                    get_oem_service().mark_used_from_loop(
                        line=self._line(),
                        sn0=str(oem.get("sn0") or ""),
                        sn1=str(oem.get("sn1") or device_sn or ""),
                        mac0=str(oem.get("mac0") or ""),
                        mac1=str(oem.get("mac1") or ""),
                        product_fields=self._product_fields(),
                        device_ip=str(self.cfg.get("station_ip") or ""),
                        test_id=str(self.cfg.get("current_test_id") or ""),
                        batch=str(self.cfg.get("wo_no") or ""))
                except Exception as e:
                    self._log(f"回写 OEM 号池失败（忽略）: {e}")
            for err in errors:
                self._log(f"生成 OEM 失败: {err}")
        except Exception as e:
            self._log(f"生成 OEM 异常: {e}")

    def _tftp_allowed(self) -> bool:
        """stop 后只有 resume 的 API 线程可以临时打开/写入 TFTP。"""
        if not (getattr(self, "_stop_requested", False) or self._stop.is_set()):
            return True
        return getattr(self, "_tftp_allow_ident", None) == threading.get_ident()

    def _ensure_tftp(self) -> None:
        with self._tftp_op_lock:
            if not self._tftp_allowed():
                raise RuntimeError("任务已停止，拒绝重新打开 TFTP")
            self._ensure_tftp_locked()

    def _ensure_tftp_locked(self) -> None:
        """接口循环也保持 TFTP 端口打开，root 指向本产品目录。

        固件同步只允许用「本 line 已 apply 的版本包」：
        - `flash_enabled=false` → 完全跳过同步（历史缺陷：曾用全局 cv84x6 包
          给 SE13 硬链接进 SM13 固件）；
        - `flash_enabled=true` → 从 `Firmware/<line>/.applied_version` /
          `.staging-*` 取本 line 的包；没有就跳过并记日志，绝不回退全局包。
        """
        from . import firmware_manager
        from .production.flow_manager import product_tftp_dir
        from .production.tftp_server import get_tftp_server

        line = self._line()
        # 返工 no_flash：打开 TFTP 前先隔离当前工位旧 oem_<IP>.bin
        try:
            self._quarantine_station_oem()
        except Exception as e:
            logger.debug("[%s] OEM 隔离异常（忽略）: %s", self.task_id, e)
        # 产品专属 TFTP 目录（data/Firmware/<LINE>），按当前任务产品线选择
        root = product_tftp_dir(line).resolve()
        pkg = None
        reason = ""
        try:
            pkg, reason = firmware_manager.tftp_sync_source(
                line, allow_unverified=bool(self.cfg.get("fw_allow_unverified") or 0))
            if pkg is None:
                if reason == "disabled":
                    self._log(f"line={line} 未开启烧录，跳过固件同步")
                elif reason == "no_applied":
                    self._log(f"line={line} 无已 apply 版本包，跳过固件同步"
                              "（不回退全局包）")
                elif reason == "version_mismatch":
                    self._log(f"line={line} 配置版本与已 apply 版本不一致，"
                              "跳过固件同步")
                elif reason == "md5_failed":
                    self._log(f"line={line} 已 apply 版本包 md5 校验失败，"
                              "跳过固件同步")
                elif reason == "suspect":
                    self._log(f"[ALERT] line={line} 已 apply 包身份 suspect，"
                              "拒绝同步固件")
                elif reason == "attested_unverified":
                    self._log(f"line={line} 已 apply 包为 attested，任务未允许"
                              " unverified，跳过固件同步")
                else:
                    self._log(f"line={line} 无法确认本线固件包（{reason}），"
                              "跳过固件同步（不回退全局包）")
            else:
                pkg = Path(pkg).resolve()
                applied_ident = (firmware_manager.read_applied(line)
                                 .get("identity") or {})
                applied_level = str(applied_ident.get("level") or "")
                if applied_level == "attested":
                    self._log(f"[WARN] line={line} 使用 attested 固件包"
                              "（任务级 fw_allow_unverified=1）")
                g_warn = [r for r in (applied_ident.get("warnings") or [])
                          if str(r).startswith("shared_with_global_template")]
                if g_warn:
                    self._log(f"[WARN] line={line} 已 apply 包与全局模板共用 inode："
                              + "; ".join(g_warn[:3]))
                if reason == "staging":
                    self._log(f"[WARN] line={line} 使用 apply 中的 staging 包")
                if pkg == root:
                    # 真实 apply 直接把包解压进 Firmware/<line>/，无需再同步
                    self._log(f"line={line} 已 apply 版本包已在 TFTP 根目录，无需同步")
                else:
                    from .production.tftp_server import sync_tftp_root
                    # 按 line 同步必须是真实拷贝：硬链接会让两条产品线共享
                    # 同一 inode，身份无法区分（SE13 池包曾被当成 SM13 固件）。
                    _n = sync_tftp_root(root, pkg, use_link=False)
                    self._log(f"line={line} 已同步本线版本包: {pkg} → {root} "
                              f"(新增/更新 {_n} 个)")
        except Exception as e:
            pkg = None
            self._log(f"line={line} 解析本线固件包失败，跳过同步（不回退全局包）: {e}")

        srv = get_tftp_server()
        if srv.running:
            cur = str(srv.status().get("root") or "")
            try:
                cur = str(Path(cur).resolve())
            except Exception:
                pass
            if cur and Path(cur) != root:
                raise RuntimeError(
                    f"TFTP 已被其它目录占用（{cur}），本任务需要 {root}")
        srv.set_root(root)
        # extra root 也只允许本 line 的包目录（staging 场景）；root 自身不需要
        srv.set_extra_root(pkg if pkg and pkg != root else None)
        if not srv.start():
            raise RuntimeError(
                "TFTP 端口 69 启动失败: " + str(srv.status().get("error") or "未知错误"))
        self._attach_tftp_listener()
        # 同步后自检：关了烧录却仍出现烧录包 → 立即 [ALERT]（state 也会返回 warning）
        try:
            warn = firmware_manager.alert_if_package_but_disabled(
                line, throttle=False,
                cfg=firmware_manager.line_config(line, persist=False))
            if warn:
                self._log(f"[ALERT] {warn}")
        except Exception as e:
            self._log(f"TFTP 根自检失败（忽略）: {e}")
        self._log(f"接口循环 TFTP 已打开 root={root}")

    def _release_tftp(self) -> None:
        with self._tftp_op_lock:
            self._release_tftp_locked()

    def _release_tftp_locked(self) -> None:
        """任务停止/失败时，如果同产品线没有其它接口任务或生产流程，关闭端口。"""
        from .production.flow_manager import get_flow_manager, product_tftp_dir
        from .production.tftp_server import get_tftp_server

        line = self._line()
        root = product_tftp_dir(line).resolve()
        self._detach_tftp_listener()
        con = _db()
        try:
            active = con.execute(
                "SELECT COUNT(*) FROM interface_loop_tasks WHERE id<>? "
                "AND status IN ('running','pausing','paused') "
                "AND COALESCE(hidden,0)=0", (self.task_id,)).fetchone()[0]
        finally:
            con.close()
        if active:
            return
        try:
            flows = get_flow_manager().list(30)
            if any((f or {}).get("status") == "running" for f in flows):
                return
        except Exception:
            pass
        srv = get_tftp_server()
        if not srv.running:
            return
        try:
            cur = Path(str(srv.status().get("root") or "")).resolve()
        except Exception:
            cur = None
        if cur == root:
            srv.stop()
            self._log("接口循环结束，TFTP 已关闭")

    def _is_rework(self) -> bool:
        return str(self.cfg.get("order_type") or "").strip().lower() == "rework"

    def _identity_policy(self) -> str:
        return str(self.cfg.get("identity_policy") or "keep").strip().lower()

    def _flash_policy(self) -> str:
        return str(self.cfg.get("flash_policy") or "flash").strip().lower()

    def _quarantine_station_oem(self) -> list[str]:
        """返工 no_flash 在启动/恢复/工位 IP 变更后、打开 TFTP 前隔离当前工位 OEM。

        历史 oem_<IP>.bin 不会被 firmware_manager 清理；工位 IP 复用时 U-Boot
        可能从 TFTP 拉到旧文件并误烧。仅对 rework + no_flash 生效：把当前
        station_ip 对应的 oem_<IP>.bin 从产品 TFTP 目录、OEM_TFTP_DIR 及实际
        TFTP root 原子移动到 DATA_DIR/oem-quarantine/<line>/<task>-<ts>/。
        不删除、不动其它 IP、不动 oem.bin/固件包/config.txt；无文件静默跳过，
        任何异常只记日志，不影响任务。
        """
        if not (self._is_rework() and self._flash_policy() == "no_flash"):
            return []
        try:
            from .production.flow_manager import (
                OEM_TFTP_DIR, product_tftp_dir, station_oem_name)
        except Exception as e:
            logger.debug("[%s] OEM 隔离跳过（导入失败）: %s", self.task_id, e)
            return []
        ip = str(self.cfg.get("station_ip") or "").strip()
        if not ip:
            return []
        name = station_oem_name(ip)
        line = self._line()
        dirs: list[Path] = []
        try:
            dirs.append(Path(product_tftp_dir(line)))
        except Exception as e:
            logger.debug("[%s] 读取产品 TFTP 目录失败: %s", self.task_id, e)
        try:
            dirs.append(Path(OEM_TFTP_DIR))
        except Exception:
            pass
        try:
            from .production.tftp_server import get_tftp_server
            root = str(get_tftp_server().status().get("root") or "").strip()
            if root:
                dirs.append(Path(root))
        except Exception:
            pass
        seen: set[str] = set()
        srcs: list[Path] = []
        for d in dirs:
            try:
                p = Path(d) / name
                rp = str(p.resolve())
                if rp in seen:
                    continue
                seen.add(rp)
                if p.is_file():
                    srcs.append(p)
            except Exception:
                continue
        if not srcs:
            logger.debug("[%s] OEM 隔离：当前工位 %s 无 %s，跳过",
                         self.task_id, ip, name)
            return []
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dst_dir = (Path(Config.DATA_DIR) / "oem-quarantine" / line
                   / f"{self.task_id}-{stamp}")
        moved: list[str] = []
        for src in srcs:
            try:
                dst_dir.mkdir(parents=True, exist_ok=True)
                dst = dst_dir / src.name
                n = 1
                while dst.exists():
                    dst = dst_dir / f"{src.name}.{n}"
                    n += 1
                try:
                    os.replace(src, dst)
                except OSError:
                    import shutil
                    shutil.move(str(src), str(dst))
                moved.append(str(dst))
                self._log(f"返工 no_flash 隔离旧 OEM：{src} → {dst}")
            except Exception as e:
                logger.warning("[%s] 隔离旧 OEM 失败（忽略）: %s → %s: %s",
                               self.task_id, src, dst_dir, e)
        return moved

    def _claim_key_for(self, device_sn: str) -> str:
        """claim 表里的键：SM13 返工按 SN0 认领，SE13/生产按 DEVICE_SN。"""
        return (str(self.cfg.get("claim_key") or "").strip()
                or str(device_sn or "").strip())

    def _claim_item(self):
        """返工单按板端实际 SN 认领；生产单按工单顺序领号。"""
        from . import idh_service
        code = str(self.cfg.get("test_code") or "")
        wo = str(self.cfg.get("wo_no") or "")
        if not self._is_rework():
            # 生产单：IDH 原子领号（唯一权威）。无 pending 抛 SnPoolExhausted，
            # IDH 不可达直接抛错；绝不回退本地快照领号（回绕根因）。
            data = idh_service.sn_pool_claim(
                code, station_no=str(self.cfg.get("station_no") or ""),
                task_id=self.task_id)
            item = {
                "device_sn": str(data.get("device_sn") or ""),
                "sn": str(data.get("sn") or data.get("device_sn") or ""),
                "mac0": str(data.get("mac0") or ""),
                "mac1": str(data.get("mac1") or ""),
                "reserve_token": str(data.get("reserve_token") or ""),
            }
            self._reserve_token = item["reserve_token"]
            try:
                self._update(current_device_sn=item["device_sn"],
                             reserve_token=item["reserve_token"])
            except Exception:
                pass
            self._start_sn_heartbeat()
            self._log(f"IDH 领号成功：{item['device_sn']}"
                      f"（attempt={data.get('attempt_count')}）")
            return item
        ip = str(self.cfg.get("station_ip") or "").strip()
        line = self._line()
        try:
            from .oem_service import get_oem_service
            oem = get_oem_service().read_device_oem(
                ip, timeout=5, require_fields=False)
            ds = str(oem.get("sn1") or oem.get("sn0") or "").strip()
            sn0 = str(oem.get("sn0") or "").strip()
        except Exception as e:
            self._log(f"返工认领读取板端 OEM 失败: {e}")
            return None
        ok, reason = idh_service.claim_rework_item(
            code, wo, line, ds, sn0=sn0, task_id=self.task_id,
            allow_retest=bool(self.cfg.get("allow_retest", True)))
        if not ok:
            self._log(f"返工认领失败: {reason}（device_sn={ds or '-'} sn0={sn0 or '-'}）")
            return None
        for item in idh_service._work_order_claim_items(code, wo):
            keys = {str(item.get("device_sn") or "").strip(),
                    str(item.get("sn") or "").strip()}
            new_sn_in_list = str(item.get("new_device_sn") or "").strip()
            if line == "SE13":
                # SE13 只按 DEVICE_SN 匹配（sn0 可能是借用号）
                matched = bool(ds and (ds in keys
                                       or (new_sn_in_list and ds == new_sn_in_list)))
            else:
                matched = bool((ds and ds in keys) or (sn0 and sn0 in keys)
                               or (ds and new_sn_in_list and ds == new_sn_in_list))
            if matched:
                item = dict(item)
                list_key = (str(item.get("device_sn") or "").strip()
                            or str(item.get("sn") or "").strip())
                # SM13 清单只给 SN0，DEVICE_SN 以板端回读为准；SE13 清单即 DEVICE_SN
                board_dev = ds or str(item.get("device_sn") or "").strip()
                identity_key = (str(item.get("identity_key") or "").strip()
                                or list_key or board_dev)
                claim_identity = str(item.get("claim_identity") or "").strip()
                if not claim_identity:
                    # 兼容旧快照：reburn 优先 new_device_sn；否则沿用旧键
                    if (self._identity_policy() == "reburn"
                            and str(item.get("new_device_sn") or "").strip()):
                        claim_identity = str(item.get("new_device_sn") or "").strip()
                    elif line != "SE13" and sn0 and sn0 in keys:
                        claim_identity = sn0
                    elif ds and ds in keys:
                        claim_identity = ds
                    else:
                        claim_identity = list_key or ds
                item["claim_key"] = claim_identity
                item["ref_device_sn"] = identity_key
                if self._identity_policy() == "reburn":
                    item["device_sn"] = claim_identity
                elif board_dev:
                    item["device_sn"] = board_dev
                else:
                    item["device_sn"] = claim_identity
                return item
        self._log("返工认领成功但未找到对应工单条目")
        return None

    def _mark_oem_data_sent(self) -> bool:
        """标记“已有 DATA 包真实发出”；返回是否需要把该状态写入 DB。"""
        if getattr(self, "_oem_transfer_seen", False):
            return False
        self._oem_transfer_seen = True
        return True

    def _on_tftp_event(self, event: dict) -> None:
        """监听 TFTP 事件：OEM 被设备拉取时更新任务进度。"""
        try:
            fname = str(event.get("file") or "")
            if not fname:
                return
            from .production.flow_manager import station_oem_name
            want = station_oem_name(str(self.cfg.get("station_ip") or ""))
            if Path(fname).name != want:
                return
            typ = str(event.get("type") or "")
            data_sent = int(event.get("data_sent") or 0)
            if typ == "transfer_start":
                # 只是收到请求，尚未发 DATA；活动中的传输仍要防停止竞态
                self._oem_transfer_active = True
                size = int(event.get("size") or 0)
                self._update(current_step="oem_fetch",
                             message=f"设备正在拉取 OEM {want}（{size}B）")
            elif typ == "transfer_done":
                self._oem_transfer_active = False
                persist = (self._mark_oem_data_sent()
                           if (event.get("ok") or data_sent > 0) else False)
                if event.get("ok"):
                    sent = int(event.get("sent") or 0)
                    kw = {"current_step": "oem_fetched",
                          "message": f"OEM 已拉取完成（{sent}B），U-Boot 烧录中"}
                    if persist:
                        kw["oem_transfer_seen"] = 1
                    self._update(**kw)
                    self._log(f"设备已拉取 OEM {want}（{sent}B）")
                else:
                    kw = {"message": f"OEM 拉取失败 {want}（DATA {data_sent}B）"}
                    if persist:
                        kw["oem_transfer_seen"] = 1
                    self._update(**kw)
            elif typ == "transfer_error":
                self._oem_transfer_active = False
                # 只有真的发出过 DATA 才保留；OACK/绑定等未发数据的错误可释放
                persist = self._mark_oem_data_sent() if data_sent > 0 else False
                kw = {"message": f"OEM 拉取异常 {want}: {event.get('error')}"
                                 f"（DATA {data_sent}B）"}
                if persist:
                    kw["oem_transfer_seen"] = 1
                self._update(**kw)
        except Exception:
            pass
        except Exception:
            pass

    def _attach_tftp_listener(self) -> None:
        if getattr(self, "_tftp_listener_added", False):
            return
        try:
            from .production.tftp_server import get_tftp_server
            get_tftp_server().add_event_listener(self._on_tftp_event)
            self._tftp_listener_added = True
        except Exception:
            pass

    def _detach_tftp_listener(self) -> None:
        if not getattr(self, "_tftp_listener_added", False):
            return
        try:
            from .production.tftp_server import get_tftp_server
            get_tftp_server().remove_event_listener(self._on_tftp_event)
        except Exception:
            pass
        self._tftp_listener_added = False

    def _check_device(self, assigned_sn: str, item: dict | None = None) -> dict:
        """SSH 探测设备并先做 OEM 检查。

        两类错误严格分开：
        - 读取失败（SSH 不通、OEMconfig 为空/不可解析）：按网络/读取异常重试，
          5 分钟后抛「OEM 读取失败」，任务暂停；
        - 内容不一致（DEVICE_SN/MAC 与工单不符）：立即抛 OemCheckError，
          任务停止并进入 oem_failed，不在这里重试。
        """
        ip = str(self.cfg.get("station_ip") or "").strip()
        deadline = time.time() + SSH_PROBE_TOTAL
        attempt = 0
        last_error = ""
        # 这块板子从断电上电开始算：串口启动进度清零
        self._reset_serial_watch()
        while not self._stop.is_set():
            if self._pause.is_set() and not self._wait_if_paused():
                raise RuntimeError("任务已停止")
            attempt += 1
            try:
                oem = get_oem_service().read_device_oem(
                    ip, timeout=SSH_PROBE_TIMEOUT, require_fields=True)
            except OemCheckError:
                raise
            except Exception as e:
                # 连接/权限/文件读取失败：可重试，最终报「OEM 读取失败」
                last_error = str(e)
                remain = max(0, int(deadline - time.time()))
                self._update(current_step="waiting_ssh",
                             message=(f"OEM 读取失败（第 {attempt} 次，"
                                      f"{SSH_PROBE_TIMEOUT}s 超时），"
                                      f"{SSH_PROBE_INTERVAL}s 后重试，剩余 {remain}s："
                                      f"{str(e)[:100]}"))
                self._log(f"OEM 读取失败（第 {attempt} 次），剩余 {remain}s: {e}")
            else:
                # 文件读到了：内容不符必须立即停止，不能当成网络问题重试
                try:
                    self._verify_oem(oem, assigned_sn, item or {})
                except OemCheckError as _e:
                    # SM13 自动刷机模式：清过 ATFT 后板子重启会重新烧 OEM，
                    # 重启窗口内 OEM 不匹配是正常的，等它刷完再判，不直接失败。
                    if self._auto_flash() and time.time() < deadline:
                        remain = max(0, int(deadline - time.time()))
                        self._update(
                            current_step="waiting_flash",
                            message=(f"OEM 未匹配（{_e}），等待重启刷机，"
                                     f"剩余 {remain}s"))
                        self._log(f"OEM 未匹配，等待重启刷机: {_e}")
                    else:
                        raise
                except Exception as e:
                    raise OemCheckError(f"OEM 校验异常: {e}")
                else:
                    # 回读匹配 = OEM 已确认烧入设备；停止/换任务时不能释放该 SN
                    self._mark_sn_burned(assigned_sn)
                    return oem
            for _ in range(SSH_PROBE_INTERVAL):
                if self._stop.is_set():
                    raise RuntimeError("任务已停止")
                if self._pause.is_set():
                    if not self._wait_if_paused():
                        raise RuntimeError("任务已停止")
                    deadline = time.time() + SSH_PROBE_TOTAL
                time.sleep(1)
            if time.time() >= deadline:
                raise RuntimeError(
                    f"OEM 读取失败：{SSH_PROBE_TOTAL}s 内无法读取 {ip}"
                    f"（最后错误：{last_error or '未知错误'}）")
        raise RuntimeError("任务已停止")

    def _verify_oem(self, oem: dict, assigned_sn: str,
                    item: dict) -> None:
        """校验设备 OEM 的 SN/DEVICE_SN/MAC 是否与工单/号池一致。"""
        def _norm(v) -> str:
            return str(v or "").strip().lower()

        def _norm_mac(v) -> str:
            # 设备 read_oem.sh 回读是 12 位十六进制（无分隔符），工单平台下发
            # 常带冒号（E0:A5:09:03:10:01）；比较前统一去掉 : - . 空格。
            return "".join(ch for ch in str(v or "").lower()
                           if ch not in ":-. ")

        actual_sn = str(oem.get("sn0") or "").strip()
        actual_dev = str(oem.get("sn1") or "").strip()
        expect_dev = str(item.get("device_sn") or assigned_sn or "").strip()
        if not actual_dev:
            raise OemCheckError(f"设备 OEM 区没有 DEVICE_SN（期望 {expect_dev}）")
        if expect_dev and _norm(actual_dev) != _norm(expect_dev):
            raise OemCheckError(
                f"DEVICE_SN 不一致：设备={actual_dev} 期望={expect_dev}")

        if self._line() == "SM13":
            expect_sn = str(item.get("sn") or "").strip()
            if expect_sn and _norm(actual_sn) != _norm(expect_sn):
                raise OemCheckError(
                    f"SN 不一致：设备={actual_sn or '空'} 期望={expect_sn}")
            for key in ("mac0", "mac1"):
                expect_mac = str(item.get(key) or "").strip()
                actual_mac = str(oem.get(key) or "").strip()
                if expect_mac and _norm_mac(actual_mac) != _norm_mac(expect_mac):
                    raise OemCheckError(
                        f"{key.upper()} 不一致：设备={actual_mac or '空'} "
                        f"期望={expect_mac}")

    def _check_device_old(self, assigned_sn: str) -> dict:
        """确认设备 SSH 可达；实际 SN 只用于提示，不作为本轮测试 SN。"""
        oem = get_oem_service().read_device_oem(self.cfg["station_ip"])
        actual = str(oem.get("sn1") or oem.get("sn0") or "").strip()
        if actual and actual != str(assigned_sn):
            self._log(f"注意：设备实际 DEVICE_SN={actual} 与工单 Device SN={assigned_sn} 不一致，"
                      "本轮仍按工单 SN 测试")
        return oem

    def _write_oem_item(self, item: dict) -> None:
        """用工单 Device SN（和工单 MAC）生成 oem_<IP>.bin，不依赖设备当前 SN。"""
        if self._is_rework() and self._flash_policy() == "no_flash":
            self._log("返工 no_flash：跳过 OEM 生成")
            return
        try:
            with self._tftp_op_lock:
                if not self._tftp_allowed():
                    self._log("任务已停止，跳过生成 OEM/打开 TFTP")
                    return
                self._ensure_tftp()
                from .production.oem_file import write_station_oem
                is_rework = self._is_rework()
                device_sn = str(item.get("device_sn") or "")
                if is_rework and self._identity_policy() == "reburn":
                    device_sn = str(item.get("new_device_sn") or device_sn)
                written, errors = write_station_oem(
                    self._line(), str(self.cfg.get("station_ip") or ""),
                    str(item.get("sn") or ""), device_sn,
                    str(item.get("mac0") or ""), str(item.get("mac1") or ""),
                    self._product_fields(),
                    preserve_identity=is_rework)
                if written:
                    self._log("已生成 OEM: " + ", ".join(written))
                    # 资源模块「OEM 数据」：烧录确认即回写 used/used_at/绑定
                    try:
                        from .oem_service import get_oem_service
                        get_oem_service().mark_used_from_loop(
                            line=self._line(),
                            sn0=str(item.get("sn") or ""),
                            sn1=device_sn,
                            mac0=str(item.get("mac0") or ""),
                            mac1=str(item.get("mac1") or ""),
                            product_fields=self._product_fields(),
                            device_ip=str(self.cfg.get("station_ip") or ""),
                            test_id=str(self.cfg.get("current_test_id") or ""),
                            batch=str(self.cfg.get("wo_no") or ""))
                    except Exception as e:
                        self._log(f"回写 OEM 号池失败（忽略）: {e}")
                for err in errors:
                    self._log(f"生成 OEM 失败: {err}")
                if self._auto_flash():
                    try:
                        from .oem_service import get_oem_service
                        r = get_oem_service().clear_autotftp_marker(
                            str(self.cfg.get("station_ip") or ""))
                        if r.get("ok"):
                            self._log("已清除 ATFT 标记：本轮重启将自动刷机")
                        else:
                            self._log(f"清除 ATFT 标记失败: {r}")
                    except Exception as e:
                        self._log(f"清除 ATFT 标记异常: {e}")
        except Exception as e:
            self._log(f"生成 OEM 异常: {e}")

    def _burn_device_sn_on_board(self, item: dict) -> dict:
        """把本轮领到的 Device SN 写进板端 OEM 区（仅 SE13）。

        - 只写 DEVICE_SN（burn_oem.sh 的 SN1）+ 产品字段，不写 SN0/MAC0/MAC1；
        - force：本轮领到的号是权威值，板上旧值不同也覆盖；
        - 板上已是同一 Device SN 时跳过，换板/重测不重复烧。
        """
        ip = str(self.cfg.get("station_ip") or "").strip()
        ds = str(item.get("device_sn") or "").strip()
        fields = self._product_fields()
        try:
            from .oem_service import get_oem_service
            return get_oem_service().burn_device_sn(
                ip, ds, line="SE13",
                product_type=str(fields.get("product_type") or ""),
                module_type=str(fields.get("module_type") or ""),
                dts_type=str(fields.get("dts_type") or ""),
                product=str(fields.get("product") or ""),
                chip=str(fields.get("chip") or ""),
                hw_version=str(fields.get("hw_version") or ""),
                force=True)
        except Exception as e:
            return {"ok": False, "code": "exception",
                    "message": f"写入 Device SN 异常: {e}"[:200]}

    def _boot1_patch_device_sn(self, item: dict) -> dict:
        """返工 reburn + no_flash（SM13）：boot1 只改 DEVICE_SN 为新号并回读校验。"""
        ip = str(self.cfg.get("station_ip") or "").strip()
        ds = str(item.get("device_sn") or "").strip()
        if not ip or not ds:
            return {"ok": False, "code": "missing_args",
                    "message": "station_ip/DEVICE_SN 为空，无法写 boot1"}
        try:
            r = _boot1_set_device_sn(ip, ds, self._line())
        except Exception as e:
            return {"ok": False, "code": "exception",
                    "message": f"boot1 写入 DEVICE_SN 异常: {e}"[:200]}
        if not r.get("ok"):
            return {"ok": False, "code": "boot1_patch_failed",
                    "message": (r.get("error") or r.get("message")
                                or "boot1 写入 DEVICE_SN 失败")[:200],
                    "detail": r}
        return {"ok": True, "skipped": False,
                "message": f"boot1 已写入 DEVICE_SN={ds} 并回读校验通过"}

    def _mark_relabel_required(self, ds: str) -> None:
        """reburn 身份已写入板端：立即标记重贴标签，不依赖测试是否通过。

        只有标签印 DEVICE_SN 的产品线（SE13）需要重贴；SM13 标签是 SN0，
        换 DEVICE_SN 不影响标签，保持 relabel_required=0。
        """
        if not (self._is_rework()
                and self._identity_policy() == "reburn"):
            return
        if self._line() != "SE13":
            return
        msg = f"已换号，请重贴标签（新 DEVICE_SN={ds}）"
        self._log(msg)
        self._update(relabel_required=1, message=msg)

    def _relabel_hint(self) -> str:
        """已置 relabel_required 时给任务结束消息追加提示（失败/停止也不能丢）。"""
        if not self.cfg.get("relabel_required"):
            return ""
        ds = str(self.cfg.get("current_device_sn") or "")
        return f"；请重贴标签（新 DEVICE_SN={ds}）"

    def _version_precheck_warning(self) -> str:
        """P2 版本预检：no_flash 且板端 bm_version 落后目标 manifest → 返回告警文本。

        只告警不阻塞；任何读取/解析失败都静默跳过（不影响测试主流程）。
        """
        if not self._is_rework() or self._flash_policy() != "no_flash":
            return ""
        ip = str(self.cfg.get("station_ip") or "").strip()
        if not ip:
            return ""
        try:
            from . import firmware_version as fwv
            from .production.flow_manager import get_flow_manager
            text = get_flow_manager()._ssh_cmd(ip, "bm_version 2>/dev/null")
            if not text or text.startswith("[ssh 失败]"):
                return ""
            manifest = fwv.find_manifest(self._line(), self.cfg)
            expected = fwv.load_manifest(manifest)
            actual = fwv.parse_bm_version(text)
            ok, details = fwv.compare_versions(actual, expected)
            if ok:
                return ""
            diff = "; ".join(d for d in details if "期望" in d) or "; ".join(details)
            return f"固件版本告警（no_flash 不刷机，板端版本与目标不一致）: {diff}"
        except Exception:
            return ""

    def pregenerate_oem(self) -> None:
        """创建任务时先领取 Device SN；生产单生成 OEM 并打开 TFTP。

        返工 + no_flash：只认领并回填当前 SN，不生成 OEM、不开 TFTP。
        """
        no_flash_rework = self._is_rework() and self._flash_policy() == "no_flash"
        if not no_flash_rework:
            try:
                self._ensure_tftp()
            except Exception as e:
                self._log(f"接口循环打开 TFTP 失败: {e}")
        try:
            item = self._claim_item()
            if not item:
                self._log("创建时领取 Device SN 跳过：工单没有可用号")
                return
            self._update(current_device_sn=item["device_sn"],
                         claim_key=str(item.get("claim_key") or ""),
                         message=f"工单 Device SN={item['device_sn']}")
            if no_flash_rework:
                self._log("返工 no_flash：跳过 OEM 生成/TFTP")
                return
            self._write_oem_item(item)
        except Exception as e:
            self._log(f"创建时领取 Device SN/预生成 OEM 失败: {e}")

    def _read_device_sn(self) -> str:
        oem = get_oem_service().read_device_oem(self.cfg["station_ip"])
        ds = str(oem.get("sn1") or oem.get("sn0") or "").strip()
        if not ds:
            raise RuntimeError("设备 OEM 区没有 DEVICE_SN")
        self._write_oem(oem, ds)
        return ds

    def _wait_for_new_sn(self, first: str) -> tuple[str, str]:
        last_passed = str(self.cfg.get("last_passed_sn") or "").strip()
        attempts = max(1, int(self.cfg.get("sn_same_retries") or 3))
        wait_s = float(self.cfg.get("sn_same_wait_seconds") or 30)
        obs = [first]
        decision, ds = decide_device_sn(last_passed, obs)
        if decision == "continue":
            return decision, ds
        for i in range(1, attempts + 1):
            if not self._sleep(wait_s):
                return "stop", first
            self._update(message=f"等待换板：第 {i}/{attempts} 次重试读取 Device SN")
            try:
                obs.append(self._read_device_sn())
            except Exception as e:
                self._log(f"换板检测读取失败: {e}")
            decision, ds = decide_device_sn(last_passed, obs)
            if decision == "continue":
                return decision, ds
        return "pause", obs[-1]

    # ---------------------------------------------------------------- 测试
    def _upload_identity_async(self) -> None:
        """OEM 烧录/SSH 就绪后即回传设备身份，不等测试结果。

        SE13 的 SN/Device SN/MAC0/MAC1 是设备回读值；成功和失败都要
        上报，失败时进入待回传队列，后续测试完成时还会再尝试一次。
        """
        ip = str(self.cfg.get("station_ip") or "").strip()
        wo = str(self.cfg.get("wo_no") or "").strip()
        code = str(self.cfg.get("test_code") or "").strip()
        line = self._line()
        if not ip or not code:
            return

        def work():
            try:
                from . import idh_service
                res = idh_service.upload_device_identity(ip, wo, code, line)
                if not res:
                    return
                item = res.get("item") or {}
                if res.get("ok"):
                    self._log("设备身份回传完成: "
                              f"SN={item.get('sn', '')} "
                              f"Device={item.get('device_sn', '')} "
                              f"MAC0={item.get('mac0', '')} "
                              f"MAC1={item.get('mac1', '')}")
                elif res.get("conflict"):
                    self._log("设备身份回传冲突（已标记 blocked，需平台解绑旧 Device SN）: "
                              f"Device={item.get('device_sn', '')} "
                              f"SN={item.get('sn', '')} "
                              f"MAC0={item.get('mac0', '')}；{res.get('error')}")
                else:
                    self._log(f"设备身份回传失败（已入待回传队列）: {res.get('error')}")
            except Exception as e:
                self._log(f"设备身份回传异常（不影响测试）: {e}")

        threading.Thread(target=work, daemon=True,
                         name=f"if-loop-identity-{self.task_id}").start()

    def _start_test(self, device_sn: str) -> str:
        if not (self._is_rework() and self._flash_policy() == "no_flash"):
            self._ensure_tftp()
        opts = self.cfg.get("test_options") or {}
        if isinstance(opts, str):
            try:
                opts = json.loads(opts)
            except Exception:
                opts = {}
        if isinstance(opts, dict):
            # 无人值守循环不能停在人工确认步骤上
            removed = sorted(set(opts) & MANUAL_CASES)
            if removed:
                opts = filter_manual_options(opts)
                self._log(f"循环任务跳过人工检查项: {', '.join(removed)}")
            else:
                opts = filter_manual_options(opts)
            # 工单平台/界面只保存勾选项（true），缺失的 key 会被 profile 默认值
            # 重新打开（如 SE13 的 4g_check/wifi_check）。循环任务以任务选择为准。
            opts = expand_test_options(
                self.cfg.get("test_type") or "se13_interface_test", opts)
            self._log("测试项按任务选择展开: "
                      f"{sum(1 for v in opts.values() if v)} 项启用")
        payload = {
            "test_type": self.cfg.get("test_type") or "se13_interface_test",
            "product_model": self.cfg.get("product_model") or "",
            "device_ip": self.cfg["station_ip"],
            "params": {
                "profile": self.cfg.get("profile") or "",
                "oem_profile": self.cfg.get("profile") or "",
                "test_options": opts if isinstance(opts, dict) else {},
                "wo_no": self.cfg.get("wo_no") or "",
                "test_code": self.cfg.get("test_code") or "",
                "source": "interface_loop",
                "serial_number": device_sn,
                **({"reserve_token": str(getattr(self, "_reserve_token", "") or "")}
                   if (not self._is_rework()
                       and str(getattr(self, "_reserve_token", "") or "").strip())
                   else {}),
                **({"device_sn": device_sn} if self._is_rework() else {}),
                **({"claim_key": str(self.cfg.get("claim_key") or "")}
                   if (self._is_rework()
                       and str(self.cfg.get("claim_key") or "").strip())
                   else {}),
                **({"ref_sn": str(self.cfg.get("current_ref_sn") or "")}
                   if (self._is_rework()
                       and str(self.cfg.get("current_ref_sn") or "").strip())
                   else {}),
            },
        }
        with httpx.Client(timeout=30) as c:
            r = c.post(f"{API_BASE}/tests", json=payload)
            r.raise_for_status()
            test_id = r.json()["test_id"]
            r2 = c.post(f"{API_BASE}/tests/{test_id}/start")
            if r2.status_code != 200:
                raise RuntimeError(f"启动接口测试失败 HTTP {r2.status_code}: {r2.text[:200]}")
        self._current_test_id = test_id
        self._update(current_test_id=test_id)
        # 测试启动后在 DUT 启动心跳 agent（PASS 后继续发，随断电消失）
        self._start_dut_heartbeat(test_id, device_sn)
        return test_id

    def _wait_test(self, test_id: str) -> tuple[bool, list[str], str]:
        deadline = time.time() + float(self.cfg.get("test_timeout") or 3600)
        final = {}
        timed_out = True
        last_hb = time.time()
        with httpx.Client(timeout=15) as c:
            while time.time() < deadline:
                if self._stop.is_set():
                    try:
                        c.post(f"{API_BASE}/tests/{test_id}/stop",
                               params={"reason": "aborted"})
                    except Exception:
                        pass
                    return False, [], "已停止"
                # 单个用例可能跑几分钟，轮询期间续租，避免租约过期被生产任务抢占
                if time.time() - last_hb >= 30:
                    if not self._lease_heartbeat_round():
                        return False, [], "工位租约丢失"
                    last_hb = time.time()
                r = c.get(f"{API_BASE}/tests/{test_id}")
                if r.status_code != 200:
                    time.sleep(2)
                    continue
                final = r.json()
                status = final.get("status", "")
                # 当前步骤用中文展示名（如「上传测试文件」），并带上下标（3/18），
                # 循环任务表/详情据此显示每个测试项进行到哪。
                label = (final.get("current_step_label")
                         or final.get("current_step_name") or "")
                if label:
                    idx = int(final.get("current_step") or 0)
                    total = int(final.get("total_steps") or 0)
                    text = f"{label}（{idx}/{total}）" if total else label
                    if text != str(self.cfg.get("current_step") or ""):
                        self._update(current_step=text)
                if status in ("completed", "failed", "stopped"):
                    timed_out = False
                    break
                time.sleep(2)
        if timed_out:
            try:
                with httpx.Client(timeout=10) as c:
                    c.post(f"{API_BASE}/tests/{test_id}/stop",
                           params={"reason": "timeout"})
            except Exception:
                pass
            return False, [], "等待接口测试超时"
        status = final.get("status", "")
        fails = []
        for s in final.get("steps") or []:
            if s.get("result") in ("fail", "failed"):
                label = s.get("step_label") or s.get("step_name") or "case"
                msg = s.get("message") or ""
                fails.append(f"{label}: {msg}" if msg else str(label))
        return status == "completed", fails, final.get("error_message") or ""

    # ---------------------------------------------------------------- 换板
    def _ssh_up(self) -> bool:
        """工位设备 SSH 是否仍可连接（用于判断是否已换板/断电）。"""
        ip = str(self.cfg.get("station_ip") or "").strip()
        if not ip:
            return False
        try:
            from .production.flow_manager import get_flow_manager
            out = get_flow_manager()._ssh_cmd(ip, "echo loop-ssh")
            return bool(out) and not out.startswith("[ssh 失败]")
        except Exception:
            return False

    def _start_dut_heartbeat(self, test_id: str, device_sn: str) -> None:
        """接口测试启动后在 DUT 拉起心跳 agent（PASS 后继续发，随断电消失）。

        失败不阻断测试：回退 TCP 22 快速探测。测试中可用 _tcp_port_open 短预检
        避免板端不可达时等待完整 SSH 超时。
        """
        try:
            from .production import dut_heartbeat as hb
            cfg = hb.heartbeat_config()
            if not cfg.get("enabled", True):
                return
            ip = str(self.cfg.get("station_ip") or "").strip()
            if not ip or not self._tcp_port_open(timeout=0.5):
                self._log("DUT 心跳 agent 未启动（板端不可达，回退 TCP 探测）")
                return
            from .production.flow_manager import get_flow_manager
            fm = get_flow_manager()
            res = hb.start_agent_on_dut(
                lambda cmd: fm._ssh_cmd(ip, cmd), self._line(), test_id,
                task_id=self.task_id, device_sn=device_sn, cfg=cfg)
            if res.get("ok"):
                self._heartbeat_agent_started = True
                self._log(f"DUT 心跳 agent 已启动（UDP {res.get('port')}）")
            else:
                self._log(
                    f"DUT 心跳 agent 启动失败（回退 TCP 探测）: {res.get('error')}")
        except Exception as e:
            self._log(f"DUT 心跳 agent 启动异常（回退 TCP 探测）: {e}")

    def _stop_dut_heartbeat(self, ssh_timeout: Optional[float] = None) -> None:
        if not getattr(self, "_heartbeat_agent_started", False):
            return
        self._heartbeat_agent_started = False
        try:
            from .production.dut_heartbeat import stop_agent_on_dut
            from .production.flow_manager import get_flow_manager
            ip = str(self.cfg.get("station_ip") or "").strip()
            if not ip:
                return
            tcp_timeout = min(0.3, float(ssh_timeout)) if ssh_timeout else 0.3
            if not self._tcp_port_open(timeout=tcp_timeout):
                return
            if ssh_timeout:
                stop_agent_on_dut(
                    lambda cmd: _ssh_cmd_bounded(ip, cmd, float(ssh_timeout)))
            else:
                stop_agent_on_dut(
                    lambda cmd: get_flow_manager()._ssh_cmd(ip, cmd))
        except Exception:
            pass

    def _tcp_port_open(self, timeout: float = 1.0) -> bool:
        """快速判断板端 22 端口是否可达；比完整 SSH 登录快，适合断电检测。"""
        ip = str(self.cfg.get("station_ip") or "").strip()
        if not ip:
            return False
        try:
            with socket.create_connection((ip, 22), timeout=timeout):
                return True
        except OSError:
            return False

    def _heartbeat_probe(self) -> tuple[bool, bool, dict]:
        """读取当前 test_id 的 DUT 心跳状态。

        返回 (has_record, online, rec)：
        - has_record=False：listener 未启用/无记录（未启动 agent），调用方回退 TCP；
        - has_record=True, online=False：超过 grace（默认 600ms）无包，判旧板离线。
        """
        try:
            from .production.dut_heartbeat import (
                heartbeat_config, get_heartbeat_listener)
            cfg = heartbeat_config()
            if not cfg.get("enabled", True):
                return False, False, {}
            test_id = str(self.cfg.get("current_test_id")
                          or getattr(self, "_current_test_id", "") or "").strip()
            if not test_id:
                return False, False, {}
            listener = get_heartbeat_listener(start=False)
            if listener is None:
                return False, False, {}
            grace = float(cfg.get("grace_seconds") or 0.6)
            rec = listener.store.get(test_id, grace=grace)
            if not rec:
                return False, False, {}
            age = float(rec.get("age") or 0.0)
            return True, age <= grace, rec
        except Exception:
            return False, False, {}

    def _wait_for_ssh_down(self) -> bool:
        """PASS 后等旧板离线：心跳优先（200ms/600ms）；缺失回退 TCP 22。

        - 心跳持续在线（同一块板未断电）→ 不进入下一轮；
        - 心跳超过 grace 无包 → 判离线；
        - 无心跳记录 → TCP 22 探测（1s 超时、1s 间隔、连续 2 次失败判离线）。
        """
        misses = 0
        while not self._stop.is_set():
            if self._pause.is_set() and not self._wait_if_paused():
                return False
            has_rec, online, _rec = self._heartbeat_probe()
            if has_rec:
                if online:
                    misses = 0
                    self._update(
                        current_step="waiting_unplug",
                        message="测试通过，等待设备断电/换板（心跳在线时不开始下一轮）")
                    time.sleep(0.2)
                    continue
                self._log("心跳超过 grace 无包，判定旧板已离线")
                return True
            if self._tcp_port_open(timeout=1.0):
                misses = 0
                self._update(
                    current_step="waiting_unplug",
                    message="测试通过，等待设备断电/换板（22 端口在线时不开始下一轮）")
                time.sleep(1.0)
                continue
            misses += 1
            if misses >= 2:
                self._log("TCP 22 连续 2 次不可达，判定旧板已离线")
                return True
            time.sleep(1.0)
        return False

    def _wait_for_ssh_up(self) -> bool:
        """换板后等新设备上线：心跳在线或 TCP 22 可达（可随时停止）。"""
        while not self._stop.is_set():
            if self._pause.is_set() and not self._wait_if_paused():
                return False
            has_rec, online, _rec = self._heartbeat_probe()
            if online:
                self._log("心跳确认新设备已上线，开始下一轮")
                return True
            if self._tcp_port_open(timeout=1.0):
                self._log("新设备 22 端口已就绪，开始下一轮")
                return True
            self._update(current_step="waiting_plug",
                         message="等待新设备上电/SSH 连接…")
            time.sleep(0.2 if has_rec else 1.0)
        return False

    # ---------------------------------------------------------------- 主循环
    def _run(self) -> None:
        max_cycles = int(self.cfg.get("max_cycles") or 0)
        try:
            while not self._stop.is_set():
                if not self._wait_if_paused():
                    break
                # 每轮开始前刷新工位 IP：配置管理改过工位地址后下一轮即生效
                try:
                    self.refresh_station_config()
                except Exception as e:
                    self._log(f"刷新工位配置失败（忽略）: {e}")
                # 返工 no_flash：每轮认领/检查设备前隔离当前工位旧 oem_<IP>.bin
                try:
                    self._quarantine_station_oem()
                except Exception as e:
                    self._log(f"返工 no_flash 隔离旧 OEM 失败（忽略）: {e}")
                # 每轮续租；工位 IP 被改时先释放旧工位再抢新工位
                if not self._lease_heartbeat_round():
                    self._play_prompt(False, ["工位租约丢失"])
                    return
                # 防御性预算检查：先判预算再领号，任何状态错乱都不允许出现
                # 「领了号、烧了板、却没跑测试」。
                cur_max = int(self.cfg.get("max_cycles") or 0)
                cur_cycle = int(self.cfg.get("current_cycle") or 0)
                if cur_max and cur_cycle >= cur_max:
                    self._update(status="stopped", current_step="done",
                                 message=f"达到计划轮次 {cur_max}",
                                 finished_at=_now())
                    self._log(f"预算已用完（{cur_cycle}/{cur_max}），不再领号")
                    try:
                        self._release_tftp()
                    except Exception:
                        pass
                    return
                cycle = cur_cycle + 1
                self._update(current_cycle=cycle, current_step="claiming_sn",
                             message="从工单按顺序领取 Device SN")
                item = getattr(self, "_retry_item", None)
                if item:
                    self._retry_item = None
                    self._log(f"失败恢复：继续使用同一 Device SN={item.get('device_sn')}")
                else:
                    item = getattr(self, "_prefetched_item", None)
                    if item:
                        self._prefetched_item = None
                        self._log(f"沿用上一轮 PASS 后预取的 Device SN={item.get('device_sn')}")
                    else:
                        item = self._claim_item()
                if not item:
                    if self._stop.is_set() or getattr(self, "_stop_requested", False):
                        return
                    self._update(status="paused", current_step="waiting_sn",
                                 message="工单没有可用 Device SN，任务暂停")
                    self._log("工单没有可用 Device SN，任务暂停")
                    self._play_prompt(False, ["工单没有可用 SN"])
                    return
                ds = str(item["device_sn"])
                claim_key = str(item.get("claim_key") or "")
                ref_sn = str(item.get("ref_device_sn") or "")
                # 返工 no_flash：版本预检只告警不阻塞（P2）
                warn = self._version_precheck_warning()
                if warn:
                    self._update(version_warning=warn)
                    self._log(warn)
                # OEM 只依赖工单 SN/MAC，不依赖设备当前状态；先写文件再检查设备
                self._oem_transfer_seen = False
                self._oem_transfer_active = False
                no_flash_rework = (self._is_rework()
                                   and self._flash_policy() == "no_flash")
                self._update(current_device_sn=ds, current_step="writing_oem",
                             claim_key=claim_key, current_ref_sn=ref_sn,
                             oem_transfer_seen=0,
                             message=(f"工单 Device SN={ds}，no_flash 直接测试"
                                      if no_flash_rework
                                      else f"工单 Device SN={ds}，生成 OEM"))
                if not no_flash_rework:
                    self._write_oem_item(item)
                if self._stop.is_set() or getattr(self, "_stop_requested", False):
                    return
                # 返工 reburn + no_flash（SM13）：boot1 只改 DEVICE_SN 为新号，
                # 写完回读校验；失败停任务并明确报错（不刷机）。
                if (self._is_rework() and self._identity_policy() == "reburn"
                        and self._flash_policy() == "no_flash"
                        and self._line() != "SE13"):
                    self._update(current_step="writing_device_sn",
                                 message=f"reburn no_flash：写入 boot1 DEVICE_SN={ds}")
                    burn = self._boot1_patch_device_sn(item)
                    if not burn.get("ok"):
                        msg = f"boot1 写入 DEVICE_SN 失败：{burn.get('message') or burn.get('code')}"
                        self._log(msg)
                        self._play_prompt(False, [msg])
                        try:
                            from . import idh_service
                            idh_service.set_work_order_sn_claim(
                                str(self.cfg.get("test_code") or ""),
                                self._claim_key_for(ds), self.task_id, "failed")
                        except Exception:
                            pass
                        self._update(status="stopped", current_step="oem_failed",
                                     last_result="fail", last_error=msg,
                                     message=f"Device SN 写入失败，任务停止：{msg}",
                                     finished_at=_now())
                        try:
                            self._release_tftp()
                        except Exception:
                            pass
                        return
                    self._log(burn.get("message") or f"boot1 已写入 DEVICE_SN={ds}")
                    self._mark_relabel_required(ds)
                    if self._stop.is_set() or getattr(self, "_stop_requested", False):
                        return
                # SE13：接口循环领到的 Device SN 必须写进板端 OEM 区，否则板上还是
                # 人工烧的旧号 → 必然 oem_failed。只写 DEVICE_SN+产品字段（不动
                # SN0/MAC），已一致则跳过，不触发 TFTP/重启/刷机。
                # 返工 keep 不改身份：不烧板，只读板端 OEM 校验在清单。
                if (self._line() == "SE13"
                        and not (self._is_rework()
                                 and self._identity_policy() == "keep")):
                    self._update(current_step="burning_device_sn",
                                 message=f"工单 Device SN={ds}，写入板端 OEM")
                    burn = self._burn_device_sn_on_board(item)
                    if not burn.get("ok"):
                        msg = (f"写入 Device SN 失败：{burn.get('message') or burn.get('code')}")
                        self._log(msg)
                        self._play_prompt(False, [msg])
                        try:
                            from . import idh_service
                            idh_service.set_work_order_sn_claim(
                                str(self.cfg.get("test_code") or ""),
                                self._claim_key_for(ds), self.task_id, "failed")
                        except Exception:
                            pass
                        self._update(status="stopped", current_step="oem_failed",
                                     last_result="fail", last_error=msg,
                                     message=f"Device SN 写入失败，任务停止：{msg}",
                                     finished_at=_now())
                        try:
                            self._release_tftp()
                        except Exception:
                            pass
                        return
                    if burn.get("skipped"):
                        self._log(f"板端 DEVICE_SN 已是 {ds}，跳过烧写")
                    else:
                        self._log(burn.get("message") or f"已写入 DEVICE_SN={ds}")
                        # SE13 reburn 实际烧入新号：立即标记重贴标签（不依赖测试结果）
                        self._mark_relabel_required(ds)
                    if self._stop.is_set() or getattr(self, "_stop_requested", False):
                        return
                self._update(current_step="checking_device",
                             message=f"工单 Device SN={ds}，检查设备")
                try:
                    self._check_device(ds, item)
                except OemCheckError as e:
                    # OEM 已写入/校验失败：直接停止，不进入后续测试，SN 标记 failed
                    self._play_prompt(False, [f"OEM检查失败: {e}"])
                    try:
                        from . import idh_service
                        idh_service.set_work_order_sn_claim(
                            str(self.cfg.get("test_code") or ""),
                            self._claim_key_for(ds), self.task_id, "failed")
                    except Exception:
                        pass
                    self._update(status="stopped", current_step="oem_failed",
                                 last_result="fail", last_error=str(e),
                                 message=f"OEM 检查失败，任务停止：{e}",
                                 finished_at=_now())
                    self._log(f"OEM 检查失败，任务停止: {e}")
                    try:
                        self._release_tftp()
                    except Exception:
                        pass
                    return
                except Exception as e:
                    # 设备没上电/SSH 不通：保留 claim，恢复后同一任务继续用这个 SN
                    if self._stop.is_set() or getattr(self, "_stop_requested", False):
                        self._log(f"任务已停止，忽略设备检查异常: {e}")
                        return
                    self._update(status="paused", current_step="paused",
                                 message=(f"设备不可用（{ds}）：{e}"
                                          + self._relabel_hint()),
                                 last_error=str(e))
                    self._log(f"设备不可用，任务暂停: {e}")
                    self._play_prompt(False, [f"设备不可用: {e}"])
                    return
                # SM13 flash reburn：刷机后 OEM 已回读为新号，此时即需重贴标签
                # （SE13 已在 SSH 烧写成功处置位；skipped 不置位）
                if self._line() != "SE13":
                    self._mark_relabel_required(ds)
                if self._stop.is_set() or getattr(self, "_stop_requested", False):
                    return
                if self._is_rework() and self._flash_policy() == "no_flash":
                    ready_msg = (f"设备 SSH 已就绪，no_flash 直接开始接口测试 "
                                 f"Device SN={ds}")
                else:
                    ready_msg = (f"设备 SSH 已就绪，OEM 烧录完成，"
                                 f"开始接口测试 Device SN={ds}（工单顺序）")
                self._update(current_step="device_ready", message=ready_msg)
                # OEM 烧录完成后先回传身份，测试成功/失败都不影响这次上报
                self._upload_identity_async()
                started = _now()
                test_id = self._start_test(ds)
                passed, fails, err = self._wait_test(test_id)
                self._play_prompt(
                    passed, fails or ([] if passed else ([err] if err else [])))
                if self._stop.is_set():
                    return
                finished = _now()
                con = _db()
                try:
                    con.execute(
                        "INSERT INTO interface_loop_runs(task_id,cycle,device_sn,test_id,"
                        "passed,fail_items,error,started_at,finished_at) VALUES(?,?,?,?,?,?,?,?,?)",
                        (self.task_id, cycle, ds, test_id, 1 if passed else 0,
                         json.dumps(fails, ensure_ascii=False), err, started, finished))
                    con.commit()
                finally:
                    con.close()
                # 完成后保留 current_test_id，详情中间栏继续显示这一轮的 case 结果，
                # 直到下一轮新测试覆盖它。
                if passed:
                    try:
                        from . import idh_service
                        idh_service.set_work_order_sn_claim(
                            str(self.cfg.get("test_code") or ""),
                            self._claim_key_for(ds), self.task_id, "passed")
                    except Exception as e:
                        self._log(f"标记工单 SN 通过失败: {e}")
                    # relabel_required 已在身份写入成功时置位；此处只把提示带进消息
                    try:
                        from .oem_service import get_oem_service
                        get_oem_service().update_binding_result(
                            test_id=test_id, device_sn=ds, result="pass")
                    except Exception as e:
                        self._log(f"更新 OEM 绑定结果失败（忽略）: {e}")
                    pass_msg = f"Device SN {ds} 测试通过" + self._relabel_hint()
                    self._update(last_passed_sn=ds, consecutive_failures=0,
                                 total_pass=int(self.cfg.get("total_pass") or 0) + 1,
                                 last_result="pass", last_error="",
                                 current_test_id=test_id, current_step="idle",
                                 message=pass_msg)
                    if max_cycles and cycle >= max_cycles:
                        self._update(status="stopped", current_step="done",
                                     message=(f"达到计划轮次 {max_cycles}"
                                              + self._relabel_hint()),
                                     finished_at=_now())
                        try:
                            self._release_tftp()
                        except Exception:
                            pass
                        return
                    # PASS 后先预取下一号并生成 OEM，Qt 立即显示；再等旧板离线。
                    next_item = None
                    while True:
                        next_item = self._claim_item()
                        if next_item:
                            break
                        if self._stop.is_set() or getattr(self, "_stop_requested", False):
                            return
                        self._pause.set()
                        self._resume.clear()
                        self._update(status="paused", current_step="waiting_sn",
                                     message=("下一号预取失败：工单没有可用 Device SN，"
                                              "任务暂停等待补号（当前显示上一轮 SN）"))
                        self._log("PASS 后预取下一号失败，暂停等待补号")
                        if not self._wait_if_paused():
                            return
                    next_ds = str(next_item.get("device_sn") or "")
                    self._prefetched_item = next_item
                    self._update(current_device_sn=next_ds,
                                 claim_key=str(next_item.get("claim_key") or ""),
                                 current_ref_sn=str(next_item.get("ref_device_sn") or ""),
                                 current_step="waiting_unplug",
                                 message=(f"下一号 {next_ds} OEM 已就绪，"
                                          "等待旧板断电/换板"))
                    try:
                        if not (self._is_rework()
                                and self._flash_policy() == "no_flash"):
                            self._write_oem_item(next_item)
                        self._log(f"PASS 后预取下一号 Device SN={next_ds} 并生成 OEM")
                    except Exception as e:
                        self._log(f"预取下一号 OEM 生成失败（下一轮会重试）: {e}")
                    # 同一块板 SSH 不断开时绝不自动开下一轮
                    if not self._wait_for_ssh_down():
                        self._play_prompt(False, ["等待换板超时（设备未断电）"])
                        return
                    if not self._wait_for_ssh_up():
                        self._play_prompt(False, ["等待换板超时（设备未上电）"])
                        return
                else:
                    cons = int(self.cfg.get("consecutive_failures") or 0) + 1
                    try:
                        from . import idh_service
                        idh_service.set_work_order_sn_claim(
                            str(self.cfg.get("test_code") or ""),
                            self._claim_key_for(ds), self.task_id, "failed")
                    except Exception as e:
                        self._log(f"标记工单 SN 失败失败: {e}")
                    try:
                        from .oem_service import get_oem_service
                        get_oem_service().update_binding_result(
                            test_id=test_id, device_sn=ds, result="fail")
                    except Exception as e:
                        self._log(f"更新 OEM 绑定结果失败（忽略）: {e}")
                    # 用户口径：FAIL 暂停任务，通知工人检查硬件；恢复后继续用同一 SN。
                    self._retry_item = item
                    self._pause.set()
                    self._resume.clear()
                    self._update(consecutive_failures=cons,
                                 total_fail=int(self.cfg.get("total_fail") or 0) + 1,
                                 last_result="fail", last_error=err,
                                 current_test_id=test_id, current_step="waiting_retry",
                                 status="paused", pause_requested=1,
                                 message=(f"Device SN {ds} 测试失败，已暂停；"
                                          "请检查硬件后点恢复，继续使用当前 SN"
                                          + (f"：{fails[0]}" if fails else "")
                                          + self._relabel_hint()))
                    self._log(f"Device SN {ds} 测试失败，任务暂停等待人工检查/恢复")
                    return
                self._update(current_step="waiting_next", message="等待下一块板")
        except idh_service.SnPoolExhausted as e:
            pool = e.pool or {}
            self._update(status="paused", current_step="sn_exhausted",
                         message=(f"工单 SN 已用完：total={pool.get('total', 0)}, "
                                  f"pending=0, used={pool.get('used', 0)}；"
                                  "追加 SN 并重新拉产测码后可恢复"))
            self._log("工单 SN 已用完（无 pending），任务暂停，不回绕")
            self._play_prompt(False, ["工单 SN 已用完"])
            return
        except Exception as e:
            logger.exception("接口循环任务异常")
            if self._stop.is_set() or getattr(self, "_stop_requested", False):
                self._log(f"任务已停止，忽略 worker 退出异常: {e}")
                return
            # 异常退出要释放工位（暂停不释放）
            self._lease_release()
            self._play_prompt(False, [f"任务异常: {e}"])
            self._update(status="paused", current_step="error",
                         message=f"任务异常：{e}", last_error=str(e))
        finally:
            self._current_test_id = ""
            self._stop_dut_heartbeat()
            # 只有非暂停态才释放；无 SN/设备不可用属于暂停，保留租约
            if str(self.cfg.get("status") or "") not in ("paused", "pausing"):
                self._lease_release()
                self._close_station_serial()
                # 人工 stop 的 SN 释放由后台清理按 outbox 顺序处理，避免并发重复释放
                if not getattr(self, "_stop_requested", False):
                    self._release_sn_token("stopped")


class InterfaceLoopManager:
    def __init__(self):
        ensure_tables()
        self._lock = threading.Lock()
        self._create_lock = threading.Lock()
        self._tasks: dict[str, InterfaceLoopTask] = {}
        self._recover()

    def _recover(self) -> None:
        con = _db()
        try:
            rows = con.execute(
                "SELECT * FROM interface_loop_tasks "
                "WHERE status IN ('running','pausing','starting') "
                "AND COALESCE(hidden,0)=0").fetchall()
            # 上次进程退出时 stop 清理未完成的：启动后按 outbox / 状态补跑
            pending_cleanup = [dict(r) for r in con.execute(
                "SELECT * FROM interface_loop_tasks "
                "WHERE COALESCE(stop_cleanup_state,'') LIKE 'pending:%' "
                "AND COALESCE(hidden,0)=0").fetchall()]
            outbox_rows = [dict(r) for r in con.execute(
                "SELECT * FROM interface_loop_cleanup_outbox "
                "WHERE status='pending' ORDER BY id").fetchall()]
        finally:
            con.close()
        # 服务启动补登记：已在跑的 interface_loop 任务先登记 lease（公共 helper），
        # 再启动 worker；已登记的任务 start() 只续期，不再重复抢同一工位。
        backfilled = backfill_interface_leases(rows)
        for row in rows:
            t = InterfaceLoopTask(self, dict(row))
            with self._lock:
                self._tasks[t.task_id] = t
            ip = str(row["station_ip"] or "").strip()
            if backfilled and ip:
                t._lease_held = True
                t._leased_resources = [f"station:{ip}"]
            t.start()

        # outbox 是按任务顺序落库的清理动作来源；按任务起一个后台线程依次消费
        # 全部 pending 行（含点击时完整 payload 快照）。
        outbox_by_task: dict[str, dict] = {}
        for orow in outbox_rows:
            tid = str(orow.get("task_id") or "")
            if tid not in outbox_by_task:
                outbox_by_task[tid] = orow
        handled: set[str] = set()
        for tid, orow in outbox_by_task.items():
            payload = _outbox_payload(orow)
            t = self._task(tid)
            if not t:
                cfg = dict(payload.get("cfg") or {})
                cfg["id"] = tid
                t = InterfaceLoopTask(self, cfg)
                t._prefetched_item = payload.get("prefetched")
                t._reserve_token = str(payload.get("reserve_token") or "")
            if not payload:
                payload = None
            handled.add(tid)
            self._recover_stop_cleanup(t, payload, int(orow["id"]))
        for data in pending_cleanup:
            tid = str(data.get("id") or "")
            if tid in handled:
                continue
            t = self._task(tid)
            if not t:
                continue
            self._recover_stop_cleanup(t, None)
            handled.add(tid)

    def _recover_stop_cleanup(self, t: "InterfaceLoopTask",
                              payload: Optional[dict],
                              outbox_id: Optional[int] = None) -> None:
        if payload is None:
            data = dict(t.cfg)
            release = str(data.get("stop_cleanup_state") or "")
            payload = {
                "release_claim": not release.endswith(":0"),
                "test_id": str(data.get("current_test_id") or ""),
                "device_sn": str(data.get("current_device_sn") or "").strip(),
                "claim_key": str(data.get("claim_key") or "").strip(),
                "test_code": str(data.get("test_code") or "").strip(),
                "station_ip": str(data.get("station_ip") or "").strip(),
                "last_passed_sn": str(data.get("last_passed_sn") or "").strip(),
                "reserve_token": str(data.get("reserve_token") or ""),
                "prefetched": None,
                "cfg": {str(k): v for k, v in data.items()},
            }
        gen = t._bump_op_generation()
        payload["generation"] = gen
        t._log("服务启动：补跑未完成的 stop 后台清理")
        t._spawn_stop_cleanup(payload, gen, outbox_id=outbox_id)

    def list(self) -> list[dict]:
        con = _db()
        try:
            rows = con.execute(
                "SELECT * FROM interface_loop_tasks WHERE COALESCE(hidden,0)=0 "
                "ORDER BY created_at DESC").fetchall()
            out = [dict(r) for r in rows]
        finally:
            con.close()
        self._attach_serial_binding(out)
        return out

    @staticmethod
    def _attach_serial_binding(items: list[dict]) -> None:
        """列表里补 serial_bound：区分「工位没绑」和「绑了但任务还没打开」。

        任务未启动（或从没撑到每轮检查）时 serial_port 为空，前端直接显示
        "未绑定串口"会误导现场——配置里其实已经绑好了。
        """
        try:
            from .production import station_config
            stations = station_config.load().get("stations") or []
        except Exception:
            return
        by_no = {str(s.get("no")): s for s in stations}
        by_ip = {str(s.get("ip")): s for s in stations}
        for d in items:
            if str(d.get("serial_port") or "").strip():
                continue
            st = (by_no.get(str(d.get("station_no") or ""))
                  or by_ip.get(str(d.get("station_ip") or "")))
            ser = (st or {}).get("serial") or {}
            if ser.get("enabled", True) and ser.get("port_id"):
                d["serial_bound"] = str(ser["port_id"])
            else:
                d["serial_bound"] = ""

    def get(self, task_id: str) -> Optional[dict]:
        con = _db()
        try:
            row = con.execute("SELECT * FROM interface_loop_tasks WHERE id=?",
                              (task_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            runs = con.execute(
                "SELECT * FROM interface_loop_runs WHERE task_id=? ORDER BY id DESC LIMIT 30",
                (task_id,)).fetchall()
            d["runs"] = [dict(r) for r in runs]
            self._attach_serial_binding([d])
            return d
        finally:
            con.close()
    def _replace_station_tasks(self, station_ip: str) -> int:
        """停止并隐藏该工位已有任务，保证一个工位只有一个循环任务。"""
        con = _db()
        try:
            rows = con.execute(
                "SELECT id FROM interface_loop_tasks WHERE station_ip=? "
                "AND COALESCE(hidden,0)=0", (station_ip,)).fetchall()
        finally:
            con.close()
        count = 0
        for row in rows:
            tid = row["id"]
            task = self._task(tid)
            if task:
                try:
                    # 是否释放由 stop() 按“能否确认未烧录”决定；
                    # 已烧录/不确定的 claim 会保留。
                    task.stop(release_claim=True)
                    th = getattr(task, "_thread", None)
                    if th and th.is_alive():
                        th.join(timeout=10)
                except Exception as e:
                    logger.warning("停止旧工位任务 %s 失败: %s", tid, e)
            con = _db()
            try:
                con.execute("UPDATE interface_loop_tasks SET hidden=1 WHERE id=?",
                            (tid,))
                con.commit()
            finally:
                con.close()
            with self._lock:
                self._tasks.pop(tid, None)
            count += 1
        return count

    def create(self, cfg: dict) -> dict:
        ip = str(cfg.get("station_ip") or "").strip()
        if not ip:
            raise ValueError("station_ip 不能为空")
        # 同工位已有 running/pausing/paused 任务：拒绝创建，不能静默把正在
        # 跑的测试替换成「已停止」（现场 21:00 误杀过一轮）。
        con = _db()
        try:
            row = con.execute(
                "SELECT id,status FROM interface_loop_tasks WHERE station_ip=? "
                "AND status IN ('running','pausing','paused') "
                "AND COALESCE(hidden,0)=0 LIMIT 1", (ip,)).fetchone()
        finally:
            con.close()
        if row:
            raise ValueError(
                f"工位已被任务 {row['id']} 占用（{row['status']}），"
                "请先停止或等待")
        # 一个工位只保留一个任务：重复输入产测码/重新创建时覆盖旧任务
        with self._create_lock:
            replaced = self._replace_station_tasks(ip)
            if replaced:
                logger.info("工位 %s 已有 %s 个循环任务，已停止并覆盖", ip, replaced)
            con = _db()
            try:
                active = con.execute(
                    "SELECT COUNT(*) FROM interface_loop_tasks WHERE status IN "
                    "('running','pausing','paused') AND COALESCE(hidden,0)=0").fetchone()[0]
                if active >= MAX_TASKS:
                    raise ValueError(f"最多同时运行 {MAX_TASKS} 个工位循环任务")
                task_id = uuid.uuid4().hex[:12]
                now = _now()
                fields = {
                    "id": task_id,
                    "name": cfg.get("name") or f"工位{cfg.get('station_no') or ''}" or ip,
                    "station_no": str(cfg.get("station_no") or ""),
                    "station_ip": ip,
                    "test_code": str(cfg.get("test_code") or ""),
                    "wo_no": str(cfg.get("wo_no") or ""),
                    "profile": str(cfg.get("profile") or ""),
                    "test_type": str(cfg.get("test_type") or ""),
                    "product_model": str(cfg.get("product_model") or ""),
                    "test_options": json.dumps(cfg.get("test_options") or {}, ensure_ascii=False),
                    "oem_config": json.dumps(cfg.get("oem_config") or {}, ensure_ascii=False),
                    "order_type": str(cfg.get("order_type") or "production"),
                    "identity_policy": str(cfg.get("identity_policy") or "keep"),
                    "flash_policy": str(cfg.get("flash_policy") or "flash"),
                    "max_cycles": int(cfg.get("max_cycles") or 0),
                    "max_consecutive_failures": max(1, int(cfg.get("max_consecutive_failures") or 3)),
                    "sn_same_wait_seconds": max(1, int(cfg.get("sn_same_wait_seconds") or 30)),
                    "sn_same_retries": max(1, int(cfg.get("sn_same_retries") or 3)),
                    "test_timeout": int(cfg.get("test_timeout") or 3600),
                    "status": "running",
                    "pause_requested": 0,
                    "hidden": 0,
                    "current_cycle": 0,
                    "current_step": "starting",
                    "message": "任务已创建",
                    "total_pass": 0,
                    "total_fail": 0,
                    "consecutive_failures": 0,
                    "created_at": now,
                    "updated_at": now,
                    "started_at": now,
                }
                cols = ",".join(fields.keys())
                marks = ",".join("?" for _ in fields)
                con.execute(f"INSERT INTO interface_loop_tasks({cols}) VALUES({marks})",
                            list(fields.values()))
                con.commit()
                row = con.execute("SELECT * FROM interface_loop_tasks WHERE id=?",
                                  (task_id,)).fetchone()
            finally:
                con.close()
        task = InterfaceLoopTask(self, dict(row))
        with self._lock:
            self._tasks[task_id] = task
        task.pregenerate_oem()
        task.start()
        return self.get(task_id) or {}

    def _task(self, task_id: str) -> Optional[InterfaceLoopTask]:
        with self._lock:
            t = self._tasks.get(task_id)
        if t:
            return t
        con = _db()
        try:
            row = con.execute("SELECT * FROM interface_loop_tasks WHERE id=?",
                              (task_id,)).fetchone()
        finally:
            con.close()
        if not row:
            return None
        t = InterfaceLoopTask(self, dict(row))
        with self._lock:
            self._tasks[task_id] = t
        return t

    def start(self, task_id: str) -> Optional[dict]:
        t = self._task(task_id)
        if not t:
            return None
        t.start()
        return self.get(task_id)

    def pause(self, task_id: str) -> Optional[dict]:
        t = self._task(task_id)
        return t.pause() if t else None

    def resume(self, task_id: str,
               max_cycles: Optional[int] = None) -> Optional[dict]:
        t = self._task(task_id)
        return t.resume(max_cycles=max_cycles) if t else None

    def stop(self, task_id: str) -> Optional[dict]:
        t = self._task(task_id)
        return t.stop() if t else None

    def delete(self, task_id: str) -> Optional[dict]:
        t = self._task(task_id)
        if not t:
            return None
        t.delete()
        try:
            t._wait_background(timeout=BG_JOIN_TIMEOUT)
        except Exception:
            pass
        with self._lock:
            self._tasks.pop(task_id, None)
        return {"id": task_id, "status": "deleted"}


_manager: Optional[InterfaceLoopManager] = None
_manager_lock = threading.Lock()


def get_interface_loop_manager() -> InterfaceLoopManager:
    global _manager
    if _manager is None:
        with _manager_lock:
            if _manager is None:
                _manager = InterfaceLoopManager()
    return _manager
