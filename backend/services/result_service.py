"""结果服务

管理测试结果的 SQLite 数据库读写，支持历史数据查询和统计。
"""
import json
import logging
import time
import traceback
from datetime import datetime
from typing import List, Optional
from pathlib import Path
from ..models.db_models import TestRecord, StepResult, create_session_factory

logger = logging.getLogger(__name__)

# 老化历史列（旧库用 ALTER TABLE 补齐）
_HISTORY_COLUMNS = {
    "test_code": "TEXT DEFAULT ''",
    "wo_no": "TEXT DEFAULT ''",
    "wo_id": "TEXT DEFAULT ''",
    "idh_task_no": "TEXT DEFAULT ''",
    "device_sn": "TEXT DEFAULT ''",
    "mac0": "TEXT DEFAULT ''",
    "mac1": "TEXT DEFAULT ''",
    "station_no": "TEXT DEFAULT ''",
    "aging_time": "INTEGER DEFAULT 0",
    "loop": "INTEGER DEFAULT 0",
    "reboot": "INTEGER DEFAULT 0",
    "package_name": "TEXT DEFAULT ''",
    "package_version": "TEXT DEFAULT ''",
    "package_md5": "TEXT DEFAULT ''",
    "max_temp": "REAL",
    "avg_temp": "REAL",
    "temp_samples": "INTEGER DEFAULT 0",
    "module_summary": "TEXT DEFAULT ''",
    "fail_items": "TEXT DEFAULT ''",
    # 失败原因：TestInfo/导出已经有 error/error_message，历史详情也要一致
    "error": "TEXT DEFAULT ''",
    "error_message": "TEXT DEFAULT ''",
    # 停止原因：timeout / aborted / deploy_window，历史详情与 TestInfo 对齐
    "stop_reason": "TEXT DEFAULT ''",
    "ai_level": "TEXT DEFAULT ''",
    "ai_report_path": "TEXT DEFAULT ''",
    "archive_dir": "TEXT DEFAULT ''",
    "archive_state": "TEXT DEFAULT 'none'",
    "idh_sync_status": "TEXT DEFAULT ''",
    "idh_log_url": "TEXT DEFAULT ''",
    "history_tag": "TEXT DEFAULT ''",
}
_HISTORY_INDEXES = [
    ("idx_hist_test_code", "web_test_records(test_code)"),
    ("idx_hist_wo_no", "web_test_records(wo_no)"),
    ("idx_hist_device_sn", "web_test_records(device_sn)"),
    ("idx_hist_station", "web_test_records(station_no)"),
    ("idx_hist_created", "web_test_records(created_at)"),
    ("idx_hist_status", "web_test_records(status)"),
]


