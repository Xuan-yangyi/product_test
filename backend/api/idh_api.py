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
    # 本机号段：只传需要改的键，未传的键保持原值
    partition: Optional[dict] = None
    # 按平台地址限流（多工位/多平台时调整配额）
    rate_limit: Optional[dict] = None


class WorkOrderReq(BaseModel):
    wo_no: str = ""
    test_code: str = ""
    line: str = ""              # 导入号池时使用的产品线/批次
    operator: str = ""
    allow_attested: bool = False
    reason: str = ""


class ResultItem(BaseModel):
    sn: str = ""
    device_sn: str = ""          # 返工 device-only 单（SE13）可只带 device_sn
    ref_sn: str = ""             # 返工清单号（SE13 同 device_sn；SM13 为 SN0）
    passed: bool = True
    fail_items: List[str] = []
    result: dict = {}
    test_type: str = ""          # interface | aging（覆盖整批默认值）


class FillReq(BaseModel):
    results: List[ResultItem] = []
    wo_no: str = ""
    test_code: str = ""
    test_type: str = ""          # ""/interface = /sn，aging = /aging


class IdentityItem(BaseModel):
    device_sn: str
    sn: str = ""
    mac0: str = ""
    mac1: str = ""


class IdentityReq(BaseModel):
    items: List[IdentityItem] = []
    wo_no: str = ""
    test_code: str = ""


class IdentityFromDeviceReq(BaseModel):
    device_ip: str
    wo_no: str = ""
    test_code: str = ""


class ReleaseReq(BaseModel):
    wo_no: str = ""
    dry_run: bool = True


class AgingDiscoverReq(BaseModel):
    test_code: str
    wo_no: str = ""
    interface: str = "eth0"
    timeout: int = 2
    device_sns: List[str] = []
    # 手动网段（例如 10.80.40.1 ~ 10.80.40.254）；留空则扫描 interface 所在 /24
    start_ip: str = ""
    end_ip: str = ""


