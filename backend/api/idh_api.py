"""IDH 协同平台对接 API"""
import logging
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services import idh_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/idh", tags=["idh"])


class ConfigReq(BaseModel):
    enabled: Optional[bool] = None
    base_url: Optional[str] = None
    wo_no: Optional[str] = None
    test_code: Optional[str] = None
    auto_fill: Optional[bool] = None
    line: Optional[str] = None


class WorkOrderReq(BaseModel):
    wo_no: str = ""
    test_code: str = ""


class ResultItem(BaseModel):
    sn: str
    passed: bool = True
    result: dict = {}


class FillReq(BaseModel):
    results: List[ResultItem] = []
    wo_no: str = ""
    test_code: str = ""


@router.get("/config")
def get_config():
    return idh_service.public_config()


@router.post("/config")
def set_config(req: ConfigReq):
    try:
        return idh_service.update_config(req.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/work-order")
def work_order(req: WorkOrderReq):
    """拉取工单信息与待测 SN（不导入号池）。"""
    try:
        data = idh_service.fetch_work_order(req.wo_no, req.test_code)
        return {"code": 0, "message": "success", "data": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/import")
def import_sns(req: WorkOrderReq):
    """拉取工单并把待测 SN 导入号池。"""
    try:
        return {"code": 0, "message": "success",
                "data": idh_service.import_work_order_sns(req.wo_no, req.test_code)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/fill")
def fill(req: FillReq):
    """回填测试结果（显式 results 或按测试记录自动收集）。"""
    try:
        if req.results:
            data = idh_service.fill_results([r.model_dump() for r in req.results],
                                            req.wo_no, req.test_code)
            return {"code": 0, "message": data.get("message", "回填成功"), "data": data}
        # 未显式传结果：从测试记录中取最近完成、且 SN 在本工单号池里的记录
        results = _collect_results()
        if not results:
            raise ValueError("没有可回填的测试结果（请先完成测试并烧录 SN）")
        data = idh_service.fill_results(results, req.wo_no, req.test_code)
        return {"code": 0, "message": data.get("message", "回填成功"), "data": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


def _collect_results() -> List[dict]:
    """收集本工单的测试结果。

    以 OEM 烧录绑定为准：只取本工单批次（IDH-工单号）烧录成功、且带 test_id 的记录，
    再去测试记录表取对应那次测试。这样即使工程调试在同一个 SN 上跑过，
    也不会被当作正式结果回填。
    """
    import sqlite3
    from ..config import Config
    from ..services.oem_service import get_oem_service

    cfg = idh_service._load()
    wo = (cfg.get("wo_no") or "").strip()
    if not wo:
        return []
    svc = get_oem_service()
    svc.ensure_tables()
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=10)
    con.row_factory = sqlite3.Row
    try:
        binds = con.execute(
            "SELECT sn0, test_id, result, burned_at FROM oem_bindings "
            "WHERE batch=? AND test_id IS NOT NULL AND test_id != '' "
            "ORDER BY id", (f"IDH-{wo}",)).fetchall()
        if not binds:
            return []
        out = []
        for b in binds:
            row = con.execute(
                "SELECT * FROM web_test_records WHERE test_id=?", (b["test_id"],)).fetchone()
            if not row:
                continue
            passed = (row["status"] == "completed")
            out.append({
                "sn": b["sn0"],
                "passed": passed,
                "result": {
                    "test_id": row["test_id"],
                    "product_model": row["product_model"],
                    "status": row["status"],
                    "total_steps": row["total_steps"],
                    "passed_steps": row["passed"],
                    "failed_steps": row["failed"],
                    "duration_seconds": row["duration_seconds"],
                    "batch": f"IDH-{wo}",
                    "burned_at": b["burned_at"],
                },
            })
        return out
    finally:
        con.close()
