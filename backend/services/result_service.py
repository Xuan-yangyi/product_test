"""结果服务

管理测试结果的 SQLite 数据库读写，支持历史数据查询和统计。
"""
import logging
import traceback
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import bindparam, func, text
from ..models.db_models import TestRecord, StepResult, create_session_factory

logger = logging.getLogger(__name__)


class ResultService:
    """结果服务 — SQLite 持久化"""

    def __init__(self):
        self._session_factory = None
        self._init_db()

    def _init_db(self):
        try:
            self._session_factory = create_session_factory()
            logger.info("SQLite 数据库连接成功")
        except Exception as e:
            logger.warning(f"SQLite 数据库初始化失败: {e}")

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
            if task.get("params"):
                record.params = task.get("params")
            if task.get("extra_info"):
                record.extra_info = task.get("extra_info")

            if task.get("status") in ("completed", "failed", "stopped", "interrupted"):
                record.finished_at = task.get("finished_at", datetime.now())

            # 计算耗时
            if record.created_at and record.finished_at:
                record.duration_seconds = (record.finished_at - record.created_at).total_seconds()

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
                         result: str, message: str, duration_ms: int) -> bool:
        """保存步骤结果到 SQLite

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
                step_label=message,
                result=result,
                duration_ms=duration_ms,
                message=message,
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

    @staticmethod
    def _has_batches(session):
        columns = {r[1] for r in session.execute(text("PRAGMA table_info(oem_bindings)"))}
        return {"test_id", "batch"} <= columns

    def _filtered(self, session, filters):
        query = session.query(TestRecord)
        for key in ("test_id", "test_type", "status", "product_model", "device_ip", "cluster_id"):
            if filters.get(key):
                query = query.filter(getattr(TestRecord, key) == filters[key])
        if filters.get("serial_number"):
            query = query.filter(TestRecord.serial_number.like(f"%{filters['serial_number']}%"))
        if filters.get("start_date"):
            query = query.filter(TestRecord.created_at >= _as_datetime(filters["start_date"]))
        if filters.get("end_date"):
            raw = filters["end_date"]
            end = _as_datetime(raw)
            if isinstance(raw, str) and len(raw.strip()) == 10:
                # 日期选择器按自然日筛选，次日 00:00 为开区间上界。
                if end.date() < datetime.max.date():
                    query = query.filter(TestRecord.created_at < end + timedelta(days=1))
            else:
                query = query.filter(TestRecord.created_at <= end)
        batch = (filters.get("batch") or "").strip()
        if batch:
            if not self._has_batches(session):
                return query.filter(False)
            query = query.filter(text(
                "web_test_records.test_id IN (SELECT test_id FROM oem_bindings "
                "WHERE batch = :batch AND test_id != '')")).params(batch=batch)
        return query

    def query_results(self, filters: dict) -> dict:
        """查询测试结果，按时间和主键稳定倒序分页。"""
        if not self._session_factory:
            return {"total": 0, "page": 1, "page_size": 20, "items": []}

        session = self._session_factory()
        try:
            query = self._filtered(session, filters)
            total = query.count()
            page = int(filters.get("page", 1))
            page_size = int(filters.get("page_size", 20))
            items = (query.order_by(TestRecord.created_at.desc(), TestRecord.id.desc())
                     .offset((page - 1) * page_size).limit(page_size).all())
            rows = [_record_to_dict(r) for r in items]
            batches = {}
            if rows and self._has_batches(session):
                sql = text("SELECT test_id, batch FROM oem_bindings WHERE test_id IN :ids").bindparams(
                    bindparam("ids", expanding=True))
                for start in range(0, len(rows), 500):
                    ids = [r["test_id"] for r in rows[start:start + 500]]
                    batches.update(session.execute(sql, {"ids": ids}).all())
            for row in rows:
                row["batch"] = filters.get("batch") or batches.get(row["test_id"]) or ""

            return {
                "total": total,
                "page": page,
                "page_size": page_size,
                "items": rows,
            }
        finally:
            session.close()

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
                }
                for s in steps
            ]
            return result
        finally:
            session.close()

    def get_statistics(self, filters: dict = None) -> dict:
        """获取统计信息"""
        counts = {}
        if self._session_factory:
            with self._session_factory() as session:
                query = self._filtered(session, filters or {})
                counts = dict(query.with_entities(TestRecord.status, func.count())
                              .group_by(TestRecord.status).all())
        total = sum(counts.values())
        completed = counts.get("completed", 0)
        return {
            "total": total,
            "completed": completed,
            "failed": counts.get("failed", 0),
            "running": counts.get("running", 0),
            "stopped": counts.get("stopped", 0),
            "pass_rate": round(completed / total * 100, 1) if total else 0,
        }

    def export_csv(self, filters: dict = None, limit: int = 50000) -> str:
        """只查询需要导出的行，逐批写入，避免复制整个结果集及查询未导出的批次字段。"""
        import csv
        import io

        fields = ("test_id", "test_type", "product_model", "serial_number",
                  "board_sn", "device_ip", "status", "passed", "failed",
                  "skipped", "total_steps", "duration_seconds", "created_at", "finished_at")
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        if self._session_factory:
            with self._session_factory() as session:
                query = self._filtered(session, filters or {})
                rows = (query.order_by(TestRecord.created_at.desc(), TestRecord.id.desc())
                        .limit(limit).yield_per(500))
                for row in rows:
                    writer.writerow(_record_to_dict(row))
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
                TestRecord.status.in_(("running", "paused"))
            ).all()

            count = 0
            for record in stale:
                if record.test_id not in active_test_ids:
                    record.status = "interrupted"
                    record.finished_at = datetime.now()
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


def _as_datetime(value) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).strip())


def _record_to_dict(r: TestRecord) -> dict:
    """将 TestRecord ORM 对象转为字典"""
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
    }
