"""多工位循环产测任务。

每个工位一个 StationTask，最多 10 个；任务持久化到 results.db，支持：
- 创建/列表/详情/删除（取消）
- 暂停（默认当前设备测完再停）/恢复
- 记录每轮 SN/MAC/结果/test_id
- 服务重启后恢复 running 任务

TFTP 只使用一个共享根目录；每工位的 OEM 文件名按 IP 区分：
  ipaddr=192.168.1.4 -> oem_192_168_1_4.bin
"""
from __future__ import annotations

import json
import logging
import os
import random
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from ...config import Config
from .. import station_lease, storage_service
from . import firmware_service, oem_bin, oem_text
from .flow_manager import (
    OEM_TFTP_DIR, apply_dts_line_inference, get_flow_manager, line_from_dts,
    load_config, product_tftp_dir, station_oem_name,
)
from .tftp_server import get_tftp_server

logger = logging.getLogger(__name__)


def sn_natural_key(value) -> tuple:
    """SN/MAC 自然序键：按尾部数字数值排序（SN2 < SN10），非数字回退字符串序。"""
    text = str(value or "").strip()
    m = re.match(r"^(.*?)(\d+)$", text)
    if m:
        return (m.group(1), int(m.group(2)), text)
    return (text, -1, text)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _db():
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=20)
    con.row_factory = sqlite3.Row
    return con


# 工位互斥：与 interface_loop 共用 station:<ip> 租约
LEASE_KIND = "production"
LEASE_TTL_SECONDS = 120
FLASH_WAIT_SECONDS = 300
LEASE_HEARTBEAT_SECONDS = 30


def product_tftp_base() -> Path:
    """产品 TFTP 目录的父目录：data/Firmware（不是 /data/tftp）。"""
    try:
        return Path(firmware_service.firmware_dir(load_config())).parent
    except Exception:
        return Config.ATHENA2_ROOT / "data" / "Firmware"


def local_product_tftp_dir(line: str) -> Path:
    name = str(line or "SM13").strip().upper() or "SM13"
    d = product_tftp_base() / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def task_tftp_root(line: str, raw: str = "") -> Path:
    """任务级 TFTP root：按产品线落到 /data/tftp/<LINE>。

    页面传空或传全局共享目录时，自动换成产品专属目录并创建；产品目录只存
    本产品的 oem_<IP>.bin，固件包文件由 TFTP 服务从固件包 extra_root 提供。
    显式传其它自定义目录时保留并创建。
    """
    text = str(raw or "").strip()
    if text:
        p = Path(text)
        if not p.is_absolute():
            p = Config.ATHENA2_ROOT / p
        p = p.resolve()
        if p == Path(OEM_TFTP_DIR).resolve():
            return local_product_tftp_dir(line)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return local_product_tftp_dir(line)


def _log_dir() -> Path:
    p = storage_service.logs_dir() / "production" / "tasks"
    p.mkdir(parents=True, exist_ok=True)
    return p


_SESSION_MARK = "===== 任务会话开始 ====="


def _rotate_task_log(task_id: str) -> None:
    """工位任务被新一次任务复用时，旧日志改名留存，避免新任务看到上一单日志。"""
    try:
        p = _log_dir() / f"{task_id}.log"
        if p.exists() and p.stat().st_size > 0:
            ts = datetime.now().strftime("%Y%m%d-%H%M%S")
            p.rename(p.with_name(f"{task_id}.{ts}.log"))
    except Exception as e:
        logger.warning("轮转工位任务日志失败（忽略）: %s", e)


def _is_pool_conflict(error: str) -> bool:
    """多工位同时取号时，后到的流程会认领失败；这属于正常竞争，不算一轮测试失败。"""
    text = str(error or "")
    return any(k in text for k in ("已被占用", "不能用于生产", "请刷新后重选", "请换号"))


def _work_order_sns(con, wo_no: str, test_code: str) -> set[str]:
    """取任务工单下的全部 SN（历史工单快照优先，其次号池/烧录绑定）。"""
    sns: set[str] = set()
    code = str(test_code or "").strip().upper()
    if code:
        try:
            row = con.execute(
                "SELECT payload_json FROM idh_work_orders WHERE test_code=?",
                (code,)).fetchone()
            if row:
                data = json.loads(row["payload_json"] or "{}")
                for item in data.get("items") or []:
                    sn = str(item.get("sn") or "").strip()
                    if sn:
                        sns.add(sn)
                for sn in data.get("sn_list") or []:
                    sn = str(sn or "").strip()
                    if sn:
                        sns.add(sn)
        except Exception:
            pass
    wo = str(wo_no or "").strip()
    if not sns and wo:
        for table in ("oem_sn_pool", "oem_bindings"):
            try:
                rows = con.execute(
                    f"SELECT sn0,sn1 FROM {table} WHERE batch=?", (f"IDH-{wo}",))
                for r in rows:
                    for sn in (r["sn0"], r["sn1"]):
                        sn = str(sn or "").strip()
                        if sn:
                            sns.add(sn)
            except Exception:
                continue
            if sns:
                break
    return sns


def ensure_task_tables() -> None:
    station_lease.ensure_table()
    con = _db()
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS station_tasks (
                id TEXT PRIMARY KEY,
                name TEXT,
                station_ip TEXT UNIQUE,
                line TEXT,
                server_ip TEXT,
                firmware TEXT,
                tftp_root TEXT,
                station_no TEXT,
                test_options TEXT,
                wo_no TEXT,
                wo_id TEXT,
                test_code TEXT,
                idh_task_no TEXT,
                idh_task_id TEXT,
                profile TEXT,
                product_type TEXT,
                module_type TEXT,
                product TEXT,
                chip TEXT,
                hw_version TEXT,
                test_timeout INTEGER DEFAULT 3600,
                dts_type TEXT,
                restore_dts TEXT,
                test_type TEXT,
                max_cycles INTEGER DEFAULT 0,
                max_consecutive_failures INTEGER DEFAULT 3,
                wait_down_timeout INTEGER DEFAULT 600,
                status TEXT DEFAULT 'running',
                hidden INTEGER DEFAULT 0,
                pause_requested INTEGER DEFAULT 0,
                current_cycle INTEGER DEFAULT 0,
                current_sn TEXT,
                current_mac TEXT,
                current_sn_id INTEGER,
                current_mac_id INTEGER,
                current_flow_id TEXT,
                current_test_id TEXT,
                current_step TEXT,
                message TEXT,
                consecutive_failures INTEGER DEFAULT 0,
                total_pass INTEGER DEFAULT 0,
                total_fail INTEGER DEFAULT 0,
                last_result TEXT,
                test_step TEXT,
                test_passed INTEGER DEFAULT 0,
                test_failed INTEGER DEFAULT 0,
                tftp_done INTEGER DEFAULT 0,
                tftp_total INTEGER DEFAULT 0,
                created_at TEXT,
                updated_at TEXT,
                started_at TEXT,
                finished_at TEXT,
                last_error TEXT
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS station_task_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT,
                cycle INTEGER,
                sn0 TEXT, sn1 TEXT,
                mac0 TEXT, mac1 TEXT,
                device_ip TEXT,
                dts_type TEXT,
                flow_id TEXT,
                test_id TEXT,
                result TEXT,
                error TEXT,
                started_at TEXT,
                finished_at TEXT
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_task_runs_task "
                    "ON station_task_runs(task_id, id)")
        cols = {r[1] for r in con.execute("PRAGMA table_info(station_tasks)")}
        for col, typ in (("server_ip", "TEXT"), ("product", "TEXT"),
                         ("chip", "TEXT"), ("hw_version", "TEXT"),
                         ("test_timeout", "INTEGER DEFAULT 3600"),
                         ("last_result", "TEXT"), ("test_step", "TEXT"),
                         ("test_passed", "INTEGER DEFAULT 0"),
                         ("test_failed", "INTEGER DEFAULT 0"),
                         ("hidden", "INTEGER DEFAULT 0"),
                         ("current_test_id", "TEXT"), ("tftp_root", "TEXT"),
                         ("station_no", "TEXT"), ("test_options", "TEXT"),
                         ("wo_no", "TEXT"), ("wo_id", "TEXT"),
                         ("test_code", "TEXT"), ("idh_task_no", "TEXT"),
                         ("idh_task_id", "TEXT"),
                         ("tftp_done", "INTEGER DEFAULT 0"),
                         ("tftp_total", "INTEGER DEFAULT 0"),
                         ("atft_clear", "TEXT"),
                         ("prefetched_pending", "INTEGER DEFAULT 0")):
            if col not in cols:
                con.execute(f"ALTER TABLE station_tasks ADD COLUMN {col} {typ}")
        con.commit()
    finally:
        con.close()


def _release_unburned_used(con, row: dict) -> int:
    """释放任务行上「预占 used 但未烧 OEM 且 last_result!=pass」的号回 unused。

    已产生 oem_bindings(result=pass) 或本轮 last_result=pass 的号保持 used。
    """
    if str(row.get("last_result") or "").lower() == "pass":
        return 0
    sid = row.get("current_sn_id")
    mid = row.get("current_mac_id")
    released = 0
    try:
        if sid:
            sn = con.execute("SELECT sn0, sn1 FROM oem_sn_pool WHERE id=?",
                             (sid,)).fetchone()
            if sn:
                bound = con.execute(
                    "SELECT 1 FROM oem_bindings WHERE (sn0=? OR sn1=?) "
                    "AND result='pass' LIMIT 1",
                    (sn["sn0"], sn["sn1"])).fetchone()
                if not bound:
                    cur = con.execute(
                        "UPDATE oem_sn_pool SET status='unused', reserve_token=NULL, "
                        "reserved_at=NULL WHERE id=? AND status='used'", (sid,))
                    released += int(cur.rowcount or 0)
        if mid:
            mac = con.execute("SELECT mac0, mac1 FROM oem_mac_pool WHERE id=?",
                              (mid,)).fetchone()
            if mac:
                bound = con.execute(
                    "SELECT 1 FROM oem_bindings WHERE (mac0=? OR mac1=?) "
                    "AND result='pass' LIMIT 1",
                    (mac["mac0"], mac["mac1"])).fetchone()
                if not bound:
                    cur = con.execute(
                        "UPDATE oem_mac_pool SET status='unused', reserve_token=NULL, "
                        "reserved_at=NULL WHERE id=? AND status='used'", (mid,))
                    released += int(cur.rowcount or 0)
    except Exception:
        pass
    return released


