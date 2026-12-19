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
    device_ip: str = ""          # 系统 IP（SSH/接口测试）
    uboot_ip: str = ""           # u-boot 的 ipaddr（TFTP 网）；留空则同 device_ip
    ethact: str = ""             # u-boot 网卡，如 ethernet@290e0000 / ethernet@290d0000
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
    # 生产测试流是 SM13 专属（前端菜单/路由也只对 SM13 开放），后端再兜一层
    if (params.get("line") or "SM13") != "SM13":
        raise HTTPException(status_code=400, detail="生产测试流程仅支持 SM13")
    if not params.get("uboot_ip"):
        params["uboot_ip"] = params.get("device_ip", "")
    if not params.get("server_ip"):
        try:
            # 按 u-boot 的 ipaddr 选同网口的本机地址：产线用 eth1（192.168.150.x），
            # 用默认路由的 eth0 会 ping 不通，u-boot 也就拉不到文件
            from ..services.network_service import get_ip_for_peer
            params["server_ip"] = get_ip_for_peer(params.get("uboot_ip", ""))
        except Exception:
            params["server_ip"] = ""
    if not params.get("uboot_ip"):
        raise HTTPException(status_code=400, detail="请填写 u-boot IP（TFTP 网）")
    if not params.get("device_ip"):
        raise HTTPException(status_code=400, detail="请填写系统 IP（SSH/接口测试）")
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