class ResultService:
    """结果服务 — SQLite 持久化"""

    def __init__(self):
        self._session_factory = None
        self._init_db()

    def _init_db(self):
        try:
            self._session_factory = create_session_factory()
            self._ensure_history_schema()
            try:
                from .aging_archive import ensure_cleanup_scheduler
                ensure_cleanup_scheduler()
            except Exception as e:
                logger.warning(f"老化归档清理调度启动失败（忽略）: {e}")
            try:
                from .idh_service import ensure_aging_outbox_scheduler
                ensure_aging_outbox_scheduler()
            except Exception as e:
                logger.warning(f"老化历史 IDH 补传调度启动失败（忽略）: {e}")
            logger.info("SQLite 数据库连接成功")
        except Exception as e:
            logger.warning(f"SQLite 数据库初始化失败: {e}")

    def _ensure_history_schema(self) -> None:
        """旧库补齐老化历史列和索引（幂等）。

        服务刚重启时旧进程可能还持有 SQLite 写锁，第一次 ALTER 会失败；
        这里重试 3 次，避免 stop_reason 等新列漏加导致详情/保存报错。
        """
        if not self._session_factory:
            return
        from sqlalchemy import text
        last_error = None
        for attempt in range(3):
            session = self._session_factory()
            try:
                cols = {row[1] for row in session.execute(
                    text("PRAGMA table_info(web_test_records)"))}
                for name, ddl in _HISTORY_COLUMNS.items():
                    if name not in cols:
                        session.execute(
                            text(f"ALTER TABLE web_test_records ADD COLUMN {name} {ddl}"))
                for name, target in _HISTORY_INDEXES:
                    session.execute(
                        text(f"CREATE INDEX IF NOT EXISTS {name} ON {target}"))
                # 步骤结果表补 notes（skip/测试已停止等历史详情需要）
                step_cols = {row[1] for row in session.execute(
                    text("PRAGMA table_info(web_test_step_results)"))}
                if step_cols and "notes" not in step_cols:
                    session.execute(text(
                        "ALTER TABLE web_test_step_results "
                        "ADD COLUMN notes TEXT DEFAULT ''"))
                session.commit()
                return
            except Exception as e:
                last_error = e
                session.rollback()
                time.sleep(0.5 * (attempt + 1))
            finally:
                session.close()
        logger.warning(f"老化历史表结构升级失败（已重试 3 次）: {last_error}")

    @staticmethod
    def _history_fields(task: dict) -> dict:
        """从 task/params/extra_info 提取历史维度字段。"""
        params = task.get("params") or {}
        extra = task.get("extra_info") or {}

        def pick(*keys):
            for src in (task, params, extra):
                for key in keys:
                    try:
                        value = src.get(key)
                    except Exception:
                        continue
                    if value not in (None, ""):
                        return value
            return ""

        def as_int(*keys):
            value = pick(*keys)
            try:
                return int(value)
            except (TypeError, ValueError):
                return 0

        test_code = str(pick("test_code") or "").strip().upper()
        wo_no = str(pick("wo_no") or "").strip()
        device_sn = str(pick("device_sn") or "").strip()
        serial_number = str(task.get("serial_number") or "").strip()
        # SE13 Device-SN-only：serial_number 就是设备 DEVICE_SN
        if not device_sn and str(task.get("product_model") or "").upper() == "SE13":
            device_sn = serial_number
        return {
            "test_code": test_code,
            "wo_no": wo_no,
            "wo_id": str(pick("wo_id") or "").strip(),
            "idh_task_no": str(pick("idh_task_no") or "").strip(),
            "device_sn": device_sn,
            "mac0": str(pick("mac0") or "").strip(),
            "mac1": str(pick("mac1") or "").strip(),
            "station_no": str(pick("station_no") or "").strip(),
            "aging_time": as_int("aging_time"),
            "loop": as_int("loop"),
            "reboot": as_int("reboot"),
            "package_name": str(pick("package_name") or "").strip(),
            "package_version": str(pick("package_version") or "").strip(),
            "package_md5": str(pick("package_md5") or "").strip(),
            "history_tag": str(pick("history_tag") or "").strip(),
        }

    def save_test_result(self, task: dict) -> bool:
        """保存/更新测试结果到 SQLite

        Returns:
            True 保存成功，False 保存失败（调用方可感知）
        """
        if not self._session_factory:
            logger.error("保存测试结果失败: 数据库未初始化")
            return False

        session = self._session_factory()
        try:
            test_id = task.get("test_id", "")
            record = session.query(TestRecord).filter_by(test_id=test_id).first()

            if not record:
                record = TestRecord(
                    test_id=test_id,
                    test_type=task.get("test_type", ""),
                    product_model=task.get("product_model", ""),
                    serial_number=task.get("serial_number", ""),
                    serial_port=task.get("serial_port", ""),
                    device_ip=task.get("device_ip", ""),
                    cluster_id=task.get("cluster_id", ""),
                    params=task.get("params", {}),
                    created_at=task.get("created_at", datetime.now()),
                )

            # 更新字段
            record.status = task.get("status", record.status)
            record.total_steps = task.get("total_steps", record.total_steps)
            record.current_step = task.get("current_step", record.current_step)
            record.serial_number = task.get("serial_number") or record.serial_number
            record.board_sn = task.get("board_sn") or record.board_sn
            record.device_ip = task.get("device_ip") or record.device_ip
            record.cluster_id = task.get("cluster_id") or record.cluster_id
            record.passed = task.get("passed", record.passed or 0)
            record.failed = task.get("failed", record.failed or 0)
            record.skipped = task.get("skipped", record.skipped or 0)
            # 失败原因：TestInfo/导出用 error/error_message，历史详情保持一致
            err = str(task.get("error_message") or task.get("error") or "")
            if err:
                record.error = err
                record.error_message = str(
                    task.get("error_message") or task.get("error") or err)
            stop_reason = str(task.get("stop_reason") or "").strip()
            if stop_reason:
                record.stop_reason = stop_reason
            if task.get("params"):
                record.params = task.get("params")
            if task.get("extra_info"):
                record.extra_info = task.get("extra_info")

            if task.get("status") in ("completed", "failed", "stopped"):
                record.finished_at = task.get("finished_at", datetime.now())

            # 计算耗时
            if record.created_at and record.finished_at:
                record.duration_seconds = (record.finished_at - record.created_at).total_seconds()

            # 历史维度字段（产测码/工单/Device SN/老化参数）
            try:
                for key, value in self._history_fields(task).items():
                    if key in ("aging_time", "loop", "reboot"):
                        if value and not getattr(record, key, 0):
                            setattr(record, key, value)
                    elif value and not getattr(record, key, ""):
                        setattr(record, key, value)
            except Exception as e:
                logger.warning(f"[{test_id}] 历史字段写入失败（忽略）: {e}")

            # 老化结束：生成温度/模块/结论摘要（只做一次）
            if (record.status in ("completed", "failed", "stopped")
                    and "aging" in str(record.test_type or "").lower()
                    and (record.max_temp is None or not record.module_summary)):
                try:
                    from .aging_analysis import analyze_aging
                    probe = dict(task)
                    probe.update({
                        "test_id": record.test_id,
                        "status": record.status,
                        "params": record.params or task.get("params") or {},
                        "product_model": record.product_model,
                        "serial_number": record.serial_number,
                        "device_ip": record.device_ip,
                    })
                    analysis = analyze_aging(record.test_id, task=probe)
                    facts = analysis.get("facts") or {}
                    temp = facts.get("temperature") or {}
                    if temp.get("max") is not None:
                        record.max_temp = temp.get("max")
                        record.avg_temp = temp.get("avg")
                        record.temp_samples = temp.get("count") or 0
                    modules = facts.get("module_passes") or {}
                    if modules:
                        record.module_summary = json.dumps(modules, ensure_ascii=False)
                    fails = facts.get("module_fail_markers") or []
                    if fails:
                        record.fail_items = json.dumps(fails, ensure_ascii=False)
                    if analysis.get("level"):
                        record.ai_level = analysis.get("level")
                except Exception as e:
                    logger.warning(f"[{test_id}] 老化历史摘要生成失败（忽略）: {e}")

            session.add(record)
            session.commit()
            return True
        except Exception as e:
            session.rollback()
            logger.error(f"保存测试结果失败: {e}\n{traceback.format_exc()}")
            return False
        finally:
            session.close()

    def save_step_result(self, test_id: str, step_index: int, step_name: str,
                         result: str, message: str, duration_ms: int,
                         step_label: str = "", notes: str = "") -> bool:
        """保存步骤结果到 SQLite

        step_label 是界面展示名（如「芯片检查」），message 是结果说明（如
        「寄存器值不符」）。历史版本误把 message 写进 step_label，导致结果
        详情/导出显示的是消息而不是步骤名。

        Returns:
            True 保存成功，False 保存失败（调用方可感知）
        """
        if not self._session_factory:
            logger.error("保存步骤结果失败: 数据库未初始化")
            return False

        session = self._session_factory()
        try:
            step = StepResult(
                test_id=test_id,
                step_index=step_index,
                step_name=step_name,
                step_label=step_label or step_name,
                result=result,
                duration_ms=duration_ms,
                message=message,
                notes=notes or "",
            )
            session.add(step)
            session.commit()
            return True
        except Exception as e:
            session.rollback()
            logger.error(f"保存步骤结果失败: {e}\n{traceback.format_exc()}")
            return False
        finally:
            session.close()

    def query_results(self, filters: dict) -> dict:
        """查询测试结果 — 支持多条件筛选和分页"""
        if not self._session_factory:
            return {"total": 0, "page": 1, "page_size": 20, "items": []}

        session = self._session_factory()
        try:
            query = session.query(TestRecord)

            if filters.get("test_id"):
                query = query.filter(TestRecord.test_id == filters["test_id"])
            if filters.get("serial_number"):
                query = query.filter(TestRecord.serial_number.like(f"%{filters['serial_number']}%"))
            if filters.get("test_type"):
                test_type = str(filters["test_type"]).strip()
                if "%" in test_type:
                    query = query.filter(TestRecord.test_type.like(test_type))
                else:
                    query = query.filter(TestRecord.test_type == test_type)
            if filters.get("test_code"):
                query = query.filter(
                    TestRecord.test_code == str(filters["test_code"]).strip().upper())
            if filters.get("wo_no"):
                query = query.filter(TestRecord.wo_no.like(f"%{filters['wo_no']}%"))
            if filters.get("device_sn"):
                query = query.filter(
                    TestRecord.device_sn.like(f"%{filters['device_sn']}%"))
            if filters.get("station_no"):
                query = query.filter(TestRecord.station_no == filters["station_no"])
            if filters.get("ai_level"):
                query = query.filter(TestRecord.ai_level == filters["ai_level"])
            if filters.get("archive_state"):
                query = query.filter(TestRecord.archive_state == filters["archive_state"])
            if filters.get("history_tag"):
                query = query.filter(
                    TestRecord.history_tag.like(f"%{filters['history_tag']}%"))
            if filters.get("status"):
                query = query.filter(TestRecord.status == filters["status"])
            if filters.get("product_model"):
                query = query.filter(TestRecord.product_model == filters["product_model"])
            if filters.get("device_ip"):
                query = query.filter(TestRecord.device_ip == filters["device_ip"])
            if filters.get("cluster_id"):
                query = query.filter(TestRecord.cluster_id == filters["cluster_id"])
            if filters.get("start_date"):
                query = query.filter(TestRecord.created_at >= filters["start_date"])
            if filters.get("end_date"):
                query = query.filter(TestRecord.created_at <= filters["end_date"])

            # 按 OEM 烧录批次过滤：用子查询避免大批次触发 SQLite 变量上限
            batch = (filters.get("batch") or "").strip()
            if batch:
                from sqlalchemy import text as _text
                query = query.filter(_text(
                    "test_id IN (SELECT test_id FROM oem_bindings "
                    "WHERE batch = :_batch AND test_id IS NOT NULL AND test_id != '')"
                )).params(_batch=batch)

            total = query.count()
            page = int(filters.get("page", 1))
            page_size = int(filters.get("page_size", 20))
            items = query.order_by(TestRecord.created_at.desc()) \
                .offset((page - 1) * page_size).limit(page_size).all()

            rows = [_record_to_dict(r) for r in items]
            # 附上烧录批次，便于把调试记录与正式生产记录分开看
            if rows:
                from ..config import Config as _Cfg2
                import sqlite3 as _sq2
                _db2 = _Cfg2.DATA_DIR / "results.db"
                _map = {}
                if _db2.exists():
                    _marks = ",".join("?" for _ in rows)
                    try:
                        _con2 = _sq2.connect(str(_db2), timeout=10)
                        try:
                            for r in _con2.execute(
                                    f"SELECT test_id, batch FROM oem_bindings "
                                    f"WHERE test_id IN ({_marks})",
                                    [r["test_id"] for r in rows]):
                                _map[r[0]] = r[1] or ""
                        finally:
                            _con2.close()
                    except Exception:
                        # 新库/未导入工单时没有 oem_bindings 表，忽略批次列
                        _map = {}
                for r in rows:
                    r["batch"] = _map.get(r["test_id"], "")

            return {
                "total": total,
                "page": page,
                "page_size": page_size,
                "items": rows,
            }
        finally:
            session.close()

    @staticmethod
    def _batch_for_test(test_id: str) -> str:
        """按 test_id 查 OEM 烧录批次（无绑定/旧库时返回空）。"""
        if not test_id:
            return ""
        import sqlite3
        from ..config import Config
        db_path = Path(Config.DATA_DIR) / "results.db"
        if not db_path.exists():
            return ""
        try:
            con = sqlite3.connect(str(db_path), timeout=10)
            try:
                row = con.execute(
                    "SELECT batch FROM oem_bindings WHERE test_id=? "
                    "ORDER BY id DESC LIMIT 1", (test_id,)).fetchone()
                return str(row[0] or "") if row else ""
            finally:
                con.close()
        except Exception:
            return ""

    def get_test_detail(self, test_id: str) -> Optional[dict]:
        """获取单个测试详情（含步骤）"""
        if not self._session_factory:
            return None

        session = self._session_factory()
        try:
            record = session.query(TestRecord).filter_by(test_id=test_id).first()
            if not record:
                return None
            result = _record_to_dict(record)
            # 跳过项只以步骤表为准：旧记录/旧 JSON 可能残留 step_name 错位
            # 的 skipped_items（如清理步骤显示成 monitor_aging），先丢弃再重建。
            result.pop("skipped_items", None)
            # 列表接口会补 OEM 烧录批次，详情也补上，避免同一记录两个接口字段不一致
            result["batch"] = self._batch_for_test(test_id)

            # 获取步骤
            steps = session.query(StepResult).filter_by(test_id=test_id) \
                .order_by(StepResult.step_index).all()
            result["steps"] = [
                {
                    "step_index": s.step_index,
                    "step_name": s.step_name or "",
                    "step_label": s.step_label,
                    "result": s.result,
                    "duration_ms": s.duration_ms,
                    "message": s.message,
                    "notes": getattr(s, "notes", "") or "",
                }
                for s in steps
            ]
            result["skipped_items"] = [
                {
                    "step_name": s.step_name or "",
                    "step_label": s.step_label or s.step_name or "",
                    "message": s.message or "",
                }
                for s in steps
                if str(s.result or "").lower() == "skip"
            ]
            return result
        finally:
            session.close()

    def backfill_aging_history(self, dry_run: bool = False) -> dict:
        """把旧老化记录 params 里的产测码/工单/Device SN 回填到显式列（幂等）。"""
        if not self._session_factory:
            return {"scanned": 0, "updated": 0, "dry_run": dry_run}
        session = self._session_factory()
        try:
            rows = session.query(TestRecord).filter(
                TestRecord.test_type.like("%aging%")).all()
            updated = 0
            for record in rows:
                task = {
                    "test_id": record.test_id,
                    "test_type": record.test_type,
                    "product_model": record.product_model,
                    "serial_number": record.serial_number,
                    "device_ip": record.device_ip,
                    "cluster_id": record.cluster_id,
                    "params": record.params or {},
                    "extra_info": record.extra_info or {},
                    "status": record.status,
                }
                changed = False
                for key, value in self._history_fields(task).items():
                    if key in ("aging_time", "loop", "reboot"):
                        if value and not getattr(record, key, 0):
                            setattr(record, key, value)
                            changed = True
                    elif value and not getattr(record, key, ""):
                        setattr(record, key, value)
                        changed = True
                # 旧记录补齐温度/模块/结论摘要（日志还在时）
                if (record.status in ("completed", "failed", "stopped")
                        and (record.max_temp is None or not record.module_summary)):
                    try:
                        from .aging_analysis import analyze_aging
                        analysis = analyze_aging(record.test_id, task=task)
                        facts = analysis.get("facts") or {}
                        temp = facts.get("temperature") or {}
                        if temp.get("max") is not None:
                            record.max_temp = temp.get("max")
                            record.avg_temp = temp.get("avg")
                            record.temp_samples = temp.get("count") or 0
                            changed = True
                        modules = facts.get("module_passes") or {}
                        if modules:
                            record.module_summary = json.dumps(
                                modules, ensure_ascii=False)
                            changed = True
                        fails = facts.get("module_fail_markers") or []
                        if fails:
                            record.fail_items = json.dumps(
                                fails, ensure_ascii=False)
                            changed = True
                        if analysis.get("level"):
                            record.ai_level = analysis.get("level")
                            changed = True
                    except Exception as e:
                        logger.warning(
                            f"[{record.test_id}] 回填老化摘要失败（忽略）: {e}")
                if changed:
                    updated += 1
            if dry_run:
                session.rollback()
            else:
                session.commit()
            return {"scanned": len(rows), "updated": updated, "dry_run": dry_run}
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_statistics(self, filters: dict = None) -> dict:
        """获取统计信息"""
        if not self._session_factory:
            return {"total": 0, "completed": 0, "failed": 0, "running": 0}

        session = self._session_factory()
        try:
            query = session.query(TestRecord)
            if filters:
                if filters.get("start_date"):
                    query = query.filter(TestRecord.created_at >= filters["start_date"])
                if filters.get("end_date"):
                    query = query.filter(TestRecord.created_at <= filters["end_date"])

            total = query.count()
            completed = query.filter(TestRecord.status == "completed").count()
            failed = query.filter(TestRecord.status == "failed").count()
            running = query.filter(TestRecord.status == "running").count()
            stopped = query.filter(TestRecord.status == "stopped").count()

            return {
                "total": total,
                "completed": completed,
                "failed": failed,
                "running": running,
                "stopped": stopped,
                "pass_rate": round(completed / total * 100, 1) if total > 0 else 0,
            }
        finally:
            session.close()

    def export_csv(self, filters: dict = None) -> str:
        """导出测试结果为 CSV 字符串

        Args:
            filters: 同 query_results 的筛选条件

        Returns:
            CSV 格式字符串（含表头）
        """
        import csv
        import io

        # 获取全部数据（不分页）
        all_filters = dict(filters or {})
        all_filters["page"] = 1
        all_filters["page_size"] = 100000  # 大量数据
        result = self.query_results(all_filters)
        items = result.get("items", [])

        output = io.StringIO()
        writer = csv.writer(output)

        # 表头
        writer.writerow([
            "test_id", "test_type", "product_model", "serial_number",
            "test_code", "wo_no", "device_sn", "station_no",
            "board_sn", "device_ip", "status", "passed", "failed",
            "skipped", "total_steps", "duration_seconds",
            "aging_time", "max_temp", "avg_temp", "ai_level", "archive_state",
            "created_at", "finished_at",
        ])

        for item in items:
            writer.writerow([
                item.get("test_id", ""),
                item.get("test_type", ""),
                item.get("product_model", ""),
                item.get("serial_number", ""),
                item.get("test_code", ""),
                item.get("wo_no", ""),
                item.get("device_sn", ""),
                item.get("station_no", ""),
                item.get("board_sn", ""),
                item.get("device_ip", ""),
                item.get("status", ""),
                item.get("passed", 0),
                item.get("failed", 0),
                item.get("skipped", 0),
                item.get("total_steps", 0),
                item.get("duration_seconds", 0),
                item.get("aging_time", 0),
                item.get("max_temp", ""),
                item.get("avg_temp", ""),
                item.get("ai_level", ""),
                item.get("archive_state", ""),
                item.get("created_at", ""),
                item.get("finished_at", ""),
            ])

        return output.getvalue()

    def clean_stale_running_records(self, active_test_ids: set) -> int:
        """清理残留的 running 记录。

        后端重启后，SQLite 中可能有残留的 "running" 记录（测试已不存在于内存中）。
        将这些记录标记为 "interrupted"。
        Args:
            active_test_ids: 当前内存中存在的 test_id 集合
        Returns:
            清理的记录数
        """
        if not self._session_factory:
            return 0

        session = self._session_factory()
        try:
            from datetime import datetime
            stale = session.query(TestRecord).filter(
                TestRecord.status.in_(["running", "pending", "pausing", "paused"])
            ).all()

            count = 0
            for record in stale:
                if record.test_id not in active_test_ids:
                    record.status = "interrupted"
                    record.finished_at = datetime.now()
                    try:
                        record.stop_reason = "interrupted"
                    except Exception:
                        pass
                    try:
                        record.error_message = "服务重启，测试中断（未恢复）"
                    except Exception:
                        pass
                    count += 1

            if count > 0:
                session.commit()
                logger.info(f"清理残留记录: {count} 条 running -> interrupted")
            return count
        except Exception as e:
            session.rollback()
            logger.error(f"清理残留记录失败: {e}")
            return 0
        finally:
            session.close()


