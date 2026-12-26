"""系统版本 / OTA 升级 API"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services import storage_service, update_service

router = APIRouter(prefix="/api/v1/system", tags=["system"])


@router.get("/storage")
def storage_status():
    """磁盘/日志/DB/备份占用与阈值告警（P1-8）。"""
    return storage_service.storage_status()


class UpdateConfigReq(BaseModel):
    manifest_url: Optional[str] = None
    auto_check: Optional[bool] = None
    interval_hours: Optional[float] = None


@router.get("/version")
def version():
    return {"version": update_service.current_version()}


@router.get("/update/config")
def get_update_config():
    return update_service.public_config()


@router.post("/update/config")
def set_update_config(req: UpdateConfigReq):
    try:
        cfg = update_service.update_config(req.model_dump(exclude_none=True))
        return {**cfg, "current_version": update_service.current_version()}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/update/status")
def get_update_status():
    return update_service.status()


@router.post("/update/check")
def check_update():
    try:
        return update_service.check_update(force=True)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/update/start")
def start_update():
    try:
        return update_service.start_update()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))
