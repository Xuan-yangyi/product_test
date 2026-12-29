"""接口测试按工位循环任务 API。

路由前缀 /api/v1/interface/loop，与生产循环 /api/v1/production/loop 平行。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..config import Config
from ..services.interface_loop import get_interface_loop_manager
from ..services.production import station_config
from ..services.rework_config import rework_enabled

logger = logging.getLogger(__name__)
_release_audit_lock = threading.Lock()

router = APIRouter(prefix="/api/v1/interface/loop", tags=["interface-loop"])


class InterfaceLoopBatchReq(BaseModel):
    station_nos: list[int] = []
    test_code: str = ""
    wo_no: str = ""
    profile: str = ""
    test_type: str = ""
    product_model: str = ""
    test_options: dict = {}
    max_cycles: int = 0
    max_consecutive_failures: int = 3
    sn_same_wait_seconds: int = 30
    sn_same_retries: int = 3
    test_timeout: int = 3600
    identity_policy: str = ""      # rework: keep | reburn
    flash_policy: str = ""         # rework: flash | no_flash
    dry_run: bool = False


def _profile_for_product(product_model: str, requested: str) -> str:
    """接口 profile 必须匹配工单产品型号，避免 SE13 工单沿用 SM13 模板。

    前端正常会传正确的 profile；这里兜底处理旧前端/缓存，按型号前缀在
    cfg/profiles 下找同名 profile（如 SE13 → "SE13 S64-A0-A3-10"）。
    """
    key = str(product_model or "").upper().split("(")[0].strip()
    if not key:
        return requested
    try:
        from ..config import Config
        names = [p.name for p in (Config.CFG_DIR / "profiles").iterdir()
                 if p.is_dir()]
    except Exception:
        return requested
    hit = next((n for n in names if key in n.upper()), None)
    if hit and key not in str(requested or "").upper():
        return hit
    return requested


def _stations_by_no() -> dict[int, dict]:
    out = {}
    for s in station_config.load().get("stations") or []:
        try:
            out[int(s["no"])] = s
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _forbidden_test_codes() -> set[str]:
    """正式工单产测码黑名单（production_config.forbidden_test_codes）。"""
    try:
        from ..services.production.flow_manager import load_config
        raw = load_config().get("forbidden_test_codes") or []
        if isinstance(raw, str):
            raw = [raw]
        return {str(x).strip().upper() for x in raw if str(x).strip()}
    except Exception:
        return set()


@router.post("/tasks/batch")
def create_batch(req: InterfaceLoopBatchReq):
    """按工位号批量创建接口循环任务。

    每个工位只允许一个活动任务；单个工位失败不影响其它工位。
    """
    stations = _stations_by_no()
    nos = []
    for n in req.station_nos:
        try:
            n = int(n)
        except (TypeError, ValueError):
            continue
        if 1 <= n <= station_config.MAX_STATIONS and n not in nos:
            nos.append(n)
    if not nos:
        raise HTTPException(status_code=400, detail="请选择至少一个有效工位（1~10）")
    if len(nos) > 10:
        raise HTTPException(status_code=400, detail="最多同时创建 10 个工位任务")
    if not req.test_type:
        raise HTTPException(status_code=400, detail="缺少接口测试类型 test_type")
    _code = str(req.test_code or "").strip().upper()
    if _code and _code in _forbidden_test_codes():
        raise HTTPException(
            status_code=400,
            detail=f"产测码 {_code} 是正式工单，禁止用于测试；请使用流程验证工单（如 FLOWVAL1）")

    opts = req.test_options or {}
    # 工单平台是测试项的唯一来源：创建任务时重新拉一次工单，
    # 避免使用上一次缓存的 idh_batches.test_options（平台改过配置后
    # 仍会把已删除的项，例如 drive_check，带进新任务）。
    platform_opts = {}
    platform_oem = {}
    order_ready = None
    order_reason = ""
    order_data = {}
    if req.wo_no or req.test_code:
        try:
            from ..services import idh_service
            order = idh_service.fetch_work_order(req.wo_no, req.test_code)
            order_data = order or {}
            order_ready = order.get("ready")
            order_reason = str(order.get("reason") or "").strip()
            platform_opts = order.get("test_options") or {}
            platform_oem = order.get("oem_config") or {}
            if platform_opts:
                logger.info(
                    "接口循环任务测试项按工单平台刷新: %s 项启用",
                    sum(1 for v in platform_opts.values() if v))
        except idh_service.IdhHttpError as e:
            if e.status_code == 410:
                raise HTTPException(status_code=410,
                                    detail=idh_service.ORDER_CANCELLED_MESSAGE)
            if e.status_code == 404:
                raise HTTPException(status_code=404,
                                    detail=idh_service.ORDER_NOT_FOUND_MESSAGE)
            logger.warning("创建接口循环任务时刷新工单测试项失败，使用本地选项: %s", e)
        except Exception as e:
            logger.warning("创建接口循环任务时刷新工单测试项失败，使用本地选项: %s", e)
    if order_ready is False:
        # 返工单未下发 SN 等未就绪状态：拒绝建任务并透出原因
        raise HTTPException(
            status_code=400,
            detail=f"工单未就绪：{order_reason or 'unknown'}")

    order_type = str(order_data.get("order_type") or "production").strip().lower()
    if order_type not in ("production", "rework"):
        order_type = "production"
    identity_policy = str(req.identity_policy or "").strip().lower()
    flash_policy = str(req.flash_policy or "").strip().lower()
    if order_type == "rework":
        # 发布开关（设计文档 11 节）：默认关闭，现场在
        # cfg/rework_config.json 写 {"enabled": true} 后开启。
        if not rework_enabled():
            raise HTTPException(
                status_code=400,
                detail="返工功能未开启（rework.enabled=false）")
        identity_policy = identity_policy or "keep"
        flash_policy = flash_policy or "flash"
        if identity_policy not in ("keep", "reburn"):
            raise HTTPException(status_code=400,
                                detail="返工单 identity_policy 必须为 keep 或 reburn")
        if flash_policy not in ("flash", "no_flash"):
            raise HTTPException(status_code=400,
                                detail="返工单 flash_policy 必须为 flash 或 no_flash")
        if identity_policy == "reburn":
            missing = [i for i in (order_data.get("items") or [])
                       if not str(i.get("new_device_sn") or "").strip()]
            if missing:
                raise HTTPException(
                    status_code=400,
                    detail="reburn 返工单存在缺少 new_device_sn 的条目")
            too_long = [i for i in (order_data.get("items") or [])
                        if len(str(i.get("new_device_sn") or "").strip()
                               .encode("utf-8")) > 17]
            if too_long:
                raise HTTPException(
                    status_code=400,
                    detail="reburn 返工单 new_device_sn 过长：DEVICE_SN 最长 17 字节")
    if platform_opts:
        opts = platform_opts
    elif not opts and (req.wo_no or req.test_code):
        try:
            from ..services import idh_service
            opts = idh_service.get_batch_test_options(req.wo_no or req.test_code)
        except Exception:
            opts = {}
    if order_type == "rework" and not opts:
        # 返工单的 test_items 往往只是可用目录；没有明确勾选时不能默认全量，
        # 也不能建一个 0 项的空任务。要求现场/平台先给出选择。
        raise HTTPException(
            status_code=400,
            detail="返工单没有已勾选的测试项：请先选择测试项再建任务（不会默认跑全量）")

    profile = _profile_for_product(req.product_model, req.profile)
    plan = []
    errors = []
    for no in nos:
        s = stations.get(int(no))
        if not s:
            errors.append({"station_no": no, "error": "工位未配置"})
            continue
        if not s.get("enabled", True):
            errors.append({"station_no": no, "error": "工位已禁用"})
            continue
        plan.append({
            "station_no": s.get("no"),
            "station_ip": s.get("ip"),
            "name": s.get("name") or f"工位{s.get('no')}",
            "test_code": req.test_code,
            "wo_no": req.wo_no,
            "profile": profile,
            "test_type": req.test_type,
            "product_model": req.product_model,
            "test_options": opts if isinstance(opts, dict) else {},
            "oem_config": platform_oem if isinstance(platform_oem, dict) else {},
            "order_type": order_type,
            "identity_policy": identity_policy,
            "flash_policy": flash_policy,
            "max_cycles": req.max_cycles,
            "max_consecutive_failures": req.max_consecutive_failures,
            "sn_same_wait_seconds": req.sn_same_wait_seconds,
            "sn_same_retries": req.sn_same_retries,
            "test_timeout": req.test_timeout,
        })
    if req.dry_run:
        return {"code": 0, "data": {"items": plan, "errors": errors}}

    mgr = get_interface_loop_manager()
    # 同工位已有运行/暂停任务：409，不能静默替换正在跑的测试
    active = {}
    try:
        for t in mgr.list():
            if str(t.get("status")) in ("running", "pausing", "paused"):
                active[str(t.get("station_ip") or "")] = t
    except Exception:
        pass
    for cfg in plan:
        t = active.get(str(cfg.get("station_ip") or ""))
        if t:
            raise HTTPException(
                status_code=409,
                detail=(f"工位 {cfg.get('station_no')} 已被任务 {t.get('id')} 占用"
                        f"（{t.get('status')}），请先停止或等待"))
    items = []
    for cfg in plan:
        try:
            items.append(mgr.create(cfg))
        except ValueError as e:
            errors.append({"station_no": cfg.get("station_no"),
                           "station_ip": cfg.get("station_ip"), "error": str(e)})
    return {"code": 0, "data": {"items": items, "errors": errors}}


@router.get("/tasks")
def list_tasks():
    return {"items": get_interface_loop_manager().list()}


@router.get("/tasks/{task_id}")
def get_task(task_id: str):
    task = get_interface_loop_manager().get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@router.get("/tasks/{task_id}/runs")
def get_runs(task_id: str):
    task = get_interface_loop_manager().get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"items": task.get("runs") or []}


def _log_request_timing(action: str, task_id: str, t0: float,
                        status: str = "") -> None:
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    logger.info("interface_loop api %s task=%s elapsed=%.1fms status=%s",
                action, task_id, elapsed_ms, status or "-")


@router.post("/tasks/{task_id}/start")
def start_task(task_id: str):
    t0 = time.perf_counter()
    try:
        try:
            task = get_interface_loop_manager().start(task_id)
        except ValueError as e:
            # 已完成计划轮次等的启动被拒：409，不能让它先领号/烧板再停
            raise HTTPException(status_code=409, detail=str(e))
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        return {"code": 0, "data": task}
    finally:
        _log_request_timing("start", task_id, t0)


@router.post("/tasks/{task_id}/pause")
def pause_task(task_id: str):
    t0 = time.perf_counter()
    try:
        task = get_interface_loop_manager().pause(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        return {"code": 0, "data": task}
    finally:
        _log_request_timing("pause", task_id, t0)


class ResumeReq(BaseModel):
    # 仅当任务已完成计划轮次、产品确需继续跑时显式提高；必须 > current_cycle
    max_cycles: Optional[int] = None


@router.post("/tasks/{task_id}/resume")
def resume_task(task_id: str, req: Optional[ResumeReq] = None):
    t0 = time.perf_counter()
    try:
        try:
            task = get_interface_loop_manager().resume(
                task_id, max_cycles=(req.max_cycles if req else None))
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e))
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        return {"code": 0, "data": task}
    finally:
        _log_request_timing("resume", task_id, t0)


@router.post("/tasks/{task_id}/stop")
def stop_task(task_id: str):
    t0 = time.perf_counter()
    try:
        task = get_interface_loop_manager().stop(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        return {"code": 0, "data": task}
    finally:
        _log_request_timing("stop", task_id, t0)


class FailureActionReq(BaseModel):
    action: str = "retry"
    max_cycles: Optional[int] = None


@router.post("/tasks/{task_id}/failure-action")
def loop_failure_action(task_id: str, req: FailureActionReq):
    """测试失败后的产品处置：retry=恢复测试（同 SN），defective=不良品。"""
    mgr = get_interface_loop_manager()
    task = mgr.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    action = str(req.action or "").strip().lower()
    if action == "retry":
        try:
            return {"code": 0, "data": mgr.resume(
                task_id, max_cycles=req.max_cycles)}
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e))
    if action != "defective":
        raise HTTPException(status_code=400, detail="action 必须是 retry 或 defective")
    old = mgr._task(task_id)
    if not old:
        raise HTTPException(status_code=404, detail="任务不存在")
    old.mark_defective()
    try:
        opts = old.cfg.get("test_options") or {}
        if isinstance(opts, str):
            import json as _json
            opts = _json.loads(opts or "{}")
        oem = old.cfg.get("oem_config") or {}
        if isinstance(oem, str):
            import json as _json
            oem = _json.loads(oem or "{}")
        cfg = {
            "name": old.cfg.get("name"),
            "station_no": old.cfg.get("station_no"),
            "station_ip": old.cfg.get("station_ip"),
            "test_code": old.cfg.get("test_code"),
            "wo_no": old.cfg.get("wo_no"),
            "profile": old.cfg.get("profile"),
            "test_type": old.cfg.get("test_type"),
            "product_model": old.cfg.get("product_model"),
            "test_options": opts,
            "oem_config": oem,
            "max_cycles": old.cfg.get("max_cycles"),
            "max_consecutive_failures": old.cfg.get("max_consecutive_failures"),
            "sn_same_wait_seconds": old.cfg.get("sn_same_wait_seconds"),
            "sn_same_retries": old.cfg.get("sn_same_retries"),
            "test_timeout": old.cfg.get("test_timeout"),
        }
        new_task = mgr.create(cfg)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"code": 0, "data": new_task}


class ReleaseClaimReq(BaseModel):
    device_sn: str = ""
    reason: str = ""
    operator: str = ""
    confirm: bool = False


@router.post("/tasks/{task_id}/release-claim")
def release_claim(task_id: str, req: ReleaseClaimReq, request: Request):
    """人工确认后强制释放当前 SN 的 claim。

    仅在任务已停止/暂停时允许；必须 confirm=true 并填写原因。用于设备损坏/
    确认空白板等无法自动证明“未烧录”的场景，避免 SN 永久占用。
    """
    mgr = get_interface_loop_manager()
    task = mgr.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    status = str(task.get("status") or "")
    if status not in ("stopped", "paused"):
        raise HTTPException(
            status_code=400,
            detail=f"只有已停止/暂停的任务才能强制释放 SN（当前 {status or '-'}）")
    t = mgr._task(task_id)
    if t is not None and getattr(t, "_thread", None) is not None \
            and t._thread.is_alive():
        raise HTTPException(status_code=400,
                            detail="任务线程仍在运行，请先停止并等待退出")
    if not req.confirm:
        raise HTTPException(status_code=400, detail="必须确认 confirm=true")
    reason = str(req.reason or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="必须填写释放原因")
    ds = str(req.device_sn or task.get("current_device_sn") or "").strip()
    if not ds:
        raise HTTPException(status_code=400, detail="任务没有当前 Device SN")
    code = str(task.get("test_code") or "").strip()

    from ..services import idh_service
    prev = idh_service.get_work_order_sn_claim_status(code, ds, task_id)
    if not prev:
        raise HTTPException(status_code=404,
                            detail=f"SN {ds} 不属于任务 {task_id} 或 claim 不存在")
    released = idh_service.force_release_work_order_sn_claim(code, ds, task_id)

    client = request.client.host if request.client else ""
    _audit_manual_release(client, task, task_id, ds, prev,
                          req.operator, reason)
    return {"code": 0, "data": {
        "task_id": task_id, "device_sn": ds,
        "previous_status": prev, "released": bool(released),
        "reason": reason, "operator": req.operator,
    }}


def _audit_manual_release(client: str, task: dict, task_id: str,
                          device_sn: str, previous: str,
                          operator: str, reason: str) -> None:
    line = (
        f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] "
        f"client={client or '-'} task={task_id} "
        f"station={task.get('station_no') or '-'}/{task.get('station_ip') or '-'} "
        f"sn={device_sn} previous={previous or '-'} "
        f"operator={operator or '-'} reason={reason[:200]!r}\n")
    try:
        Config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        with _release_audit_lock:
            with open(Config.LOG_DIR / "manual_release.log", "a",
                      encoding="utf-8") as f:
                f.write(line)
    except Exception as e:
        logger.warning(f"写人工释放审计日志失败: {e}")


@router.delete("/tasks/{task_id}")
def delete_task(task_id: str):
    r = get_interface_loop_manager().delete(task_id)
    if not r:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"code": 0, "data": r}