@router.post("/aging/discover")
def aging_discover(req: AgingDiscoverReq):
    """扫描工位网段，按本工单 Device SN 匹配在线设备。"""
    from ..services import aging_discovery
    try:
        return {"code": 0, "data": aging_discovery.discover(
            req.test_code, req.wo_no, req.interface, req.timeout,
            req.device_sns, req.start_ip, req.end_ip)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("老化设备发现失败")
        raise HTTPException(status_code=500, detail=f"老化设备发现失败: {e}")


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
        try:
            from ..services import firmware_manager, firmware_prepare
            fw = data.get("firmware")
            if (firmware_manager.auto_provision_enabled()
                    and isinstance(fw, dict) and fw):
                data["firmware_prepare"] = firmware_prepare.start_job(
                    req.test_code, req.wo_no,
                    operator=req.operator or "qt",
                    allow_attested=req.allow_attested, reason=req.reason,
                    order=data)
        except Exception as e:
            data["firmware_prepare"] = {
                "status": "failed", "stage": "failed",
                "error_code": getattr(e, "code", "prepare_failed"),
                "error_message": str(e)[:300]}
        return {"code": 0, "message": "success", "data": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/work-orders")
def list_work_orders(limit: int = 100):
    """历史工单列表：产测码唯一，一个产测码一行。"""
    return {"items": idh_service.list_work_orders(limit)}


@router.get("/work-orders/{test_code}")
def get_work_order_detail(test_code: str):
    """工单快照 + 每个 SN 最近的生产/接口/老化结果。"""
    try:
        return {"code": 0, "data": idh_service.get_work_order_detail(test_code)}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/task")
def create_test_task(req: WorkOrderReq):
    """凭产测码在 IDH 侧一键创建测试任务，返回快照配置。"""
    try:
        data = idh_service.create_test_task(req.test_code)
        return {"code": 0, "message": data.get("task_message") or "success",
                "data": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/import")
def import_sns(req: WorkOrderReq):
    """拉取工单并把待测 SN 导入号池（开启本机号段时只导入本机那一段）。"""
    try:
        return {"code": 0, "message": "success",
                "data": idh_service.import_work_order_sns(req.wo_no, req.test_code, req.line)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/segment")
def get_segment(wo_no: str = "", test_code: str = ""):
    """预览本机号段：本段命中多少 SN、前几条是什么、已在本地号池的有多少（只读）。"""
    try:
        return {"code": 0, "message": "success",
                "data": idh_service.preview_station_slice(wo_no, test_code)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/release")
def release_pool(req: ReleaseReq):
    """释放本机「本工单 + 未使用」的号；绑定记录保留，删前落 CSV。

    dry_run=true 只统计不删，页面先预览再确认。
    """
    try:
        return {"code": 0, "message": "success",
                "data": idh_service.release_work_order_pool(req.wo_no, req.dry_run)}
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
                                            req.wo_no, req.test_code,
                                            test_type=req.test_type)
            return {"code": 0, "message": data.get("message", "回填成功"), "data": data}
        # 未显式传结果：从烧录绑定中取本工单的成功烧录记录
        results = _collect_results(req.wo_no)
        if not results:
            raise ValueError("没有可回填的测试结果（请先完成测试并烧录 SN）")
        data = idh_service.fill_results(results, req.wo_no, req.test_code,
                                        test_type=req.test_type)
        # 整批回填 = 操作员表示本工单收尾；开启本机号段时顺手释放没用掉的号。
        # 单台自动回填不走这里，避免测到一半把号池清空。
        released = idh_service.maybe_auto_release(req.wo_no, trigger="batch_fill")
        if released:
            data["release"] = released
        return {"code": 0, "message": data.get("message", "回填成功"), "data": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/identity")
def upload_identity(req: IdentityReq):
    """按 Device SN 上传设备实际读取到的 SN/MAC（不预生成 SN/MAC 的型号）。"""
    try:
        data = idh_service.upload_identity(
            [i.model_dump() for i in req.items], req.wo_no, req.test_code)
        return {"code": 0, "message": data.get("message", "上传成功"), "data": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/identity/from-device")
def upload_identity_from_device(req: IdentityFromDeviceReq):
    """读取设备 OEM 区实际 SN/MAC 后上传 IDH。"""
    try:
        data = idh_service.upload_identity_from_device(
            req.device_ip, req.wo_no, req.test_code)
        return {"code": 0, "message": data.get("message", "上传成功"), "data": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/outbox")
def get_outbox(limit: int = 50):
    """待回传队列（断网时排队的回填报文）"""
    return idh_service.list_outbox(limit)


@router.post("/outbox/retry")
def retry_outbox():
    """立即补传一次（忽略退避间隔）"""
    try:
        return {"code": 0, "data": idh_service.flush_outbox(force=True)}
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


class RetryIdentityReq(BaseModel):
    device_sn: str = ""
    test_code: str = ""


@router.post("/outbox/retry-identity")
def retry_identity(req: RetryIdentityReq = RetryIdentityReq()):
    """blocked 的身份回传行改回 pending 并用同一 Device SN 补传一次。

    用于 SE13 修复「带 sn 上传被判 SN 已存在」后的历史 blocked 记录。
    """
    try:
        return {"code": 0, "data": idh_service.retry_blocked_identity(
            req.device_sn, req.test_code)}
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


class OutboxDiscardReq(BaseModel):
    ids: List[int] = []
    status: str = "blocked"     # blocked | dead | superseded（pending 需显式 ids）
    test_id: str = ""
    sn: str = ""


@router.post("/outbox/discard")
def discard_outbox(req: OutboxDiscardReq):
    """人工丢弃 outbox 记录（P1-3：清理 blocked/dead；不删除，状态改 discarded）。"""
    try:
        data = idh_service.discard_outbox(
            ids=req.ids, status=req.status, test_id=req.test_id, sn=req.sn)
        return {"code": 0, "message": f"已丢弃 {data['discarded']} 条待回传记录",
                "data": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


def _collect_results(wo_no: str = "") -> List[dict]:
    """收集本工单的测试结果。

    以 OEM 烧录绑定为准：只取本工单批次、烧录成功（result=pass）、且已完成/失败的测试。
    同一 SN 多次烧录时取最后一次，避免重复上报。
    """
    import sqlite3
    from ..config import Config
    from ..services.oem_service import get_oem_service

    cfg = idh_service._load()
    wo = (wo_no or "").strip() or (cfg.get("wo_no") or "").strip()
    if not wo:
        return []
    line = (cfg.get("line") or "SE13").strip()
    svc = get_oem_service()
    svc.ensure_tables()
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=10)
    con.row_factory = sqlite3.Row
    try:
        # 一次 JOIN 取完，避免逐条查询；按 sn0 取最后一条绑定
        rows = con.execute(
            "SELECT b.sn0, b.burned_at, r.test_id, r.product_model, r.status, "
            "r.total_steps, r.passed, r.failed, r.skipped, r.duration_seconds "
            "FROM oem_bindings b JOIN web_test_records r ON r.test_id = b.test_id "
            "WHERE b.batch=? AND b.line=? AND b.result='pass' "
            "AND b.test_id IS NOT NULL AND b.test_id != '' "
            "AND r.status IN ('completed','failed') "
            "ORDER BY b.id", (f"IDH-{wo}", line)).fetchall()
        if not rows:
            return []
        latest = {}
        for r in rows:
            latest[r["sn0"]] = r          # 后出现的覆盖前面的，即最后一次烧录
        # 失败项：取这些测试记录里 result=fail 的步骤，供 IDH 展示具体失败事项
        ids = list({r["test_id"] for r in latest.values()})
        fails: dict = {}
        if ids:
            marks = ",".join("?" for _ in ids)
            for f in con.execute(
                    f"SELECT test_id, step_label, step_name, message "
                    f"FROM web_test_step_results WHERE test_id IN ({marks}) "
                    f"AND result IN ('fail','failed') ORDER BY step_index", ids):
                label = (f["step_label"] or f["step_name"] or "").strip()
                msg = (f["message"] or "").strip()
                text = f"{label}: {msg}" if label and msg else (label or msg)
                if text:
                    fails.setdefault(f["test_id"], []).append(text)
        out = []
        for sn, r in latest.items():
            item = {
                "sn": sn,
                "passed": (r["status"] == "completed"),
                "result": {
                    "test_id": r["test_id"],
                    "product_model": r["product_model"],
                    "status": r["status"],
                    "total_steps": r["total_steps"],
                    "passed_steps": r["passed"],
                    "failed_steps": r["failed"],
                    "skipped_steps": r["skipped"],
                    "duration_seconds": r["duration_seconds"],
                    "batch": f"IDH-{wo}",
                    "burned_at": r["burned_at"],
                },
            }
            fi = fails.get(r["test_id"]) or []
            if fi:
                item["fail_items"] = fi
                item["result"]["fail_items"] = fi
                item["result"]["error"] = "; ".join(fi)
                item["result"]["error_message"] = item["result"]["error"]
            out.append(item)
        return out
    finally:
        con.close()