def _parse_datetime(value) -> Optional[datetime]:
    """解析日期字符串为 datetime 对象"""
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        # 尝试常见格式: "2026-09-06 16:36:51.953727"
        return datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        pass
    try:
        # ISO 格式: "2026-09-06T16:36:51"
        return datetime.fromisoformat(str(value)[:19])
    except ValueError:
        pass
    return None


def _record_to_dict(r: TestRecord) -> dict:
    """将 TestRecord ORM 对象转为字典"""
    def _json(raw, default):
        try:
            return json.loads(raw) if raw else default
        except Exception:
            return default

    return {
        "test_id": r.test_id,
        "test_type": r.test_type,
        "product_model": r.product_model,
        "serial_number": r.serial_number or "",
        "board_sn": r.board_sn or "",
        "serial_port": r.serial_port or "",
        "device_ip": r.device_ip or "",
        "cluster_id": r.cluster_id or "",
        "params": r.params or {},
        "extra_info": r.extra_info or {},
        "status": r.status,
        "total_steps": r.total_steps or 0,
        "current_step": r.current_step or 0,
        "passed": r.passed or 0,
        "failed": r.failed or 0,
        "skipped": r.skipped or 0,
        "duration_seconds": r.duration_seconds or 0.0,
        "created_at": r.created_at.isoformat() if r.created_at else "",
        "finished_at": r.finished_at.isoformat() if r.finished_at else "",
        # 历史/工单维度
        "test_code": r.test_code or "",
        "wo_no": r.wo_no or "",
        "wo_id": r.wo_id or "",
        "idh_task_no": r.idh_task_no or "",
        "device_sn": r.device_sn or "",
        "mac0": r.mac0 or "",
        "mac1": r.mac1 or "",
        "station_no": r.station_no or "",
        "aging_time": r.aging_time or 0,
        "loop": r.loop or 0,
        "reboot": r.reboot or 0,
        "package_name": r.package_name or "",
        "package_version": r.package_version or "",
        "package_md5": r.package_md5 or "",
        "max_temp": r.max_temp,
        "avg_temp": r.avg_temp,
        "temp_samples": r.temp_samples or 0,
        "module_summary": _json(r.module_summary, {}),
        "fail_items": _json(r.fail_items, []),
        "error": r.error or "",
        "error_message": r.error_message or "",
        "stop_reason": r.stop_reason or "",
        "ai_level": r.ai_level or "",
        "ai_report_path": r.ai_report_path or "",
        "archive_dir": r.archive_dir or "",
        "archive_state": r.archive_state or "none",
        "idh_sync_status": r.idh_sync_status or "",
        "idh_log_url": r.idh_log_url or "",
        "history_tag": r.history_tag or "",
    }