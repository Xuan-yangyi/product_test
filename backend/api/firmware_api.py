"""固件版本管理 API（M1：配置 / 池 / 状态 / 审计日志）

M1 只读 + 配置；apply/clean/import 在后续里程碑实现。
特性开关 `firmware.version_management.enabled` 默认 false：读接口始终可用，
写配置也不拦（否则没法先把版本选好再打开），但后续 apply/clean 会受它控制。
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from ..services import firmware_manager
from ..services import firmware_import

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/firmware", tags=["firmware"])


class FirmwareConfigReq(BaseModel):
    line: str
    flash_enabled: bool = False
    version: str = ""
    verify_work_order_fw: bool = True
    operator: str = ""
    # attested/unknown 包的显式放行（写 attest_override 审计）
    allow_unverified: bool = False
    reason: str = ""


class FeatureReq(BaseModel):
    enabled: bool


def _active_tasks(line: str) -> list[str]:
    """该产品线是否有运行中任务（apply/clean/改配置一律 409）。"""
    found: list[str] = []
    line_l = str(line or "").lower()
    try:
        from ..services.interface_loop import get_interface_loop_manager
        for t in get_interface_loop_manager().list():
            if str(t.get("status")) not in ("running", "pausing", "paused"):
                continue
            tt = str(t.get("test_type") or "").lower()
            if line_l in tt:
                found.append(f"interface_loop:{t.get('id')}")
    except Exception:
        pass
    try:
        from ..services.production.station_loop import get_station_task_manager
        for t in get_station_task_manager().list():
            if str(t.get("status")) not in ("running", "pausing", "paused", "interrupted"):
                continue
            if str(t.get("line") or "").lower() == line_l:
                found.append(f"production_loop:{t.get('id')}")
    except Exception:
        pass
    return found


@router.get("/state")
def get_state(line: str = Query(...)):
    try:
        return firmware_manager.state(line)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/pool")
def get_pool(line: str = Query(...)):
    if not firmware_manager.valid_line(line):
        raise HTTPException(status_code=400, detail=f"产品线非法: {line}")
    return {"line": line, "items": firmware_manager.pool_items(line)}


@router.get("/logs")
def get_logs(limit: int = Query(50, ge=1, le=500)):
    return {"items": firmware_manager.logs(limit)}


@router.get("/feature")
def get_feature():
    return {"enabled": firmware_manager.enabled()}


@router.put("/feature")
def put_feature(req: FeatureReq):
    return {"version_management": firmware_manager.set_enabled(req.enabled)}


@router.put("/config")
def put_config(req: FirmwareConfigReq):
    busy = _active_tasks(req.line)
    if busy:
        raise HTTPException(
            status_code=409,
            detail=f"{req.line} 有运行中任务，暂不能修改固件配置：{', '.join(busy[:3])}")
    try:
        cfg = firmware_manager.save_line_config(
            req.line, req.flash_enabled, req.version,
            req.verify_work_order_fw, req.operator,
            allow_unverified=req.allow_unverified, reason=req.reason,
            operator=req.operator)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"config": cfg}


class ApplyReq(BaseModel):
    line: str
    version: str
    # dry_run=true：解压到 /tmp 校验，不碰 TFTP 根；false：真实 apply
    dry_run: bool = True
    allow_unverified: bool = False
    reason: str = ""
    operator: str = ""


class MountReq(BaseModel):
    device: str


class ImportReq(BaseModel):
    line: str
    device: str
    files: list[str] = []
    reason: str = ""
    operator: str = ""


class RemoteImportReq(BaseModel):
    line: str
    url: str
    reason: str = ""
    operator: str = ""
    # dfss 服务器 id：3（172.26.166.163）优先，0 备用
    force_server: int = 3


class ShareReq(BaseModel):
    version: str
    lines: list[str] = []
    reason: str = ""
    operator: str = ""


class CleanReq(BaseModel):
    line: str
    # 不传时：关烧录的线删除包，开烧录的线保留包
    remove_package: Optional[bool] = None
    operator: str = ""


@router.post("/apply")
def post_apply(req: ApplyReq):
    """固件应用。当前只开放 dry_run=true（M2 第一步）。"""
    if not firmware_manager.enabled():
        raise HTTPException(
            status_code=409,
            detail="固件版本管理未启用（firmware.version_management.enabled=false），"
                   "请先打开开关再 apply")
    busy = _active_tasks(req.line)
    if busy:
        raise HTTPException(
            status_code=409,
            detail=f"{req.line} 有运行中任务，暂不能 apply：{', '.join(busy[:3])}")
    try:
        if req.dry_run:
            data = firmware_manager.dry_run_apply(
                req.line, req.version,
                allow_unverified=req.allow_unverified,
                reason=req.reason, operator=req.operator)
        else:
            data = firmware_manager.apply_version(
                req.line, req.version,
                allow_unverified=req.allow_unverified,
                reason=req.reason, operator=req.operator)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"code": 0, "data": data}


@router.get("/import/devices")
def import_devices():
    try:
        return {"devices": firmware_import.list_devices()}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/import/mount")
def import_mount(req: MountReq):
    try:
        return {"code": 0, "data": firmware_import.mount_device(req.device)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/import/files")
def import_files(device: str = Query(...), path: str = Query("")):
    try:
        return {"device": device, "path": path,
                "items": firmware_import.list_files(device, path)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/import")
def import_start(req: ImportReq):
    if not firmware_manager.enabled():
        raise HTTPException(
            status_code=409,
            detail="固件版本管理未启用（firmware.version_management.enabled=false）")
    busy = _active_tasks(req.line)
    if busy:
        raise HTTPException(
            status_code=409,
            detail=f"{req.line} 有运行中任务，暂不能导入：{', '.join(busy[:3])}")
    try:
        return {"code": 0, "data": firmware_import.import_files(
            req.line, req.device, req.files,
            reason=req.reason, operator=req.operator)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/import/remote")
def import_remote(req: RemoteImportReq):
    if not firmware_manager.enabled():
        raise HTTPException(
            status_code=409,
            detail="固件版本管理未启用（firmware.version_management.enabled=false）")
    busy = _active_tasks(req.line)
    if busy:
        raise HTTPException(
            status_code=409,
            detail=f"{req.line} 有运行中任务，暂不能导入：{', '.join(busy[:3])}")
    try:
        return {"code": 0, "data": firmware_import.import_remote(
            req.line, req.url, reason=req.reason, operator=req.operator,
            force_server=req.force_server)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/import/jobs/{job_id}/cancel")
def import_cancel(job_id: str):
    try:
        return {"code": 0, "data": firmware_import.cancel_job(job_id)}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/import/jobs/{job_id}")
def import_job(job_id: str):
    try:
        return {"code": 0, "data": firmware_import.job_progress(job_id)}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/import/umount")
def import_umount(req: MountReq):
    try:
        return {"code": 0, "data": firmware_import.umount_device(req.device)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/share")
def post_share(req: ShareReq):
    """声明式共享：同一份包声明给多条产品线（幂等，硬链接不复制）。"""
    try:
        data = firmware_manager.share_version(
            req.version, req.lines, reason=req.reason, operator=req.operator)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"code": 0, "data": data}


@router.post("/clean")
def post_clean(req: CleanReq):
    """清理 TFTP 根（幂等）：默认关烧录线删包，开烧录线保留包。"""
    if not firmware_manager.enabled():
        raise HTTPException(
            status_code=409,
            detail="固件版本管理未启用（firmware.version_management.enabled=false）")
    busy = _active_tasks(req.line)
    if busy:
        raise HTTPException(
            status_code=409,
            detail=f"{req.line} 有运行中任务，暂不能 clean：{', '.join(busy[:3])}")
    try:
        data = firmware_manager.clean_version(
            req.line, remove_package=req.remove_package,
            operator=req.operator)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"code": 0, "data": data}


@router.get("/pool/{line}/{version}")
def get_pool_item(line: str, version: str):
    if not firmware_manager.valid_line(line):
        raise HTTPException(status_code=400, detail=f"产品线非法: {line}")
    if not firmware_manager.valid_version(version):
        # 路径穿越/非法字符直接 400，不返回任何文件信息
        raise HTTPException(status_code=400, detail=f"版本名非法: {version}")
    for item in firmware_manager.pool_items(line):
        if item["version"] == version:
            return item
    raise HTTPException(status_code=404, detail="固件版本不存在")
