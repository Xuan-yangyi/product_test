"""生产测试流 API（与现有页面隔离，复用号池/接口测试能力）"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services.production import firmware_service
from ..services.production.flow_manager import get_flow_manager, load_config, save_config
from ..services.production.station_loop import get_station_task_manager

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


class LoopRequest(FlowRequest):
    name: str = ""
    max_cycles: int = 0                 # 0 = 不限，直到手动停止/号池耗尽/连续失败停机
    max_consecutive_failures: int = 3
    wait_down_timeout: int = 600        # 等操作员断电的秒数


@router.get("/config")
def get_config():
    return get_flow_manager().config()


@router.put("/config")
def put_config(payload: dict):
    return save_config(payload)


@router.get("/firmware")
def list_firmware(with_md5: bool = False):
    return firmware_service.list_firmware(load_config(), with_md5=with_md5)


@router.get("/firmware/file/{filename}")
def download_firmware_file(filename: str):
    """下载 TFTP 根目录下的固件文件（如 fip_new.bin）。"""
    from pathlib import Path
    from fastapi.responses import FileResponse

    # 只允许纯文件名，避免 ../ 路径穿越
    if not filename or Path(filename).name != filename:
        raise HTTPException(status_code=400, detail="文件名非法")
    cfg = load_config()
    root = Path(cfg.get("tftp", {}).get("root") or
                firmware_service.firmware_dir(cfg)).resolve()
    path = (root / filename).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        raise HTTPException(status_code=400, detail="文件路径越界")
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"文件不存在: {filename}")
    return FileResponse(str(path), filename=filename,
                        media_type="application/octet-stream")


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


# --------------------------------------------------------------------------
# 多工位循环产测任务
# --------------------------------------------------------------------------
def _loop_params(req: LoopRequest) -> dict:
    params = req.model_dump()
    if (params.get("line") or "SM13") != "SM13":
        raise HTTPException(status_code=400, detail="生产测试流程仅支持 SM13")
    if not params.get("server_ip"):
        try:
            from ..services.network_service import get_ip_for_peer
            params["server_ip"] = get_ip_for_peer(params.get("device_ip", ""))
        except Exception:
            params["server_ip"] = ""
    if not params.get("device_ip"):
        raise HTTPException(status_code=400, detail="请填写工位设备 IP（u-boot 会把它设为 ipaddr）")
    if params.get("server_ip") in ("", "127.0.0.1", "localhost"):
        raise HTTPException(status_code=400,
                            detail=f"平台自身 IP 不可用（{params.get('server_ip')}），u-boot 无法拉取文件")
    params["station_ip"] = params.get("device_ip")
    # 循环任务自动取号，忽略前端选中的 SN/MAC
    params.pop("sn_id", None)
    params.pop("mac_id", None)
    return params


@router.post("/loop/tasks")
def create_loop_task(req: LoopRequest):
    params = _loop_params(req)
    try:
        task = get_station_task_manager().create(params)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"code": 0, "data": task}


@router.get("/loop/tasks")
def list_loop_tasks():
    return {"items": get_station_task_manager().list()}


@router.get("/loop/tasks/{task_id}")
def get_loop_task(task_id: str):
    task = get_station_task_manager().get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@router.get("/loop/tasks/{task_id}/runs")
def get_loop_task_runs(task_id: str, page: int = 1, page_size: int = 50):
    if not get_station_task_manager().get(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    return get_station_task_manager().runs(task_id, page, page_size)


@router.post("/loop/tasks/{task_id}/pause")
def pause_loop_task(task_id: str):
    task = get_station_task_manager().pause(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"code": 0, "data": task}


@router.post("/loop/tasks/{task_id}/resume")
def resume_loop_task(task_id: str):
    task = get_station_task_manager().resume(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"code": 0, "data": task}


@router.post("/loop/tasks/{task_id}/cancel")
def cancel_loop_task(task_id: str):
    task = get_station_task_manager().cancel(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"code": 0, "data": task}


# 兼容旧的单循环接口
@router.post("/loop/start")
def start_loop(req: LoopRequest):
    params = _loop_params(req)
    mgr = get_station_task_manager()
    for t in mgr.list():
        if t.get("station_ip") == params["station_ip"] and t.get("status") in (
                "running", "pausing", "paused", "interrupted"):
            return {"code": 0, "data": t}
    try:
        return {"code": 0, "data": mgr.create(params)}
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/loop/stop")
def stop_loop():
    mgr = get_station_task_manager()
    stopped = []
    for t in mgr.list():
        if t.get("status") in ("running", "pausing", "paused", "interrupted"):
            r = mgr.cancel(t["id"])
            if r:
                stopped.append(r)
    return {"code": 0, "data": {"stopped": stopped}}


@router.get("/loop/status")
def loop_status():
    return {"tasks": get_station_task_manager().list()}
