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
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

import httpx

from ..config import Config
from .oem_service import get_oem_service

logger = logging.getLogger(__name__)

API_BASE = "http://127.0.0.1:8099/api/v1"
MAX_TASKS = 10
# 接口循环等待设备 SSH：每次连接 5s，超时后 5s 重试，累计 5 分钟判网络失败
SSH_PROBE_TIMEOUT = 5
SSH_PROBE_INTERVAL = 5
SSH_PROBE_TOTAL = 300

# 循环任务无人值守，人工确认项会一直等 interaction（900s）导致整轮卡死；
# 这些用例只保留给单次接口测试，循环里直接跳过。
MANUAL_CASES = {"led_check", "hdmi_check", "power_key_check",
                "reset_key_check", "rtc_cell_check"}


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
        con.commit()
    finally:
        con.close()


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
        self._oem_transfer_seen = bool(row.get("oem_transfer_seen") or 0)
        self._oem_transfer_active = False
        # stop 后 worker 不能再把状态改回 running/paused，也不能重新打开 TFTP
        self._stop_requested = False
        self._tftp_op_lock = threading.RLock()
        self._tftp_allow_ident = None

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

    # ---------------------------------------------------------------- 控制
    def start(self, message: str = "接口循环任务运行中") -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._pause.clear()
        self._resume.clear()
        self._stop_requested = False
        self._tftp_allow_ident = None
        self._update(status="running", message=message,
                     finished_at=None, last_error="", consecutive_failures=0)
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
        self._resume.clear()
        self._pause.set()
        status = "pausing" if self._thread and self._thread.is_alive() else "paused"
        self._update(pause_requested=1, status=status,
                     message="当前测试完成后暂停" if status == "pausing" else "已暂停")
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
        return changed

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
                item = self._claim_item()
            if not item:
                self._log("恢复时重新生成 OEM 跳过：工单没有可用 Device SN")
                return
            self._update(current_device_sn=item["device_sn"])
            self._write_oem_item(item)
            self._log(f"恢复时已重新生成 OEM：Device SN={item['device_sn']}")
        except Exception as e:
            self._log(f"恢复时重新生成 OEM 失败: {e}")

    def _claim_status(self, device_sn: str) -> str:
        ds = str(device_sn or "").strip()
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
                code, ds, self.task_id, "burned")
        except Exception as e:
            self._log(f"标记 SN {ds} 已烧录失败（停止时将按保守策略保留）: {e}")

    def _is_sn_burned(self, device_sn: str) -> bool:
        """确认当前 SN 是否可能已经烧进设备。

        只有能明确证明“这块板当前的 DEVICE_SN 不是该 SN，且本轮没有看到
        OEM 被 TFTP 拉取”时才返回 False；其余情况一律按已烧录/不确定保留。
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

        # 最后的确认手段：读设备当前 DEVICE_SN
        ip = str(self.cfg.get("station_ip") or "").strip()
        try:
            oem = get_oem_service().read_device_oem(
                ip, timeout=SSH_PROBE_TIMEOUT, require_fields=False)
        except Exception as e:
            self._log(f"确认 SN 是否已烧录失败（按已烧录保留 claim）: {e}")
            return True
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

    def resume(self) -> dict:
        # 恢复时重新拉工单和工位配置：平台改过的测试项/OEM 配置、工位 IP 立即生效
        self.refresh_work_order()
        ip_changed = self.refresh_station_config()
        # 上一轮失败后恢复：视为重新开始，先清空失败状态和历史记录
        failed = (str(self.cfg.get("last_result") or "").lower() == "fail"
                  or str(self.cfg.get("current_step") or "") == "failed")
        if failed:
            self._reset_failed_run()
        # 恢复动作由 API 线程执行：允许本线程在 stop 标记仍存在时打开 TFTP/生成 OEM，
        # 但旧 worker 线程仍然被 _stop_requested 拦住，不能重新打开。
        self._tftp_allow_ident = threading.get_ident()
        try:
            # 恢复时先把本产品的 TFTP 端口打开（端口被其它产品占用会记录错误）
            try:
                self._ensure_tftp()
            except Exception as e:
                self._log(f"恢复时打开 TFTP 失败: {e}")
            # 失败停止、人工停止或工位 IP 变更后恢复：重新生成 oem_<IP>.bin
            stopped = (str(self.cfg.get("status") or "") == "stopped"
                       or self._stop.is_set())
            if failed or stopped or ip_changed:
                self._regenerate_oem_on_resume()
        finally:
            self._tftp_allow_ident = None
        self._pause.clear()
        self._resume.set()
        # 旧线程可能正在退出（stop 后还没走到 finally）：先等它结束再清 _stop
        # 重新起线程，否则线程看到 _stop 直接退出，任务会卡在 running 且不写 OEM。
        old = self._thread
        if self._stop.is_set() and old and old.is_alive() and \
                old is not threading.current_thread():
            old.join(timeout=5)
        if self._stop.is_set() or not self._thread or not self._thread.is_alive():
            self._stop.clear()
            self.start(message="已恢复，重新开始")
        else:
            self._update(status="running", pause_requested=0, message="已恢复")
        return self.manager.get(self.task_id) or {}

    def stop(self, release_claim: bool = True) -> dict:
        # 先标记“人工停止”，worker 后续任何 paused/running 写入都会被忽略
        self._stop_requested = True
        self._stop.set()
        self._resume.set()
        tid = self._current_test_id
        if tid:
            try:
                httpx.post(f"{API_BASE}/tests/{tid}/stop", timeout=10)
            except Exception:
                pass
        if release_claim:
            ds = str(self.cfg.get("current_device_sn") or "").strip()
            if ds:
                # 只有能明确确认“未烧录”才释放；已烧录/不确定一律保留。
                keep = self._is_sn_burned(ds)
                if keep:
                    self._log(f"停止时保留 SN {ds} 的 claim（已烧录或无法确认未烧录）")
                else:
                    self._log(f"停止时确认 SN {ds} 未烧录，释放 claim")
                    try:
                        from . import idh_service
                        idh_service.release_work_order_sn_claim(
                            str(self.cfg.get("test_code") or ""), ds, self.task_id)
                    except Exception:
                        pass
        self._update(status="stopped", message="已停止", finished_at=_now(),
                     current_step="stopped", current_test_id="")
        try:
            self._release_tftp()
        except Exception:
            pass
        return self.manager.get(self.task_id) or {}

    def delete(self) -> None:
        """删除任务并清空本任务的运行数据（不可恢复）。"""
        self.stop()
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
                idh_service.set_work_order_sn_claim(code, ds, self.task_id,
                                                    "defective")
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
                     "chip": "CV84X6", "hw_version": "V1", "vender": "SOPHGO"},
            "SM13": {"product_type": "0x16", "module_type": "S64-N3-83-10",
                     "dts_type": "cv84x6_sm13v1_32G", "product": "SM13",
                     "chip": "CV84X6", "hw_version": "V1", "vender": "SOPHGO"},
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
        """接口循环也保持 TFTP 端口打开，root 指向本产品目录。"""
        from .production import firmware_service
        from .production.flow_manager import load_config, product_tftp_dir
        from .production.tftp_server import get_tftp_server

        line = self._line()
        cfg = load_config()
        # 产品专属 TFTP 目录（data/Firmware/<LINE>），按当前任务产品线选择
        root = product_tftp_dir(line).resolve()
        pkg = None
        try:
            pkg = Path(firmware_service.package_dir(cfg)).resolve()
            if not pkg.is_dir():
                pkg = None
        except Exception:
            pkg = None

        # 产品目录必须自包含：把固件包内容同步进去，
        # boot.scr/fip.bin 等从本产品目录直接可取。
        if pkg:
            try:
                from .production.tftp_server import sync_tftp_root
                _target = product_tftp_dir(line)
                _n = sync_tftp_root(_target, pkg)
                self._log(f"产品 TFTP 目录已同步固件文件: {_target} "
                          f"(新增/更新 {_n} 个)")
            except Exception as e:
                self._log(f"同步产品 TFTP 目录失败（忽略）: {e}")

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
        if pkg:
            srv.set_extra_root(pkg)
        if not srv.start():
            raise RuntimeError(
                "TFTP 端口 69 启动失败: " + str(srv.status().get("error") or "未知错误"))
        self._attach_tftp_listener()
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

    def _claim_item(self):
        """从产测码工单中按顺序原子领取下一个 Device SN。"""
        from . import idh_service
        return idh_service.claim_next_work_order_sn(
            str(self.cfg.get("test_code") or ""),
            str(self.cfg.get("wo_no") or ""),
            self.task_id)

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
                except OemCheckError:
                    raise
                except Exception as e:
                    raise OemCheckError(f"OEM 校验异常: {e}")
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
                if expect_mac and _norm(actual_mac) != _norm(expect_mac):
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
        try:
            with self._tftp_op_lock:
                if not self._tftp_allowed():
                    self._log("任务已停止，跳过生成 OEM/打开 TFTP")
                    return
                self._ensure_tftp()
                from .production.oem_file import write_station_oem
                written, errors = write_station_oem(
                    self._line(), str(self.cfg.get("station_ip") or ""),
                    str(item.get("sn") or ""), str(item.get("device_sn") or ""),
                    str(item.get("mac0") or ""), str(item.get("mac1") or ""),
                    self._product_fields())
                if written:
                    self._log("已生成 OEM: " + ", ".join(written))
                for err in errors:
                    self._log(f"生成 OEM 失败: {err}")
        except Exception as e:
            self._log(f"生成 OEM 异常: {e}")

    def pregenerate_oem(self) -> None:
        """创建任务时先从工单按序领取 Device SN，生成 OEM 并打开 TFTP。"""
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
                         message=f"工单 Device SN={item['device_sn']}")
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
        return test_id

    def _wait_test(self, test_id: str) -> tuple[bool, list[str], str]:
        deadline = time.time() + float(self.cfg.get("test_timeout") or 3600)
        final = {}
        timed_out = True
        with httpx.Client(timeout=15) as c:
            while time.time() < deadline:
                if self._stop.is_set():
                    try:
                        c.post(f"{API_BASE}/tests/{test_id}/stop")
                    except Exception:
                        pass
                    return False, [], "已停止"
                r = c.get(f"{API_BASE}/tests/{test_id}")
                if r.status_code != 200:
                    time.sleep(2)
                    continue
                final = r.json()
                status = final.get("status", "")
                current = final.get("current_step_name") or ""
                if current:
                    self._update(current_step=current)
                if status in ("completed", "failed", "stopped"):
                    timed_out = False
                    break
                time.sleep(2)
        if timed_out:
            try:
                with httpx.Client(timeout=10) as c:
                    c.post(f"{API_BASE}/tests/{test_id}/stop")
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

    def _wait_for_ssh_down(self) -> bool:
        """成功后等设备断开 SSH（换板/断电）再允许下一轮。"""
        while not self._stop.is_set():
            if self._pause.is_set() and not self._wait_if_paused():
                return False
            if not self._ssh_up():
                self._log("SSH 已断开，允许进入下一轮")
                return True
            self._update(current_step="waiting_unplug",
                         message="测试通过，等待设备断开/换板（SSH 保持连接时不开始下一轮）")
            time.sleep(3)
        return False

    def _wait_for_ssh_up(self) -> bool:
        """换板后等新设备 SSH 就绪，再读取 Device SN（可随时停止）。"""
        while not self._stop.is_set():
            if self._pause.is_set() and not self._wait_if_paused():
                return False
            if self._ssh_up():
                self._log("新设备 SSH 已就绪，开始下一轮")
                return True
            self._update(current_step="waiting_plug",
                         message="等待新设备上电/SSH 连接…")
            time.sleep(3)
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
                cycle = int(self.cfg.get("current_cycle") or 0) + 1
                self._update(current_cycle=cycle, current_step="claiming_sn",
                             message="从工单按顺序领取 Device SN")
                item = self._claim_item()
                if not item:
                    if self._stop.is_set() or getattr(self, "_stop_requested", False):
                        return
                    self._update(status="paused", current_step="waiting_sn",
                                 message="工单没有可用 Device SN，任务暂停")
                    self._log("工单没有可用 Device SN，任务暂停")
                    return
                ds = str(item["device_sn"])
                # OEM 只依赖工单 SN/MAC，不依赖设备当前状态；先写文件再检查设备
                self._oem_transfer_seen = False
                self._oem_transfer_active = False
                self._update(current_device_sn=ds, current_step="writing_oem",
                             oem_transfer_seen=0,
                             message=f"工单 Device SN={ds}，生成 OEM")
                self._write_oem_item(item)
                if self._stop.is_set() or getattr(self, "_stop_requested", False):
                    return
                self._update(current_step="checking_device",
                             message=f"工单 Device SN={ds}，检查设备")
                try:
                    self._check_device(ds, item)
                except OemCheckError as e:
                    # OEM 已写入/校验失败：直接停止，不进入后续测试，SN 标记 failed
                    try:
                        from . import idh_service
                        idh_service.set_work_order_sn_claim(
                            str(self.cfg.get("test_code") or ""), ds,
                            self.task_id, "failed")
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
                                 message=f"设备不可用（{ds}）：{e}",
                                 last_error=str(e))
                    self._log(f"设备不可用，任务暂停: {e}")
                    return
                if self._stop.is_set() or getattr(self, "_stop_requested", False):
                    return
                self._update(current_step="device_ready",
                             message=f"设备 SSH 已就绪，OEM 烧录完成，"
                                     f"开始接口测试 Device SN={ds}（工单顺序）")
                # OEM 烧录完成后先回传身份，测试成功/失败都不影响这次上报
                self._upload_identity_async()
                started = _now()
                test_id = self._start_test(ds)
                passed, fails, err = self._wait_test(test_id)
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
                            str(self.cfg.get("test_code") or ""), ds,
                            self.task_id, "passed")
                    except Exception as e:
                        self._log(f"标记工单 SN 通过失败: {e}")
                    self._update(last_passed_sn=ds, consecutive_failures=0,
                                 total_pass=int(self.cfg.get("total_pass") or 0) + 1,
                                 last_result="pass", last_error="",
                                 current_test_id=test_id, current_step="idle",
                                 message=f"Device SN {ds} 测试通过")
                    if max_cycles and cycle >= max_cycles:
                        self._update(status="stopped", current_step="done",
                                     message=f"达到计划轮次 {max_cycles}",
                                     finished_at=_now())
                        try:
                            self._release_tftp()
                        except Exception:
                            pass
                        return
                    # 同一块板 SSH 不断开时绝不自动开下一轮
                    if not self._wait_for_ssh_down():
                        return
                    if not self._wait_for_ssh_up():
                        return
                else:
                    cons = int(self.cfg.get("consecutive_failures") or 0) + 1
                    try:
                        from . import idh_service
                        idh_service.set_work_order_sn_claim(
                            str(self.cfg.get("test_code") or ""), ds,
                            self.task_id, "failed")
                    except Exception as e:
                        self._log(f"标记工单 SN 失败失败: {e}")
                    # 接口循环只跑一轮：本轮失败立即停止，不再重试/下一轮
                    self._update(consecutive_failures=cons,
                                 total_fail=int(self.cfg.get("total_fail") or 0) + 1,
                                 last_result="fail", last_error=err,
                                 current_test_id=test_id, current_step="failed",
                                 status="stopped", finished_at=_now(),
                                 message=(f"Device SN {ds} 测试失败，任务停止"
                                          + (f"：{fails[0]}" if fails else "")))
                    self._log(f"Device SN {ds} 测试失败，任务停止")
                    try:
                        self._release_tftp()
                    except Exception:
                        pass
                    return
                self._update(current_step="waiting_next", message="等待下一块板")
        except Exception as e:
            logger.exception("接口循环任务异常")
            if self._stop.is_set() or getattr(self, "_stop_requested", False):
                self._log(f"任务已停止，忽略 worker 退出异常: {e}")
                return
            self._update(status="paused", current_step="error",
                         message=f"任务异常：{e}", last_error=str(e))
        finally:
            self._current_test_id = ""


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
                "SELECT * FROM interface_loop_tasks WHERE status IN ('running','pausing') "
                "AND COALESCE(hidden,0)=0").fetchall()
        finally:
            con.close()
        for row in rows:
            t = InterfaceLoopTask(self, dict(row))
            with self._lock:
                self._tasks[t.task_id] = t
            t.start()

    def list(self) -> list[dict]:
        con = _db()
        try:
            rows = con.execute(
                "SELECT * FROM interface_loop_tasks WHERE COALESCE(hidden,0)=0 "
                "ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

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

    def resume(self, task_id: str) -> Optional[dict]:
        t = self._task(task_id)
        return t.resume() if t else None

    def stop(self, task_id: str) -> Optional[dict]:
        t = self._task(task_id)
        return t.stop() if t else None

    def delete(self, task_id: str) -> Optional[dict]:
        t = self._task(task_id)
        if not t:
            return None
        t.delete()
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