class StationTask:
    def __init__(self, manager: "StationTaskManager", task_id: str, cfg: dict):
        self.manager = manager
        self.task_id = task_id
        self.cfg = dict(cfg)
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._resume = threading.Event()
        self._resume.set()
        self._thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._current_flow_id = ""
        # 本轮「清 ATFT 后等待重启刷机」的起始时间（auto_tftp 模式提示用）
        self._flash_started = 0.0
        # PASS 后预取并已生成 OEM 的下一组 SN/MAC；下一轮直接沿用，避免
        # _pick_retry 因批次/状态差异跳过已预取号再 _pick_next 造成跳号
        self._prefetched_pair = None
        # 上一轮 PASS 的板身份快照（换板判定用）与“人工确认已换板”兜底标志
        self._last_passed_identity: dict = {}
        self._round_board_identity: dict = {}
        self._board_swap_confirmed = False
        self._tcp_fail_count = 0
        self._prefetched_pending = int(cfg.get("prefetched_pending") or 0) if cfg else 0
        # 上一轮实际测试的 SN/MAC id（mark_defective 只针对它，不污染预取号）
        self._last_tested_sn_id = cfg.get("current_sn_id") if cfg else None
        self._last_tested_mac_id = cfg.get("current_mac_id") if cfg else None
        self._consecutive = int(cfg.get("consecutive_failures") or 0)
        self._cycle = int(cfg.get("current_cycle") or 0)
        # 工位租约：暂停不释放；停止/结束/异常释放
        self._lease_owner = f"production:{self.task_id}"
        self._lease_held = False
        self._leased_resources: list[str] = []
        self._shared_lease = ""
        self._lease_stop = threading.Event()
        self._lease_thread: threading.Thread | None = None

    # ------------------------------------------------------------ 工位互斥
    def _lease_resources(self) -> list[str]:
        ip = str(self.cfg.get("station_ip") or "").strip()
        return [f"station:{ip}"] if ip else []

    def _lease_tftp_resource(self) -> str:
        """TFTP root 是同一产品线多工位共享的，用共享租约登记，不独占。"""
        try:
            root = task_tftp_root(str(self.cfg.get("line") or "SM13"),
                                  self.cfg.get("tftp_root", ""))
            return f"tftp:{root}"
        except Exception:
            return ""

    def _lease_acquire_shared(self) -> None:
        res = self._lease_tftp_resource()
        if not res:
            return
        try:
            station_lease.acquire_shared(
                res, LEASE_KIND, self._lease_owner,
                device_ip=str(self.cfg.get("station_ip") or ""),
                ttl=LEASE_TTL_SECONDS)
            self._shared_lease = res
        except Exception as e:
            self._log(f"TFTP 共享租约登记异常（忽略）: {e}")

    def _lease_acquire_or_block(self) -> bool:
        """启动前获取工位租约；冲突时不启动并写清占用方。"""
        resources = self._lease_resources()
        if not resources:
            return True
        if self._lease_held and resources == self._leased_resources:
            return True
        try:
            res = station_lease.acquire(
                resources, LEASE_KIND, self._lease_owner,
                ttl=LEASE_TTL_SECONDS,
                device_ip=str(self.cfg.get("station_ip") or ""))
        except Exception as e:
            # 租约异常不能把生产任务拦死；记录后按无租约继续
            self._log(f"工位互斥 acquire 异常（忽略，继续启动）: {e}")
            return True
        if not res.get("ok"):
            owner = station_lease.owner_text(res)
            station = resources[0].split(":", 1)[-1]
            msg = f"工位 {station} 已被 {owner} 占用，生产任务未启动"
            self._update(status="stopped", current_step="station_busy",
                         message=msg, last_error=msg, finished_at=_now(),
                         current_flow_id="")
            self._log(msg)
            return False
        self._lease_held = True
        self._leased_resources = resources
        self._lease_acquire_shared()
        return True

    def _lease_heartbeat(self) -> None:
        if not self._lease_held:
            return
        try:
            station_lease.heartbeat(self._leased_resources, LEASE_KIND,
                                    self._lease_owner, ttl=LEASE_TTL_SECONDS)
            if self._shared_lease:
                station_lease.heartbeat_shared(self._shared_lease,
                                               self._lease_owner,
                                               ttl=LEASE_TTL_SECONDS)
        except Exception as e:
            self._log(f"工位互斥 heartbeat 异常（忽略）: {e}")

    def _lease_start_heartbeat(self) -> None:
        if self._lease_thread and self._lease_thread.is_alive():
            return
        self._lease_stop.clear()

        def _loop():
            while not self._lease_stop.wait(LEASE_HEARTBEAT_SECONDS):
                if not self._lease_held:
                    return
                self._lease_heartbeat()

        self._lease_thread = threading.Thread(
            target=_loop, daemon=True, name=f"station-lease-{self.task_id}")
        self._lease_thread.start()

    def _lease_stop_heartbeat(self) -> None:
        self._lease_stop.set()

    def _lease_release(self) -> None:
        if not self._lease_held:
            return
        resources = list(self._leased_resources)
        shared = self._shared_lease
        self._lease_held = False
        self._leased_resources = []
        self._shared_lease = ""
        try:
            station_lease.release(resources, LEASE_KIND, self._lease_owner)
            if shared:
                station_lease.release_shared(shared, self._lease_owner)
        except Exception as e:
            self._log(f"工位互斥 release 异常（忽略）: {e}")

    def adopt_lease(self, resources: list[str], shared: str = "") -> None:
        """create() 已提前抢占时，把租约交给任务对象，避免重复 acquire。"""
        self._lease_held = True
        self._leased_resources = list(resources)
        self._shared_lease = shared or ""

    # ------------------------------------------------------------------ 控制
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        if not self._lease_acquire_or_block():
            return
        self._stop.clear()
        self._lease_start_heartbeat()
        self._log(_SESSION_MARK)
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f"station-task-{self.task_id}")
        self._thread.start()

    def pause(self) -> dict:
        self._pause.set()
        self._resume.clear()
        fid = self._current_flow_id
        step = ""
        if fid:
            try:
                step = (get_flow_manager().get(fid) or {}).get("step", "")
            except Exception:
                step = ""
        if fid and step == "testing":
            # 接口测试期间暂停：立即中止当前测试，进入 paused
            try:
                get_flow_manager().abort(fid)
            except Exception:
                pass
            status, msg = "pausing", "正在暂停接口测试…"
        elif fid:
            status, msg = "pausing", "当前阶段完成后暂停"
        else:
            status, msg = "paused", "已暂停"
        self._update(pause_requested=1, status=status, message=msg)
        # pause 时释放「仅预占 used、未烧 OEM 且未 PASS」的号回 unused；
        # 恢复后 _pick_retry 仍可沿用同一 id（已烧 OEM/last_result=pass 保持 used）
        try:
            con = _db()
            try:
                _release_unburned_used(con, dict(self.cfg))
                con.commit()
            finally:
                con.close()
        except Exception:
            pass
        self._log("收到暂停请求" + (f"，{msg}" if status == "pausing" else ""))
        return self.manager.get(self.task_id)

    def resume(self) -> dict:
        self._pause.clear()
        self._resume.set()
        # 恢复/继续时清空上一轮测试用例结果
        reset = {"pause_requested": 0, "status": "running", "message": "已恢复",
                 "test_step": "", "test_passed": 0, "test_failed": 0,
                 "last_result": "", "last_error": "", "current_test_id": "",
                 "finished_at": None, "consecutive_failures": 0}
        if not self._thread or not self._thread.is_alive():
            reset["current_step"] = "waiting_power_off"
            self._update(**reset)
            self.start()
        else:
            self._update(**reset)
        self._log("任务已恢复")
        return self.manager.get(self.task_id)

    def confirm_board_swap(self) -> dict:
        """人工兜底：确认已换板/继续下一台（仅放行一次，不默认跳过安全校验）。"""
        self._board_swap_confirmed = True
        self._pause.clear()
        self._resume.set()
        self._update(pause_requested=0, status="running",
                     message="已人工确认换板，继续下一台（下一号已预取）")
        self._log("人工确认已换板/继续下一台")
        if not self._thread or not self._thread.is_alive():
            self.start()
        return self.manager.get(self.task_id)

    def cancel(self, release_pool: bool = True) -> dict:
        self._stop.set()
        self._resume.set()
        fid = self._current_flow_id
        if fid:
            try:
                get_flow_manager().abort(fid)
            except Exception:
                pass
        self._update(status="stopping", hidden=1, message="正在取消…")
        self._log("收到取消请求")
        # 任务可能处于 paused 且没有存活线程（例如服务重启后），直接收尾
        if not self._thread or not self._thread.is_alive():
            if release_pool:
                self._release_claims()
            self._lease_stop_heartbeat()
            self._lease_release()
            self._update(status="stopped", hidden=1, message="已取消",
                         finished_at=_now(), current_step="stopped",
                         current_flow_id="")
        return self.manager.get(self.task_id)

    def mark_defective(self) -> dict:
        """标记当前产品不良：SN/MAC 置为 defective，不再分配；任务停止。

        R3：PASS 后已预取下一号时 current_* 已指向预取号，不能把预取号标
        defective；只针对上一轮实际测试的 SN/MAC（_last_tested_*）。
        """
        prefetched = getattr(self, "_prefetched_pair", None)
        sna = getattr(self, "_last_tested_sn_id", None)
        maca = getattr(self, "_last_tested_mac_id", None)
        if sna is None and not prefetched:
            sna = self.cfg.get("current_sn_id")
            maca = self.cfg.get("current_mac_id")
        if sna is None and prefetched:
            self._log("当前显示为已预取下一号，拒绝标记不良（不会污染预取号）")
            self.cancel(release_pool=False)
            return self.manager.get(self.task_id)
        con = _db()
        try:
            for table, rid in (("oem_sn_pool", sna), ("oem_mac_pool", maca)):
                if rid:
                    con.execute(
                        f"UPDATE {table} SET status='defective', "
                        f"reserve_token=NULL, reserved_at=NULL WHERE id=?", (rid,))
            con.commit()
        finally:
            con.close()
        self._log("已标记当前产品不良，SN/MAC 不再分配")
        self.cancel(release_pool=False)
        return self.manager.get(self.task_id)

    def delete(self) -> dict:
        """删除任务并清空数据；本轮 SN/MAC 无论通过与否都还回号池。"""
        self._stop.set()
        self._resume.set()
        fid = self._current_flow_id
        if fid:
            try:
                get_flow_manager().abort(fid)
            except Exception:
                pass
        th = getattr(self, "_thread", None)
        if th and th.is_alive():
            th.join(timeout=10)
        self._prefetched_pair = None
        self._prefetched_pending = 0
        try:
            self._update(prefetched_pending=0)
        except Exception:
            pass
        self._lease_stop_heartbeat()
        self._lease_release()
        if self._oem_burned_for_current():
            # OEM 已写入 boot 分区：SN/MAC 保持 used，不能再给别的板使用
            self._log("OEM 已写入 boot 分区，删除任务时 SN/MAC 保持 used，不释放")
        else:
            self._release_claims(force=True)
        con = _db()
        try:
            con.execute("DELETE FROM station_task_runs WHERE task_id=?",
                        (self.task_id,))
            con.execute("DELETE FROM station_tasks WHERE id=?", (self.task_id,))
            con.commit()
        finally:
            con.close()
        self._log("任务已删除，SN/MAC 已释放回号池")
        return {"id": self.task_id, "status": "deleted"}

    # ------------------------------------------------------------------ DB
    def _update(self, **kw) -> None:
        kw["updated_at"] = _now()
        with self._state_lock:
            self.cfg.update(kw)
            sets = ",".join(f"{k}=?" for k in kw)
            vals = list(kw.values()) + [self.task_id]
            con = _db()
            try:
                con.execute(f"UPDATE station_tasks SET {sets} WHERE id=?", vals)
                con.commit()
            finally:
                con.close()

    def _log(self, msg: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
        logger.info("[%s] %s", self.task_id, msg)
        try:
            with open(_log_dir() / f"{self.task_id}.log", "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    # ------------------------------------------------------------------ SSH
    @staticmethod
    def _ssh_ok(ip: str) -> bool:
        if not ip:
            return False
        out = get_flow_manager()._ssh_cmd(ip, "echo station-ready")
        return bool(out) and not out.startswith("[ssh 失败]")

    def _wait_ssh(self, ip: str, up: bool, timeout: float) -> bool:
        deadline = time.time() + max(1.0, timeout)
        while time.time() < deadline:
            if self._stop.is_set():
                return False
            if not up and self._pause.is_set():
                return False
            if self._ssh_ok(ip) == up:
                return True
            time.sleep(3)
        return False

    def _clean_marker(self, ip: str) -> None:
        if not self._ssh_ok(ip):
            return
        try:
            get_flow_manager()._ssh_cmd(
                ip, "rm -f /mnt/sd/auto_tftp.done; sync")
            self._log("已清理 SD 标记 auto_tftp.done")
        except Exception as e:
            self._log(f"清理 SD 标记失败（忽略）: {e}")

    def _release_claims(self, force: bool = False) -> None:
        """任务取消/服务重启时，释放本轮可能占用的号。

        创建任务时预取的号是 used；如果本轮没有测试通过（取消/失败/还没
        开始跑），取消任务要把它释放回 unused，否则会被永久占着。
        本轮已通过的号默认保持 used；删除任务时 force=True，连同已通过的
        SN/MAC 一起还回池子。
        """
        sna = self.cfg.get("current_sn_id")
        maca = self.cfg.get("current_mac_id")
        if not sna and not maca:
            return
        keep_used = (not force and (
            str(self.cfg.get("last_result") or "").lower() == "pass"
            or self._oem_burned_for_current()))
        statuses = ["reserved", "burning", "retry"]
        if not keep_used:
            statuses.append("used")
        marks = ",".join("?" for _ in statuses)
        con = _db()
        try:
            for table, rid in (("oem_sn_pool", sna), ("oem_mac_pool", maca)):
                if rid:
                    con.execute(
                        f"UPDATE {table} SET status='unused', reserve_token=NULL, "
                        f"reserved_at=NULL WHERE id=? AND status IN ({marks})",
                        [rid] + statuses)
            con.commit()
        finally:
            con.close()

    def _oem_burned_for_current(self) -> bool:
        """本轮 SN/MAC 是否已经写入过 boot 分区（有 oem_bindings 或已出结果）。"""
        sna = self.cfg.get("current_sn_id")
        maca = self.cfg.get("current_mac_id")
        if not sna and not maca:
            return False
        con = _db()
        try:
            sn = (con.execute("SELECT * FROM oem_sn_pool WHERE id=?",
                              (sna,)).fetchone() if sna else None)
            if sn:
                row = con.execute(
                    "SELECT 1 FROM oem_bindings WHERE (sn0=? OR sn1=?) "
                    "AND result='pass' LIMIT 1",
                    (sn["sn0"], sn["sn1"])).fetchone()
                if row:
                    return True
        except Exception:
            pass
        finally:
            con.close()
        # 有 pass 结果但没有 binding 记录：测试通过说明 OEM 已正常写入，保留占用。
        # fail 且没有 binding（典型是 SSH 后 OEM 检查失败）→ 释放资源。
        return str(self.cfg.get("last_result") or "").lower() == "pass"

    # ------------------------------------------------------------------ 循环
    def _wait_if_paused(self) -> bool:
        if not self._pause.is_set():
            return not self._stop.is_set()
        self._update(status="paused", message="已暂停", current_step="paused")
        self._log("任务暂停，等待恢复")
        self._resume.wait()
        if self._stop.is_set():
            return False
        self._update(status="running", message="已恢复")
        self._log("任务恢复")
        return True

    def _read_board_identity(self, ip: str) -> dict:
        """读取当前板身份（OEM DEVICE_SN/MAC + 可选硬件 UID/boot_id）。

        仅用于换板判定，不写入号池；读取失败返回空 dict。
        """
        out: dict = {}
        if not ip:
            return out
        try:
            from ..oem_service import get_oem_service
            oem = get_oem_service().read_device_oem(ip, timeout=5)
            out["device_sn"] = str(oem.get("sn1") or oem.get("sn0") or "").strip()
            out["mac0"] = str(oem.get("mac0") or "").strip()
            out["mac1"] = str(oem.get("mac1") or "").strip()
            out["mac"] = out["mac0"]
        except Exception:
            pass
        try:
            from .flow_manager import get_flow_manager
            fm = get_flow_manager()
            cmd = ("cat /proc/sys/kernel/random/boot_id 2>/dev/null; "
                   "echo '---'; "
                   "(cat /sys/class/socinfo/soc_uid 2>/dev/null || "
                   "cat /proc/device-tree/serial-number 2>/dev/null || "
                   "cat /sys/block/mmcblk0/device/cid 2>/dev/null || "
                   "cat /sys/block/mmcblk1/device/cid 2>/dev/null) | tr -d '\\0'")
            text = fm._ssh_cmd(ip, cmd) or ""
            if "[ssh 失败]" not in text:
                parts = text.split("---", 1)
                boot_id = (parts[0] or "").strip().splitlines()
                if boot_id:
                    out["boot_id"] = boot_id[0].strip()
                if len(parts) > 1:
                    uid_lines = [x.strip() for x in parts[1].splitlines() if x.strip()]
                    if uid_lines:
                        out["board_uid"] = uid_lines[0].strip()
        except Exception:
            pass
        return out

    def _board_identity_from_heartbeat(self, test_id: str) -> dict | None:
        """从心跳 listener 取当前最关心 test_id 的最近一包身份。"""
        try:
            from .dut_heartbeat import get_heartbeat_listener
            listener = get_heartbeat_listener(start=False)
            rec = listener.store.get(test_id) if test_id else None
            if not rec:
                return None
            return {
                "device_sn": rec.get("device_sn") or "",
                "boot_id": rec.get("boot_id") or "",
                "board_uid": rec.get("board_uid") or "",
                "mac": rec.get("mac") or "",
                "online": bool(rec.get("online")),
                "age": rec.get("age", 0.0),
                "seq": rec.get("seq", 0),
            }
        except Exception:
            return None

    def _fast_tcp_probe(self, ip: str, port: int = 22,
                        timeout: float = 1.0) -> bool:
        """快速 TCP 22 探测（心跳缺失时回退）：1s 超时。"""
        if not ip:
            return False
        import socket as _socket
        try:
            with _socket.create_connection((ip, port), timeout=timeout):
                return True
        except Exception:
            return False

    def _wait_for_board_power_off(self, ip: str, timeout: float,
                                  old_identity: dict | None = None
                                  ) -> tuple[str, dict]:
        """PASS 后等待旧板离线（断电/换板），再允许下一轮开测。

        口径（2026-12-29）：PASS 后断电重启一律进入下一号/新 OEM；device_sn /
        boot_id 只用于日志/展示/心跳身份记录，不再作为“同板重启请换板”的拦截条件。

        返回 (outcome, new_identity)：
        - "new_board"：已观察到旧板离线，且新板/旧板重新上线（允许开下一轮）；
        - "timeout"：等待离线或新板上线超时（调用方暂停提示）；
        - "stopped"：任务被停止。

        判定：
        - 心跳优先（200ms 一包、默认 600ms 无包判离线）；只要心跳仍持续在线，
          同一块板未断电 → 不进入下一轮；
        - 一旦心跳消失/超时判旧板离线，随后无论新板 device_sn 是否相同（同板
          断电重启也按下一台处理），都允许使用已预取的下一号开测；
        - 心跳缺失回退快速 TCP 22 探测（1s 超时、1s 间隔、连续 2 次失败判离线）。
        """
        if not ip:
            return "new_board", {}
        old = old_identity or {}
        hb_cfg: dict = {}
        get_heartbeat_listener = None
        try:
            from .dut_heartbeat import heartbeat_config, get_heartbeat_listener
            hb_cfg = heartbeat_config()
        except Exception:
            pass
        grace = float(hb_cfg.get("grace_seconds") or 0.6)
        test_id = str(self.cfg.get("current_test_id") or "")
        listener = None
        if get_heartbeat_listener and hb_cfg.get("enabled", True):
            try:
                listener = get_heartbeat_listener(start=False)
            except Exception:
                listener = None
        deadline = time.time() + max(1.0, float(timeout or 0))
        paused_ev = getattr(self, "_pause", None)
        poll_s = min(0.2, max(0.05, grace / 3.0))

        def _hb_ident(rec: dict) -> dict:
            return {
                "device_sn": rec.get("device_sn") or "",
                "boot_id": rec.get("boot_id") or "",
                "board_uid": rec.get("board_uid") or "",
                "mac": rec.get("mac") or "",
            }

        def _hb_now() -> dict | None:
            if listener is None or not test_id:
                return None
            try:
                return listener.store.get(test_id, grace=grace)
            except Exception:
                return None

        # 1) 等旧板离线：心跳持续在线（同一块板未断电）不能进入下一轮
        offline = False
        while time.time() < deadline:
            if self._stop.is_set():
                return "stopped", {}
            if paused_ev is not None and paused_ev.is_set() \
                    and not self._wait_if_paused():
                return "stopped", {}
            hb = _hb_now()
            if hb is not None:
                if float(hb.get("age") or 0.0) <= grace:
                    ident = _hb_ident(hb)
                    old_sn = str(old.get("device_sn") or "").strip()
                    new_sn = str(ident.get("device_sn") or "").strip()
                    if old_sn and new_sn and old_sn.upper() != new_sn.upper():
                        # 旧板已不再心跳、出现新板身份：按换板处理，允许下一轮
                        self._log(
                            f"心跳显示新板身份变化: {old_sn} -> {new_sn}"
                            "（记录用，不拦截）")
                        return "new_board", ident
                    # 同一块板仍在心跳（未断电）→ 继续等，不能当场重烧
                    time.sleep(poll_s)
                    continue
                offline = True
                self._log(f"心跳超过 {int(grace * 1000)}ms 无包，判旧板离线")
                break
            # 心跳缺失：快速 TCP 22 探测（1s 超时、1s 间隔、连续 2 次失败）
            tcp_fail = int(getattr(self, "_tcp_fail_count", 0) or 0)
            if self._fast_tcp_probe(ip):
                self._tcp_fail_count = 0
                # 仍在线：读取身份仅记录日志，不拦截
                cur = self._read_board_identity(ip)
                old_sn = str(old.get("device_sn") or "").strip()
                new_sn = str(cur.get("device_sn") or "").strip()
                if old_sn and new_sn and old_sn.upper() != new_sn.upper():
                    self._log(
                        f"SSH 显示新板身份变化: {old_sn} -> {new_sn}"
                        "（记录用，不拦截）")
                    return "new_board", cur
                time.sleep(1.0)
                continue
            tcp_fail += 1
            self._tcp_fail_count = tcp_fail
            if tcp_fail >= 2:
                offline = True
                self._log("TCP 22 连续 2 次不可达，判旧板离线")
                break
            time.sleep(1.0)
        if not offline:
            self._log(f"等待设备断电/离线超时（{int(timeout)}s）")
            return "timeout", {}

        # 2) 旧板已离线：等设备重新上线（心跳恢复或 TCP 可达）即可开下一轮；
        #    不比较 device_sn（同板断电重启也按下一台处理），仅记录日志。
        while time.time() < deadline:
            if self._stop.is_set():
                return "stopped", {}
            if paused_ev is not None and paused_ev.is_set() \
                    and not self._wait_if_paused():
                return "stopped", {}
            hb = _hb_now()
            if hb is not None and float(hb.get("age") or 0.0) <= grace:
                ident = _hb_ident(hb)
                self._log(
                    f"心跳确认设备重新上线: device_sn={ident.get('device_sn') or '-'} "
                    f"boot_id={ident.get('boot_id') or '-'}"
                    f"（旧={old.get('device_sn') or '-'}；记录用，不拦截）")
                return "new_board", ident
            if hb is None or float(hb.get("age") or 0.0) > grace:
                if self._fast_tcp_probe(ip):
                    cur = self._read_board_identity(ip)
                    self._log(
                        f"TCP/SSH 确认设备重新上线: device_sn="
                        f"{cur.get('device_sn') or '-'}（记录用，不拦截）")
                    return "new_board", cur
                time.sleep(1.0)
                continue
            time.sleep(poll_s)
        self._log(f"等待设备重新上线超时（{int(timeout)}s）")
        return "timeout", {}

    def _prefetch_next_pair(self, line: str):
        """PASS 后预取下一组 SN/MAC（标记 used），无号时暂停等号池。

        只操作号池与当前任务显示（不接触旧板）；返回 (sn, mac)，任务被停止
        时返回 (None, None)。SE13 不占 MAC。
        """
        is_se13 = str(line or "").upper() == "SE13"
        batch = self._batch()
        while not self._stop.is_set():
            if is_se13:
                sn = StationTask._claim_first_sn(line, batch)
                mac = None
            else:
                sn, mac = StationTask._claim_first_pair(line, batch)
            if sn and (mac or is_se13):
                return sn, mac
            # 没有下一号：保持当前 SN 显示不变，不生成空 SN，暂停等号池
            self._pause.set()
            self._resume.clear()
            need = "SN" if is_se13 else "SN和MAC"
            self._update(status="paused", pause_requested=1,
                         current_step="waiting_pool",
                         message=f"号池无可用 {need}，任务暂停等待补号"
                                 f"（当前显示上一轮 SN={self.cfg.get('current_sn') or ''}）")
            self._log(f"预取下一号失败：号池无可用 {need}，任务暂停等待补号")
            self._resume.wait()
            if self._stop.is_set():
                return None, None
            self._pause.clear()
            self._update(status="running", message="已恢复，重新预取下一号")
            self._log("任务已恢复，重新预取下一号")
        return None, None

    def _flow_params(self, sn: dict, mac: dict) -> dict:
        opts = self.cfg.get("test_options") or {}
        if isinstance(opts, str):
            try:
                opts = json.loads(opts)
            except Exception:
                opts = {}
        p = {
            "line": self.cfg.get("line") or "SM13",
            "product_type": self.cfg.get("product_type", ""),
            "module_type": self.cfg.get("module_type", ""),
            "dts_type": self.cfg.get("dts_type", ""),
            "restore_dts": self.cfg.get("restore_dts", ""),
            "product": self.cfg.get("product", ""),
            "chip": self.cfg.get("chip", "CV84X6"),
            "hw_version": self.cfg.get("hw_version") or "V1.0",
            "test_type": self.cfg.get("test_type", ""),
            "profile": self.cfg.get("profile", ""),
            "test_timeout": int(self.cfg.get("test_timeout") or 3600),
            "firmware": self.cfg.get("firmware", ""),
            "tftp_root": self.cfg.get("tftp_root", ""),
            "station_no": self.cfg.get("station_no", ""),
            "test_options": opts if isinstance(opts, dict) else {},
            "wo_no": self.cfg.get("wo_no", ""),
            "wo_id": self.cfg.get("wo_id", ""),
            "test_code": self.cfg.get("test_code", ""),
            "idh_task_no": self.cfg.get("idh_task_no", ""),
            "idh_task_id": self.cfg.get("idh_task_id", ""),
            "device_ip": self.cfg.get("station_ip", ""),
            "server_ip": self.cfg.get("server_ip", ""),
            "sn_id": sn["id"],
            "mac_id": mac["id"] if mac else None,
            "pre_reserved": str(sn.get("status")) in
                            ("reserved", "burning", "retry", "used"),
            "station_id": self.cfg.get("station_ip", ""),
            "loop_cycle": True,
        }
        return p

    def _batch(self) -> str:
        """本任务对应的号池批次：优先工单号，其次产测码。"""
        key = str(self.cfg.get("wo_no") or self.cfg.get("test_code") or "").strip()
        return f"IDH-{key}" if key else ""

    def _pick_retry(self):
        """上一轮失败时保留在本工位的 SN/MAC，恢复后优先重测同一颗。

        SE13 不占 MAC 号，current_mac_id 为空是正常的。
        """
        sid = self.cfg.get("current_sn_id")
        mid = self.cfg.get("current_mac_id")
        line = str(self.cfg.get("line") or "SM13")
        is_se13 = line.upper() == "SE13"
        # 已通过的本轮号仍保留 current_* 供删除/号池占用判断使用，但下一轮
        # 绝不能再次拿它重测；只有失败/暂停等未通过轮次才走 retry。
        if str(self.cfg.get("last_result") or "").lower() == "pass":
            return None, None
        if not sid or (not mid and not is_se13):
            return None, None
        con = _db()
        try:
            sn = con.execute(
                "SELECT * FROM oem_sn_pool WHERE id=? "
                "AND status IN ('reserved','burning','retry','used','unused')",
                (sid,)).fetchone()
            mac = None
            if mid:
                mac = con.execute(
                    "SELECT * FROM oem_mac_pool WHERE id=? "
                    "AND status IN ('reserved','burning','retry','used','unused')",
                    (mid,)).fetchone()
            if not sn or (not is_se13 and not mac):
                return None, None
            batch = self._batch()
            if sn["line"] != line or (batch and sn["batch"] != batch):
                return None, None
            return dict(sn), (dict(mac) if mac else None)
        finally:
            con.close()

    @staticmethod
    def _pick_next(line: str, batch: str = ""):
        con = _db()
        try:
            where = "line=? AND status='unused'"
            args: list = [line]
            if batch:
                where += " AND batch=?"
                args.append(batch)
            rows = con.execute(
                f"SELECT * FROM oem_sn_pool WHERE {where}", args).fetchall()
            sn = min(rows, key=lambda r: sn_natural_key(r["sn0"])) if rows else None
            if not sn and batch:
                # SN 可能早先由 CSV 导入在别的批次；本工单配对表里有的号仍可使用
                # 按 SN 自然序（不按 idh_pairs.id，REPLACE 会刷新 id 导致错位）
                try:
                    rows = con.execute(
                        "SELECT p.* FROM oem_sn_pool p JOIN idh_pairs ip "
                        "ON ip.line=p.line AND ip.sn0=p.sn0 "
                        "WHERE ip.batch=? AND p.line=? AND p.status='unused'",
                        (batch, line)).fetchall()
                    sn = (min(rows, key=lambda r: sn_natural_key(r["sn0"]))
                          if rows else None)
                except sqlite3.OperationalError:
                    sn = None
            if not sn:
                return None, None
            if str(line or "").upper() == "SE13":
                # SE13 只用 Device SN，MAC 由设备自带，不占 MAC 号池
                return dict(sn), None
            # 优先用 IDH 下发的 SN↔MAC 配对；没有配对再取本线/本工单第一个未使用 MAC
            mac = None
            try:
                pair_sql = "SELECT mac0 FROM idh_pairs WHERE line=? AND sn0=?"
                pair_args: list = [line, sn["sn0"]]
                if batch:
                    pair_sql += " AND batch=?"
                    pair_args.append(batch)
                pair = con.execute(pair_sql + " ORDER BY id DESC LIMIT 1",
                                   pair_args).fetchone()
            except sqlite3.OperationalError:
                pair = None
            if pair:
                # 配对表才是 SN↔MAC 的权威来源：MAC 可能早先由 CSV 导入在别的批次，
                # 不能因为批次不同就判定无号可用。
                mrows = con.execute(
                    "SELECT * FROM oem_mac_pool WHERE line=? AND mac0=? AND status='unused'",
                    (line, pair["mac0"])).fetchall()
                mac = (min(mrows, key=lambda r: sn_natural_key(r["mac0"]))
                       if mrows else None)
            if not mac:
                mac_where = "line=? AND status='unused'"
                mac_args = [line]
                if batch:
                    mac_where += " AND batch=?"
                    mac_args.append(batch)
                mrows = con.execute(
                    f"SELECT * FROM oem_mac_pool WHERE {mac_where}",
                    mac_args).fetchall()
                mac = (min(mrows, key=lambda r: sn_natural_key(r["mac0"]))
                       if mrows else None)
            if not mac:
                return None, None
            return dict(sn), dict(mac)
        finally:
            con.close()

    @staticmethod
    def _claim_first_sn(line: str, batch: str = ""):
        """原子预占本工单下一个 unused SN，供创建时预生成 OEM 使用。

        直接调用 oem_service.reserve()：多个工位同时 create 时只有一个能占到
        同一个 id，另一个会重新挑。占到的行第一轮 worker 通过 _pick_retry()
        （status=reserved）直接沿用，不再重新取号。
        """
        from ..oem_service import get_oem_service
        svc = get_oem_service()
        for _ in range(5):
            sn, _mac = StationTask._pick_next(line, batch)
            if not sn:
                return None
            try:
                svc.reserve("sn", [sn["id"]])
            except ValueError as e:
                # 跨线冲突的号再挑也没用；并发被抢则下一轮会选到新号
                if "已在" in str(e) or "不能用于生产" in str(e):
                    return None
                continue
            # 需求：创建工位任务时就取走 Device SN 并标记 used，
            # 另一个工位再创建时 _pick_next 只找 unused，不会拿到同一个号。
            con = _db()
            try:
                con.execute(
                    "UPDATE oem_sn_pool SET status='used', used_at=?, "
                    "reserve_token=NULL, reserved_at=NULL WHERE id=?",
                    (_now(), sn["id"]))
                con.commit()
            finally:
                con.close()
            sn = dict(sn)
            sn["status"] = "used"
            return sn
        return None

    @staticmethod
    def _mark_pool_used(table: str, rid: int) -> None:
        con = _db()
        try:
            con.execute(
                f"UPDATE {table} SET status='used', used_at=?, "
                "reserve_token=NULL, reserved_at=NULL WHERE id=?",
                (_now(), rid))
            con.commit()
        finally:
            con.close()

    @staticmethod
    def _claim_first_pair(line: str, batch: str = ""):
        """SM13 创建任务时原子取走一对 SN/MAC 并立即标记 used。

        和 SE13 的 _claim_first_sn 同一套防冲突逻辑：两个工位同时 create 时
        只有一个能 reserve 成功，另一个重新挑；已 used 的号不会被 _pick_next 选中。
        """
        from ..oem_service import get_oem_service
        svc = get_oem_service()
        for _ in range(5):
            sn, mac = StationTask._pick_next(line, batch)
            if not sn or not mac:
                return None, None
            try:
                svc.reserve("sn", [sn["id"]])
            except ValueError as e:
                if "已在" in str(e) or "不能用于生产" in str(e):
                    return None, None
                continue
            try:
                svc.reserve("mac", [mac["id"]])
            except Exception:
                try:
                    svc.release("sn", [sn["id"]])
                except Exception:
                    pass
                continue
            StationTask._mark_pool_used("oem_sn_pool", sn["id"])
            StationTask._mark_pool_used("oem_mac_pool", mac["id"])
            sn = dict(sn)
            mac = dict(mac)
            sn["status"] = "used"
            mac["status"] = "used"
            return sn, mac
        return None, None

    def _reserved_sn(self):
        """取本任务创建时预占的 SN（仅 SE13 创建时预生成使用）。"""
        sid = self.cfg.get("current_sn_id")
        if not sid:
            return None
        line = str(self.cfg.get("line") or "SM13")
        con = _db()
        try:
            row = con.execute(
                "SELECT * FROM oem_sn_pool WHERE id=? AND line=? "
                "AND status IN ('reserved','burning','retry','used','unused')",
                (sid, line)).fetchone()
            if not row:
                return None
            batch = self._batch()
            if batch and row["batch"] != batch:
                return None
            return dict(row)
        finally:
            con.close()

    def _reserved_mac(self):
        """取本任务创建时预占的 MAC（SM13 创建时预生成 OEM 使用）。"""
        mid = self.cfg.get("current_mac_id")
        if not mid:
            return None
        line = str(self.cfg.get("line") or "SM13")
        con = _db()
        try:
            row = con.execute(
                "SELECT * FROM oem_mac_pool WHERE id=? AND line=? "
                "AND status IN ('reserved','burning','retry','used','unused')",
                (mid, line)).fetchone()
            return dict(row) if row else None
        finally:
            con.close()

    def pregenerate_oem(self) -> None:
        """用创建时原子预占的 Device SN 生成 oem_<IP>.bin。

        SE13 不再“只读挑一个”后直接生成：多个工位同时创建会拿到同一个
        Device SN。create() 先 reserve 并写入 current_sn_id，这里只读该行。
        """
        ip = str(self.cfg.get("station_ip") or "").strip()
        line = str(self.cfg.get("line") or "SM13")
        if not ip:
            return
        sn = self._reserved_sn()
        if not sn:
            msg = "预生成 OEM 跳过：本任务没有预占 Device SN"
            self._log(msg)
            self._update(message=msg)
            return
        mac = self._reserved_mac() if line.upper() == "SM13" else None
        if line.upper() == "SM13" and not mac:
            msg = "预生成 OEM 跳过：本任务没有预占 MAC"
            self._log(msg)
            self._update(message=msg)
            return
        fields = oem_text.line_fields(
            line, sn["sn0"], sn["sn1"],
            (mac["mac0"] if mac else ""), (mac["mac1"] if mac else ""),
            {
                "product_type": self.cfg.get("product_type", ""),
                "module_type": self.cfg.get("module_type", ""),
                "dts_type": self.cfg.get("dts_type", ""),
                "product": self.cfg.get("product", ""),
                "chip": self.cfg.get("chip", "CV84X6"),
                "hw_version": self.cfg.get("hw_version") or "V1.0",
                "vender": "SOPHGO",
            })
        try:
            blob = oem_bin.build_oem_bin(fields)
        except Exception as e:
            msg = f"预生成 OEM 失败: {e}"
            self._log(msg)
            self._update(message=msg)
            return

        name = station_oem_name(ip)
        targets = [OEM_TFTP_DIR]
        raw_tftp = str(self.cfg.get("tftp_root") or "").strip()
        if raw_tftp:
            p = Path(raw_tftp)
            if not p.is_absolute():
                p = Config.ATHENA2_ROOT / p
            targets.append(p)
        try:
            pkg = firmware_service.package_dir(load_config())
            if pkg and pkg.is_dir():
                targets.append(pkg)
        except Exception:
            pass

        written, errors = [], []
        seen = set()
        for d in targets:
            try:
                d = Path(d).resolve()
                if d in seen:
                    continue
                seen.add(d)
                d.mkdir(parents=True, exist_ok=True)
                tmp = d / f".{name}.tmp"
                tmp.write_bytes(blob)
                os.replace(tmp, d / name)
                written.append(str(d / name))
            except Exception as e:
                errors.append(f"{d}: {e}")
        if written:
            mac_desc = f" MAC={mac['mac0']}" if mac else ""
            msg = (f"已预生成 {name}（SN={sn['sn0']} DEVICE_SN={sn['sn1'] or sn['sn0']}"
                   f"{mac_desc}） -> {', '.join(written)}")
            self._log(msg)
            self._update(message=msg)
        if errors:
            self._log("预生成 OEM 部分目录失败: " + "；".join(errors))

    def _ensure_board_offline_before_next_round(self) -> bool:
        """启动下一轮（使用预取号）前确认旧板已离线/换板。

        - 仅在存在 `_prefetched_pair` 且 current_step 为 waiting_power_off/
          waiting_board_swap 且未人工确认时检查；
        - 调用 `_wait_for_board_power_off(ip, short_timeout, old_identity)`；
          未离线/未确认 → 重新暂停并提示「旧板仍在线，请断电/换板」，返回 False；
        - 确认离线 → 返回 True；
        - `confirm_board_swap` 置 `_board_swap_confirmed` 是唯一人工放行（放行一次）。
        """
        step = str(self.cfg.get("current_step") or "")
        # 服务重启后内存 _prefetched_pair 丢失，但 DB 标记 prefetched_pending=1
        # 表示上一轮已 PASS 并已预取下一号，同样要复查（仅该情况，不误伤普通恢复）
        persisted_prefetch = (
            step in ("waiting_power_off", "waiting_board_swap")
            and int(getattr(self, "_prefetched_pending", 0) or 0) == 1)
        if not self._prefetched_pair and not persisted_prefetch:
            return True
        if getattr(self, "_board_swap_confirmed", False):
            self._board_swap_confirmed = False
            return True
        if step not in ("waiting_power_off", "waiting_board_swap"):
            return True
        ip = str(self.cfg.get("station_ip") or "")
        if not ip:
            return True
        old_ident = dict(getattr(self, "_last_passed_identity", {}) or {})
        outcome, _ident = self._wait_for_board_power_off(
            ip, 1.0, old_identity=old_ident)
        if outcome == "new_board":
            return True
        if outcome == "stopped" or self._stop.is_set():
            return False
        msg = "旧板仍在线，请断电/换板"
        self._pause.set()
        self._resume.clear()
        self._update(status="paused", pause_requested=1,
                     current_step="waiting_power_off", message=msg)
        self._log(msg)
        return False

    def _wait_for_next_ids(self, line: str):
        """号池耗尽时暂停任务，等待人工补号后恢复。SE13 只等 SN。"""
        is_se13 = str(line or "").upper() == "SE13"
        while not self._stop.is_set():
            sn, mac = self._pick_next(line, self._batch())
            if sn and (mac or is_se13):
                return sn, mac
            # 进入暂停状态，不再把任务判失败
            self._pause.set()
            self._resume.clear()
            need = "SN" if is_se13 else "SN和MAC"
            self._update(status="paused", pause_requested=1,
                         current_step="paused",
                         message=f"{need}资源用完，任务暂停，请检查")
            self._log(f"{need}资源用完，任务暂停，请检查")
            self._resume.wait()
            if self._stop.is_set():
                return None, None
            self._pause.clear()
            self._update(status="running", message="已恢复，检查号池")
            self._log("任务已恢复，重新检查号池")
        return None, None

    def _insert_run(self, flow: dict | None, result: str, error: str) -> None:
        p = flow.get("params", {}) if flow else {}
        con = _db()
        try:
            con.execute(
                "INSERT INTO station_task_runs(task_id,cycle,sn0,sn1,mac0,mac1,"
                "device_ip,dts_type,flow_id,test_id,result,error,started_at,finished_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.task_id, self._cycle,
                 p.get("sn0", self.cfg.get("current_sn", "")),
                 p.get("sn1", ""),
                 p.get("mac0", self.cfg.get("current_mac", "")),
                 p.get("mac1", ""),
                 self.cfg.get("station_ip", ""),
                 self.cfg.get("dts_type", ""),
                 (flow or {}).get("flow_id", ""),
                 (flow or {}).get("test_id", ""),
                 result, error, _now(), _now()))
            con.commit()
        finally:
            con.close()

    def _clear_atft_for_flash(self, ip: str) -> dict:
        """auto_tftp 模式每轮刷机前清 U-Boot ATFT 标记。

        上一轮成功刷机后 U-Boot 会置 ATFT，重启时整段自动 TFTP 被跳过，
        表现为第二轮不再刷机/不烧 OEM。板子未上电（SSH 不通）只记 warning，
        不判失败；上电后重启前平台会再尝试一次。
        """
        if not ip:
            return {"ok": False, "error": "缺少 station_ip"}
        try:
            from ..oem_service import get_oem_service
            r = get_oem_service().clear_autotftp_marker(ip)
        except Exception as e:
            r = {"ok": False, "error": str(e)[:160]}
        try:
            import json as _json
            self._update(atft_clear=_json.dumps(r, ensure_ascii=False))
        except Exception:
            pass
        if r.get("ok"):
            self._log("已清除 ATFT 标记：本轮重启将自动刷机")
        else:
            self._log(f"ATFT 未清除（板子可能未上电，继续等待）: {r}")
        return r

    def _tftp_transfer(self, ip: str) -> dict | None:
        """取本工位当前最值得展示的 TFTP 传输（同一设备可能同时拉多个文件）。"""
        ip = str(ip or "").strip()
        if not ip:
            return None
        try:
            transfers = get_tftp_server().status().get("transfers") or []
        except Exception:
            return None
        best = None
        for x in transfers:
            peer = str(x.get("peer") or "")
            peer_ip = peer.rsplit(":", 1)[0] if ":" in peer else peer
            if peer_ip != ip:
                continue
            if best is None or int(x.get("size") or 0) > int(best.get("size") or 0):
                best = x
        return best

    def _tftp_stage(self, flow: dict) -> tuple[str, str, int, int] | None:
        """按本工位已完成的 TFTP 文件数 / 总文件数生成升级进度。"""
        ip = str(flow["params"].get("uboot_ip")
                 or flow["params"].get("device_ip")
                 or self.cfg.get("station_ip") or "").strip()
        try:
            status = get_tftp_server().status()
        except Exception:
            return None
        expected = [Path(x).name for x in (flow.get("tftp_expected") or [])]
        base = {x for x in expected if not x.startswith("oem_")}
        total = len(base) + 1 if expected else 0
        completed = set((status.get("completed") or {}).get(ip) or [])
        done = sum(1 for x in completed if x in base)
        if any(x.startswith("oem_") for x in completed):
            done += 1
        if total:
            if done > total:
                done = total
            return ("upgrading", f"TFTP 升级固件：{done}/{total} 个文件", done, total)

        # 没有文件清单时退回按当前文件字节进度显示
        best = None
        for x in status.get("transfers") or []:
            peer = str(x.get("peer") or "")
            peer_ip = peer.rsplit(":", 1)[0] if ":" in peer else peer
            if peer_ip == ip and (best is None or int(x.get("size") or 0) > int(best.get("size") or 0)):
                best = x
        if not best:
            return None
        size = int(best.get("size") or 0)
        sent = int(best.get("sent") or 0)
        pct = round(sent * 100.0 / size, 1) if size else 0
        mb = f"{sent / 1048576:.1f}/{size / 1048576:.1f} MB" if size else f"{sent} B"
        return ("upgrading", f"TFTP 升级固件 {pct}%（{mb}）", 0, 0)

    def _run(self) -> None:
        fm = get_flow_manager()
        ip = str(self.cfg.get("station_ip") or "")
        line = str(self.cfg.get("line") or "SM13")
        max_cycles = int(self.cfg.get("max_cycles") or 0)
        max_consecutive = int(self.cfg.get("max_consecutive_failures") or 3)
        self._log(f"任务启动 station_ip={ip} line={line}")
        status = "stopped"
        try:
            while not self._stop.is_set():
                if not self._wait_if_paused():
                    break

                # 2) 自动取号：优先沿用 PASS 后预取好的下一组（已生成 OEM），
                #    其次上一轮失败保留的号，最后才新取 unused
                is_se13 = str(line or "").upper() == "SE13"
                # R1：任何路径启动下一轮前先过统一 guard（含服务重启后
                # 内存 _prefetched_pair 丢失但处于 waiting_power_off 的情况）
                if not self._ensure_board_offline_before_next_round():
                    if self._stop.is_set():
                        break
                    if not self._wait_if_paused():
                        break
                    continue
                if self._prefetched_pair:
                    sn, mac = self._prefetched_pair
                    self._prefetched_pair = None
                    self._prefetched_pending = 0
                    self._update(prefetched_pending=0)
                    self._log(
                        f"沿用 PASS 后预取的下一号 SN id={sn['id']} {sn['sn0']}"
                        + (f" / MAC id={mac['id']} {mac['mac0']}" if mac else ""))
                else:
                    sn, mac = self._pick_retry()
                    if not sn or (not mac and not is_se13):
                        sn, mac = self._pick_next(line, self._batch())
                    if not sn or (not mac and not is_se13):
                        sn, mac = self._wait_for_next_ids(line)
                if not sn or (not mac and not is_se13):
                    break
                self._last_tested_sn_id = sn["id"]
                self._last_tested_mac_id = (mac["id"] if mac else None)
                self._cycle += 1
                self._update(current_cycle=self._cycle, current_sn=sn["sn0"],
                             current_mac=(mac["mac0"] if mac else ""),
                             current_sn_id=sn["id"],
                             current_mac_id=(mac["id"] if mac else None),
                             current_flow_id="",
                             current_test_id="", current_step="preparing", last_error="",
                             last_result="", test_step="", test_passed=0,
                             test_failed=0, tftp_done=0, tftp_total=0,
                             message="正在准备本轮 OEM")
                mac_desc = f" / MAC id={mac['id']} {mac['mac0']}" if mac else ""
                self._log(f"第 {self._cycle} 轮取号 SN id={sn['id']} {sn['sn0']}{mac_desc}")

                # 本轮上电前的板身份快照（PASS 后用于换板判断；读取失败不阻断）
                self._round_board_identity = self._read_board_identity(ip)
                # 3) 启动 flow；等 prepare 完成后再提示上电
                flow = fm.start(self._flow_params(sn, mac))
                fid = flow["flow_id"]
                self._current_flow_id = fid
                self._update(current_flow_id=fid, status="running",
                             current_step="preparing")
                while not self._stop.is_set():
                    cur = fm.get(fid) or {}
                    if cur.get("status") != "running" or cur.get("step") != "prepare":
                        break
                    time.sleep(0.5)
                if not self._stop.is_set():
                    # auto TFTP 模式：OEM 已就绪，清 ATFT 后等操作员重启板子刷机
                    auto_tftp = False
                    try:
                        auto_tftp = bool(
                            (load_config().get("uboot") or {}).get("auto_tftp"))
                    except Exception:
                        auto_tftp = False
                    if auto_tftp:
                        self._flash_started = time.time()
                        self._clear_atft_for_flash(ip)
                        self._update(
                            current_step="waiting_flash",
                            message=("OEM 已就绪，请重启板子开始刷机"
                                     "（U-Boot 自动 TFTP，等待 300s）"))
                    else:
                        self._update(
                            current_step="uboot",
                            message="请给新模组上电（u-boot 烧录 OEM / TFTP 升级固件）")
                    self._log(f"流程 {fid} 准备完成，进入 u-boot 烧录 / TFTP 升级阶段")

                # 4) 等 flow 结束，并把接口测试 case 进展同步到任务
                auto_tftp = False
                try:
                    auto_tftp = bool(
                        (load_config().get("uboot") or {}).get("auto_tftp"))
                except Exception:
                    auto_tftp = False
                cur = {}
                while True:
                    if self._stop.is_set():
                        fm.abort(fid)
                    cur = fm.get(fid) or {}
                    st = cur.get("status", "running")
                    step = cur.get("step", "")
                    tid = cur.get("test_id") or ""
                    if tid and tid != self.cfg.get("current_test_id"):
                        self._update(current_test_id=tid)
                    prog = cur.get("progress") or {}
                    tftp_stage = (self._tftp_stage(cur)
                                  if step in ("uboot", "preparing", "booting") else None)
                    # auto TFTP 在 booting 阶段进行；文件全部传完后不再用
                    # 100% 的升级文案覆盖后续启动/测试状态
                    if (tftp_stage and step == "booting" and tftp_stage[3]
                            and tftp_stage[2] >= tftp_stage[3]):
                        tftp_stage = None
                    # auto TFTP：重启后到真正开始拉文件之前，保持「等待重启刷机」，
                    # 300s 后改为超时提示（仍在等，不判失败）。
                    if (not tftp_stage and not tid and auto_tftp
                            and self._flash_started
                            and step in ("waiting_flash", "uboot", "booting",
                                         "preparing")):
                        elapsed = int(time.time() - self._flash_started)
                        if elapsed < FLASH_WAIT_SECONDS:
                            self._update(
                                current_step="waiting_flash",
                                message=(f"请重启板子开始刷机（U-Boot 自动 TFTP，"
                                         f"剩余 {FLASH_WAIT_SECONDS - elapsed}s）"))
                        else:
                            self._update(
                                current_step="waiting_flash",
                                message=(f"等待重启刷机超时（已 {elapsed}s），"
                                         f"仍在上电/启动；请确认已重启板子"))
                    if tftp_stage:
                        kw = {"current_step": tftp_stage[0], "message": tftp_stage[1]}
                        if tftp_stage[3]:
                            kw["tftp_done"] = tftp_stage[2]
                            kw["tftp_total"] = tftp_stage[3]
                        self._update(**kw)
                    elif prog:
                        last_step = prog.get("last_step") or prog.get("step") or ""
                        last_res = prog.get("last_result") or ""
                        if last_step and last_res:
                            msg = f"{last_step} {last_res.upper()}"
                        elif last_step:
                            msg = f"接口测试中: {last_step}"
                        else:
                            msg = "接口测试中"
                        self._update(
                            current_step=prog.get("step") or step or self.cfg.get("current_step", "testing"),
                            test_step=last_step,
                            test_passed=int(prog.get("passed") or 0),
                            test_failed=int(prog.get("failed") or 0),
                            last_result=last_res or self.cfg.get("last_result", ""),
                            last_error=prog.get("error") or self.cfg.get("last_error", ""),
                            message=msg,
                        )
                    elif step and (step != self.cfg.get("current_step")
                                   or self.cfg.get("current_step") == "upgrading"):
                        stage_msg = {
                            "prepare": "准备固件与 OEM",
                            "preparing": "准备固件与 OEM",
                            "uboot": "u-boot 烧录 OEM / TFTP 升级固件",
                            "booting": "启动检测（等待设备登录）",
                            "testing": "接口测试进行中",
                            "restore_dts": "恢复正式 DTS",
                            "done": "流程完成",
                        }.get(step)
                        kw = {"current_step": step}
                        if stage_msg:
                            kw["message"] = stage_msg
                        self._update(**kw)
                    if st != "running":
                        break
                    time.sleep(2)
                self._current_flow_id = ""
                raw_status = cur.get("status", "")
                result = ("aborted" if raw_status == "aborted"
                          else "pass" if raw_status == "done" else "fail")
                err = cur.get("error", "")
                prog = cur.get("progress") or {}
                # 多工位共用号池：别人先认领了这个号，不算本轮失败，立刻重新取号
                if result == "fail" and _is_pool_conflict(err):
                    self._log(f"取号冲突，重新取号: {err}")
                    self._cycle = max(0, self._cycle - 1)
                    self._update(current_sn="", current_mac="", current_sn_id=None,
                                 current_mac_id=None, current_flow_id="",
                                 current_step="waiting_power_off",
                                 message="号池取号冲突，重新取号",
                                 last_error="")
                    time.sleep(0.2 + random.random() * 0.5)
                    continue
                self._insert_run(cur, result, err)
                if result == "aborted":
                    self._update(current_flow_id="", current_step="idle",
                                 last_error="" if self._pause.is_set() else err,
                                 message="已暂停" if self._pause.is_set() else "已中止")
                    self._log("本轮因暂停/中止结束")
                elif result == "pass":
                    self._consecutive = 0
                    total_pass = int(self.cfg.get("total_pass") or 0) + 1
                    # 记录本轮 PASS 板身份（旧板）：换板判定基准
                    self._last_passed_identity = (
                        self._read_board_identity(ip)
                        or getattr(self, "_round_board_identity", {}) or {})
                    self._update(consecutive_failures=0, total_pass=total_pass,
                                 current_flow_id="", current_step="idle",
                                 last_result="pass",
                                 test_step=prog.get("last_step") or self.cfg.get("test_step", ""),
                                 test_passed=int(prog.get("passed") or 0),
                                 test_failed=int(prog.get("failed") or 0),
                                 message="本轮通过")
                    self._log(f"第 {self._cycle} 轮通过")
                else:
                    self._consecutive += 1
                    total_fail = int(self.cfg.get("total_fail") or 0) + 1
                    fail_cnt = int(prog.get("failed") or 0)
                    self._update(consecutive_failures=self._consecutive,
                                 total_fail=total_fail, current_flow_id="",
                                 current_step="idle", last_error=err,
                                 last_result="fail",
                                 test_step=prog.get("last_step") or self.cfg.get("test_step", ""),
                                 test_passed=int(prog.get("passed") or 0),
                                 test_failed=fail_cnt,
                                 message=f"本轮失败: {fail_cnt} 项失败" if fail_cnt else "本轮失败")
                    self._log(f"第 {self._cycle} 轮失败（连续 {self._consecutive}）: {err}")

                # 接口测试失败：立即停止整个任务，避免同一工位反复重试/死循环
                if result == "fail" and (cur.get("step") == "testing"
                                         or "接口测试失败" in err
                                         or int(prog.get("failed") or 0) > 0):
                    self._clean_marker(ip)
                    self._log("接口测试失败，任务立即停止（避免重复测试）")
                    raise RuntimeError(err or "接口测试失败")

                # 5) 清 SD 标记
                self._clean_marker(ip)

                if self._stop.is_set():
                    break
                if self._pause.is_set():
                    if not self._wait_if_paused():
                        break
                if max_cycles and self._cycle >= max_cycles:
                    status = "stopped"
                    self._update(status="stopped", message=f"达到计划数量 {max_cycles}",
                                 finished_at=_now(), current_step="done")
                    break
                # 通过后先预取下一组 SN/MAC、更新当前显示并生成下一轮 OEM，
                # 再等旧板断电/换板；期间不接触旧板（不测试/不重启）。
                # 只有确认旧板离线/换板后才回到循环顶部启动下一轮 flow（uboot/testing）。
                if result == "pass":
                    next_sn, next_mac = self._prefetch_next_pair(line)
                    if not next_sn or (not next_mac and str(line or "").upper() != "SE13"):
                        if self._stop.is_set():
                            break
                        # 预取被中断（停止/异常）时保持原状态，交给循环退出处理
                        break
                    self._update(
                        current_sn=next_sn["sn0"],
                        current_mac=(next_mac["mac0"] if next_mac else ""),
                        current_sn_id=next_sn["id"],
                        current_mac_id=(next_mac["id"] if next_mac else None),
                        current_flow_id="", current_test_id="",
                        last_result="", test_step="", test_passed=0,
                        test_failed=0, tftp_done=0, tftp_total=0,
                        last_error="", current_step="waiting_power_off",
                        message=(f"本轮通过，已预取下一号 {next_sn['sn0']}，"
                                 "等待旧板断电/换板"))
                    self._prefetched_pair = (next_sn, next_mac)
                    self._prefetched_pending = 1
                    self._update(prefetched_pending=1)
                    self._log(
                        f"已预取下一号 SN id={next_sn['id']} {next_sn['sn0']}"
                        + (f" / MAC id={next_mac['id']} {next_mac['mac0']}"
                           if next_mac else ""))
                    try:
                        self.pregenerate_oem()
                    except Exception as e:
                        self._log(f"预取下一号后生成 OEM 失败（忽略，prepare 会重生成）: {e}")
                    self._update(
                        current_step="waiting_power_off",
                        message=(f"本轮通过，下一号 {next_sn['sn0']} OEM 已就绪，"
                                 "等待旧板断电/换板"))
                    wait_timeout = float(self.cfg.get("wait_down_timeout") or 600)
                    old_ident = dict(getattr(self, "_last_passed_identity", {}) or {})
                    while True:
                        if self._stop.is_set():
                            break
                        # 人工兜底“已换板/继续下一台”：仅放行一次
                        if getattr(self, "_board_swap_confirmed", False):
                            self._board_swap_confirmed = False
                            outcome = "new_board"
                        else:
                            outcome, _new_ident = self._wait_for_board_power_off(
                                ip, wait_timeout, old_identity=old_ident)
                        if outcome in ("stopped", "new_board"):
                            break
                        # 仅超时暂停；恢复后继续等待断电/重新上线（或用人工兜底确认）
                        msg = (f"等待断电/设备重新上线超时（{int(wait_timeout)}s），"
                               f"下一号 {next_sn['sn0']} OEM 已就绪，请断电后恢复任务")
                        self._pause.set()
                        self._resume.clear()
                        self._update(status="paused", pause_requested=1,
                                     current_step="waiting_power_off",
                                     message=msg)
                        self._log(msg)
                        if not self._wait_if_paused():
                            break
                    if self._stop.is_set():
                        break
                    if outcome != "new_board":
                        break
                    # 已确认旧板离线/重新上线：清 waiting step，避免循环顶 guard 再查一次
                    self._update(current_step="idle")
                    self._log("已确认旧板离线/设备重新上线，进入下一轮测试")
                if self._consecutive >= max_consecutive:
                    raise RuntimeError(f"连续失败 {self._consecutive} 轮，任务停机")
            if self._stop.is_set():
                status = "stopped"
                self._prefetched_pair = None
                self._prefetched_pending = 0
                self._update(prefetched_pending=0)
                self._release_claims()
                self._update(status="stopped", message="已取消", finished_at=_now(),
                             current_step="stopped", current_flow_id="")
                self._log("任务已取消")
        except Exception as e:
            logger.exception("工位任务异常")
            self._log(f"任务异常: {e}")
            status = "failed"
            # R4：异常退出清掉预取号引用（由 _release_claims 按号池状态处理）
            self._prefetched_pair = None
            self._prefetched_pending = 0
            self._board_swap_confirmed = False
            try:
                self._update(prefetched_pending=0)
            except Exception:
                pass
            # 测试失败时保留本工位号用于重测；只有主动取消/停止才释放
            if self._stop.is_set():
                self._release_claims()
            msg = str(e)
            short = "接口测试失败，详见错误与测试用例" if "接口测试失败" in msg else msg
            self._update(status="failed", message=short, last_error=msg,
                         finished_at=_now(), current_step="failed", current_flow_id="")
        finally:
            self._current_flow_id = ""
            try:
                from .dut_heartbeat import stop_agent_on_dut
                stop_agent_on_dut(lambda cmd: get_flow_manager()._ssh_cmd(ip, cmd))
            except Exception:
                pass
            self._lease_stop_heartbeat()
            self._lease_release()


class StationTaskManager:
    MAX_TASKS = 10

    def __init__(self):
        self._lock = threading.Lock()
        self._tasks: dict[str, StationTask] = {}
        ensure_task_tables()
        self._recover()

    # ------------------------------------------------------------------ 查询
    @staticmethod
    def _oem_burned_for_row(row: dict) -> bool:
        sid = row.get("current_sn_id")
        if not sid:
            return False
        con = _db()
        try:
            sn = con.execute("SELECT * FROM oem_sn_pool WHERE id=?", (sid,)).fetchone()
            if not sn:
                return False
            return bool(con.execute(
                "SELECT 1 FROM oem_bindings WHERE (sn0=? OR sn1=?) "
                "AND result='pass' LIMIT 1", (sn["sn0"], sn["sn1"])).fetchone())
        except Exception:
            return False
        finally:
            con.close()

    def list(self) -> list[dict]:
        con = _db()
        try:
            rows = con.execute(
                "SELECT * FROM station_tasks WHERE COALESCE(hidden,0)=0 "
                "ORDER BY created_at DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["oem_burned"] = self._oem_burned_for_row(d)
                out.append(d)
            return out
        finally:
            con.close()

    def get(self, task_id: str) -> dict | None:
        con = _db()
        try:
            row = con.execute("SELECT * FROM station_tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
        finally:
            con.close()
        d["oem_burned"] = self._oem_burned_for_row(d)
        try:
            p = _log_dir() / f"{task_id}.log"
            if p.exists():
                lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
                # 只展示本次任务会话的日志；工位任务被复用时不带出上一单
                idx = -1
                for i, line in enumerate(lines):
                    if _SESSION_MARK in line:
                        idx = i
                if idx >= 0:
                    lines = lines[idx:]
                elif d.get("started_at"):
                    # 兼容升级前没有会话标记的日志：同一日期内只保留任务启动后的行
                    started = str(d["started_at"])
                    if started[:10] == datetime.now().strftime("%Y-%m-%d"):
                        start_hm = started[11:19]
                        kept = []
                        for line in lines:
                            if line.startswith("[") and len(line) >= 10:
                                hm = line[1:9]
                                if hm >= start_hm:
                                    kept.append(line)
                        if kept:
                            lines = kept
                d["logs"] = lines[-200:]
            else:
                d["logs"] = []
        except Exception:
            d["logs"] = []
        return d

    def runs(self, task_id: str, page: int = 1, page_size: int = 50) -> dict:
        page = max(1, int(page or 1))
        page_size = min(500, max(1, int(page_size or 50)))
        con = _db()
        try:
            task = con.execute(
                "SELECT wo_no,test_code,started_at FROM station_tasks WHERE id=?",
                (task_id,)).fetchone()
            where = "task_id=?"
            args: list = [task_id]
            # 工位任务可能被后续工单复用；只显示本工单 SN，避免把上一单的设备记录带出来。
            # 没有工单号的手工任务则只显示本次启动之后的记录。
            sns = _work_order_sns(con, task["wo_no"], task["test_code"]) if task else set()
            if sns:
                # 工单 SN 可能很多，走临时表避免 SQLite 变量个数上限
                con.execute("CREATE TEMP TABLE IF NOT EXISTS _wo_sns(sn TEXT PRIMARY KEY)")
                con.execute("DELETE FROM _wo_sns")
                con.executemany("INSERT OR IGNORE INTO _wo_sns(sn) VALUES(?)",
                                [(s,) for s in sns])
                where += " AND sn0 IN (SELECT sn FROM _wo_sns)"
            elif task and task["started_at"]:
                where += " AND (started_at IS NULL OR started_at >= ?)"
                args.append(task["started_at"])
            total = con.execute(
                f"SELECT COUNT(*) FROM station_task_runs WHERE {where}", args).fetchone()[0]
            rows = con.execute(
                f"SELECT * FROM station_task_runs WHERE {where} "
                f"ORDER BY id DESC LIMIT ? OFFSET ?",
                args + [page_size, (page - 1) * page_size]).fetchall()
            return {"total": total, "page": page, "page_size": page_size,
                    "items": [dict(r) for r in rows]}
        finally:
            con.close()

    # ------------------------------------------------------------------ 创建
    def create(self, cfg: dict) -> dict:
        ip = str(cfg.get("station_ip") or "").strip()
        if not ip:
            raise ValueError("station_ip 不能为空")
        line = str(cfg.get("line") or "SM13").upper()
        if line not in ("SM13", "SE13"):
            raise ValueError("生产测试任务仅支持 SM13 / SE13")
        # 老化/兼容旧前端：line 默认 SM13 时按 DTS_TYPE 再确认一次产品线
        dts_line = line_from_dts(cfg.get("dts_type", ""))
        if dts_line and dts_line != line:
            _d = apply_dts_line_inference({
                "line": line, "dts_type": cfg.get("dts_type", ""),
                "product": cfg.get("product", ""),
                "test_type": cfg.get("test_type", ""),
            })
            line = _d.get("line") or line
            for _k in ("product", "product_type", "module_type", "test_type"):
                if _d.get(_k):
                    cfg[_k] = _d[_k]
        # 按工单产品创建/切换到对应 TFTP root（/data/Firmware/<LINE>）
        tftp_root = task_tftp_root(line, cfg.get("tftp_root", ""))
        if not cfg.get("firmware"):
            raise ValueError("固件不能为空")
        if cfg.get("server_ip") in ("", "127.0.0.1", "localhost"):
            raise ValueError("server_ip 不可用")
        con = _db()
        try:
            exists = con.execute(
                "SELECT * FROM station_tasks WHERE station_ip=?", (ip,)).fetchone()
            now = _now()
            fields = {
                "name": cfg.get("name") or ip,
                "station_ip": ip,
                "line": line,
                "server_ip": cfg.get("server_ip", ""),
                "firmware": cfg.get("firmware", ""),
                "tftp_root": str(tftp_root),
                "station_no": cfg.get("station_no", ""),
                "test_options": json.dumps(cfg.get("test_options") or {}, ensure_ascii=False),
                "wo_no": cfg.get("wo_no", ""),
                "wo_id": cfg.get("wo_id", ""),
                "test_code": cfg.get("test_code", ""),
                "idh_task_no": cfg.get("idh_task_no", ""),
                "idh_task_id": cfg.get("idh_task_id", ""),
                "profile": cfg.get("profile", ""),
                "product_type": cfg.get("product_type", ""),
                "module_type": cfg.get("module_type", ""),
                "product": cfg.get("product", ""),
                "chip": cfg.get("chip", "CV84X6"),
                "hw_version": cfg.get("hw_version") or "V1.0",
                "test_timeout": int(cfg.get("test_timeout") or 3600),
                "dts_type": cfg.get("dts_type", ""),
                "restore_dts": cfg.get("restore_dts", ""),
                "test_type": cfg.get("test_type", ""),
                "max_cycles": int(cfg.get("max_cycles") or 0),
                "max_consecutive_failures": int(cfg.get("max_consecutive_failures") or 3),
                "wait_down_timeout": int(cfg.get("wait_down_timeout") or 600),
                "status": "running",
                "hidden": 0,
                "pause_requested": 0,
                "current_cycle": 0,
                "current_sn": None,
                "current_mac": None,
                "current_sn_id": None,
                "current_mac_id": None,
                "current_flow_id": "",
                "current_test_id": "",
                "consecutive_failures": 0,
                "total_pass": 0,
                "total_fail": 0,
                "last_result": "",
                "test_step": "",
                "test_passed": 0,
                "test_failed": 0,
                "tftp_done": 0,
                "tftp_total": 0,
                "created_at": now,
                "updated_at": now,
                "started_at": now,
                "finished_at": None,
                "last_error": "",
                "message": "任务已创建，等待设备断电",
                "current_step": "waiting_power_off",
            }
            if exists:
                if exists["status"] not in ("stopped", "failed"):
                    raise ValueError(f"工位 {ip} 已有任务（{exists['id']}，{exists['status']}）")
                # 同一工位停止/失败后再建任务：复用行，保留历史 runs，重新开始
                task_id = exists["id"]
                # 上次测试失败的号标记为 retry，换新任务时继续沿用，避免跳到下一颗 SN
                rid_sn, rid_mac = exists["current_sn_id"], exists["current_mac_id"]
                _is_se13 = str(fields.get("line") or "SM13").upper() == "SE13"
                if rid_sn and (rid_mac or _is_se13):
                    try:
                        r = con.execute(
                            "SELECT status FROM oem_sn_pool WHERE id=?", (rid_sn,)).fetchone()
                        m = (con.execute(
                            "SELECT status FROM oem_mac_pool WHERE id=?", (rid_mac,)).fetchone()
                             if rid_mac else None)
                        if (r and r["status"] == "retry"
                                and (_is_se13 or (m and m["status"] == "retry"))):
                            fields["current_sn_id"] = rid_sn
                            fields["current_mac_id"] = rid_mac
                    except Exception:
                        pass
                with self._lock:
                    old = self._tasks.pop(task_id, None)
                if old:
                    old.cancel(release_pool=False)
                _rotate_task_log(task_id)
                sets = ",".join(f"{k}=?" for k in fields)
                con.execute(f"UPDATE station_tasks SET {sets} WHERE id=?",
                            list(fields.values()) + [task_id])
            else:
                active = con.execute(
                    "SELECT COUNT(*) FROM station_tasks WHERE status IN "
                    "('running','pausing','paused','waiting_sn','interrupted')").fetchone()[0]
                if active >= self.MAX_TASKS:
                    raise ValueError(f"最多同时运行 {self.MAX_TASKS} 个工位任务")
                task_id = uuid.uuid4().hex[:12]
                all_fields = {"id": task_id, **fields}
                cols = ",".join(all_fields.keys())
                marks = ",".join("?" for _ in all_fields)
                con.execute(f"INSERT INTO station_tasks({cols}) VALUES({marks})",
                            list(all_fields.values()))
            con.commit()
            row = dict(con.execute("SELECT * FROM station_tasks WHERE id=?",
                                   (task_id,)).fetchone())
        finally:
            con.close()
        # 工位互斥：production 与 interface 共用 station:<ip>；冲突返回 409
        lease_resources = [f"station:{ip}"]
        try:
            lease_res = station_lease.acquire(
                lease_resources, LEASE_KIND, f"production:{task_id}",
                ttl=LEASE_TTL_SECONDS, device_ip=ip)
        except Exception as e:
            # 租约服务异常 fail-open，不阻塞现场
            logger.warning("station_lease acquire 失败（忽略）: %s", e)
            lease_res = {"ok": True}
        if not lease_res.get("ok"):
            owner = station_lease.owner_text(lease_res)
            msg = f"工位 {ip} 已被 {owner} 占用"
            con = _db()
            try:
                if exists:
                    con.execute(
                        "UPDATE station_tasks SET status='stopped', message=?, "
                        "last_error=?, current_step='station_busy', updated_at=? "
                        "WHERE id=?", (msg, msg, _now(), task_id))
                else:
                    con.execute("DELETE FROM station_tasks WHERE id=?", (task_id,))
                con.commit()
            finally:
                con.close()
            raise ValueError(msg)
        # TFTP root 同产品线多工位共享：只登记，不独占
        lease_shared = f"tftp:{tftp_root}"
        try:
            station_lease.acquire_shared(
                lease_shared, LEASE_KIND, f"production:{task_id}",
                device_ip=ip, ttl=LEASE_TTL_SECONDS)
        except Exception as e:
            logger.warning("station_lease acquire_shared 失败（忽略）: %s", e)
            lease_shared = ""
        # 创建任务时就取号并标记 used，多工位并发创建不会拿到同一个 SN：
        # - SE13：只取 Device SN（无 MAC）
        # - SM13：取 SN+MAC 一对
        line_key = str(row.get("line") or "SM13").upper()
        if line_key in ("SE13", "SM13") and not row.get("current_sn_id"):
            key = str(row.get("wo_no") or row.get("test_code") or "").strip()
            batch = f"IDH-{key}" if key else ""
            if line_key == "SE13":
                claimed = StationTask._claim_first_sn("SE13", batch)
                if claimed:
                    con = _db()
                    try:
                        con.execute(
                            "UPDATE station_tasks SET current_sn_id=?, current_sn=?, "
                            "updated_at=? WHERE id=?",
                            (claimed["id"], claimed["sn0"], _now(), task_id))
                        con.commit()
                    finally:
                        con.close()
                    row["current_sn_id"] = claimed["id"]
                    row["current_sn"] = claimed["sn0"]
            else:
                csn, cmac = StationTask._claim_first_pair("SM13", batch)
                if csn and cmac:
                    con = _db()
                    try:
                        con.execute(
                            "UPDATE station_tasks SET current_sn_id=?, current_mac_id=?, "
                            "current_sn=?, current_mac=?, updated_at=? WHERE id=?",
                            (csn["id"], cmac["id"], csn["sn0"], cmac["mac0"],
                             _now(), task_id))
                        con.commit()
                    finally:
                        con.close()
                    row["current_sn_id"] = csn["id"]
                    row["current_mac_id"] = cmac["id"]
                    row["current_sn"] = csn["sn0"]
                    row["current_mac"] = cmac["mac0"]
        task = StationTask(self, task_id, row)
        task.adopt_lease(lease_resources, lease_shared)
        with self._lock:
            self._tasks[task_id] = task
        # 创建时就落一份 oem_<IP>.bin，U-Boot 上电前即可 TFTP 拉取；
        # SE13 用 Device SN，SM13 用刚预占的 SN+MAC；第一轮 prepare 会覆盖。
        try:
            task.pregenerate_oem()
            task.start()
        except Exception:
            try:
                task._release_claims(force=True)
                task._prefetched_pair = None
            except Exception:
                pass
            station_lease.release(lease_resources, LEASE_KIND,
                                  f"production:{task_id}")
            if lease_shared:
                station_lease.release_shared(lease_shared,
                                             f"production:{task_id}")
            raise
        return self.get(task_id)

    # ------------------------------------------------------------------ 控制
    def _task(self, task_id: str) -> StationTask | None:
        with self._lock:
            t = self._tasks.get(task_id)
        if t:
            return t
        con = _db()
        try:
            row = con.execute("SELECT * FROM station_tasks WHERE id=?",
                              (task_id,)).fetchone()
            if not row:
                return None
            t = StationTask(self, task_id, dict(row))
        finally:
            con.close()
        with self._lock:
            self._tasks[task_id] = t
        return t

    def pause(self, task_id: str) -> dict | None:
        t = self._task(task_id)
        if not t:
            return None
        return t.pause()

    def resume(self, task_id: str) -> dict | None:
        t = self._task(task_id)
        if not t:
            return None
        return t.resume()

    def confirm_board_swap(self, task_id: str) -> dict | None:
        t = self._task(task_id)
        if not t:
            return None
        return t.confirm_board_swap()

    def cancel(self, task_id: str) -> dict | None:
        t = self._task(task_id)
        if not t:
            return None
        return t.cancel()

    def delete(self, task_id: str) -> dict | None:
        t = self._task(task_id)
        if not t:
            return None
        res = t.delete()
        with self._lock:
            self._tasks.pop(task_id, None)
        return res

    def mark_defective(self, task_id: str) -> dict | None:
        t = self._task(task_id)
        if not t:
            return None
        return t.mark_defective()

    # ------------------------------------------------------------------ 恢复
    def _recover(self) -> None:
        con = _db()
        try:
            rows = con.execute(
                "SELECT * FROM station_tasks WHERE status IN "
                "('running','pausing','waiting_sn','interrupted','paused') "
                "AND COALESCE(hidden,0)=0").fetchall()
        finally:
            con.close()
        # 服务启动补登记：已在跑的生产任务先占住 station/tftp 租约
        try:
            items, shared_items = [], []
            for row in rows:
                d = dict(row)
                ip = str(d.get("station_ip") or "").strip()
                owner = f"production:{d.get('id')}"
                if ip:
                    items.append({"resources": [f"station:{ip}"],
                                  "kind": LEASE_KIND, "owner_id": owner,
                                  "device_ip": ip})
                try:
                    root = task_tftp_root(str(d.get("line") or "SM13"),
                                          d.get("tftp_root") or "")
                    shared_items.append({"resource": f"tftp:{root}",
                                         "kind": LEASE_KIND,
                                         "owner_id": owner, "device_ip": ip})
                except Exception:
                    pass
            station_lease.backfill_leases(items)
            station_lease.backfill_shared(shared_items)
        except Exception as e:
            logger.warning("服务启动补登记工位租约失败（忽略）: %s", e)
        for row in rows:
            d = dict(row)
            # paused 任务：只释放未烧的 used 预占号，不自动恢复运行（等人工恢复）
            # 释放上次进程遗留的 reserved/burning 号；
            # 预占 used 但未产生 oem_bindings 且 last_result!=pass 的号也释放回 unused，
            # 已烧 OEM 的 used 保持（不能再给别的板使用）。
            sid, mid = d.get("current_sn_id"), d.get("current_mac_id")
            con = _db()
            try:
                for table, rid in (("oem_sn_pool", sid), ("oem_mac_pool", mid)):
                    if rid:
                        con.execute(
                            f"UPDATE {table} SET status='unused', reserve_token=NULL, "
                            f"reserved_at=NULL WHERE id=? AND status IN ('reserved','burning','retry')",
                            (rid,))
                _release_unburned_used(con, d)
                con.commit()
            finally:
                con.close()
            if str(d.get("status") or "") == "paused":
                continue
            con = _db()
            try:
                con.execute(
                    "UPDATE station_tasks SET status='running', pause_requested=0, "
                    "current_flow_id='', current_step='waiting_power_off', "
                    "message='服务重启，任务恢复', updated_at=? WHERE id=?",
                    (_now(), d["id"]))
                con.commit()
                row2 = con.execute("SELECT * FROM station_tasks WHERE id=?",
                                   (d["id"],)).fetchone()
            finally:
                con.close()
            task = StationTask(self, d["id"], dict(row2))
            with self._lock:
                self._tasks[d["id"]] = task
            task.start()


_manager = StationTaskManager()


def get_station_task_manager() -> StationTaskManager:
    return _manager
