"""生产测试流 API（与现有页面隔离，复用号池/接口测试能力）"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services.production import firmware_service
from ..services.production.flow_manager import get_flow_manager, load_config, save_config

router = APIRouter(prefix="/api/v1/production", tags=["production"])


class FlowRequest(BaseModel):
    line: str = "SM13"
    product_type: str = ""
    module_type: str = ""
    dts_type: str = ""
    restore_dts: str = ""      # 测试通过后切回的正式 dts；留空按 oem_rules 的 production_restore_dts
    product: str = ""
    chip: str = "BM1688"
    hw_version: str = "V1"
    sn_id: Optional[int] = None
    mac_id: Optional[int] = None
    device_ip: str = ""
    server_ip: str = ""
    firmware: str = ""
    test_type: str = ""
    profile: str = ""
    test_timeout: int = 3600


@router.get("/config")
def get_config():
    return get_flow_manager().config()


@router.put("/config")
def put_config(payload: dict):
    return save_config(payload)


@router.get("/firmware")
def list_firmware(with_md5: bool = False):
    return firmware_service.list_firmware(load_config(), with_md5=with_md5)


@router.post("/flow")
def start_flow(req: FlowRequest):
    params = req.model_dump()
    if not params.get("server_ip"):
        try:
            from ..services.network_service import get_self_ip
            params["server_ip"] = get_self_ip()
        except Exception:
            params["server_ip"] = ""
    if not params.get("device_ip"):
        raise HTTPException(status_code=400, detail="请填写工位设备 IP（u-boot 会把它设为 ipaddr）")
    if params.get("server_ip") in ("", "127.0.0.1", "localhost"):
        raise HTTPException(status_code=400,
                            detail=f"平台自身 IP 不可用（{params.get('server_ip')}），u-boot 无法拉取文件")
    try:
        flow = get_flow_manager().start(params)
    except RuntimeError as e:      # 已有流程在跑
        raise HTTPException(status_code=409, detail=str(e))
    return {"code": 0, "data": flow}


@router.get("/flows")
def list_flows(limit: int = 20):
    return {"items": get_flow_manager().list(limit)}


@router.get("/flow/{flow_id}")
def get_flow(flow_id: str):
    flow = get_flow_manager().get(flow_id)
    if not flow:
        raise HTTPException(status_code=404, detail="流程不存在")
    return flow


@router.post("/flow/{flow_id}/abort")
def abort_flow(flow_id: str):
    if not get_flow_manager().abort(flow_id):
        raise HTTPException(status_code=404, detail="流程不存在")
    return {"code": 0, "message": "已请求中止"}
