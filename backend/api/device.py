"""设备管理 API"""
import logging
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from typing import List
from ..services.device_manager import DeviceManager
from ..services.resource_pool import ResourcePool

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["devices"])


class ScanRequest(BaseModel):
    ips: List[str]
    # light=True：只做 ping + SSH 端口判活，不做设备类型/芯片/DDR 的 SSH 探测。
    # 静态产线单 IP 自动扫描用，避免每轮多花 10~15s。
    light: bool = False


def get_device_manager() -> DeviceManager:
    return DeviceManager()


def get_resource_pool() -> ResourcePool:
    return ResourcePool()


@router.get("/devices/serials")
def scan_serial_devices(dm: DeviceManager = Depends(get_device_manager)):
    """扫描串口设备"""
    devices = dm.scan_serial_devices()
    return {"devices": devices}


@router.post("/devices/network/scan")
def batch_scan_ips(req: ScanRequest, dm: DeviceManager = Depends(get_device_manager)):
    """批量扫描 IP 地址，检测在线设备"""
    devices = dm.batch_scan_ips(req.ips, light=req.light)
    return {"devices": devices}


@router.get("/devices/network")
def scan_network_devices(dm: DeviceManager = Depends(get_device_manager)):
    """扫描网络设备"""
    devices = dm.scan_network_devices()
    return {"devices": devices}


@router.get("/devices/network/{ip}/info")
def get_device_info(ip: str, dm: DeviceManager = Depends(get_device_manager)):
    """获取设备详细信息"""
    info = dm.get_device_info_via_ssh(ip)
    return {"device": info}


@router.get("/resource-pool/status")
def get_resource_status(rp: ResourcePool = Depends(get_resource_pool)):
    """获取资源池使用状态"""
    return rp.get_usage_status()
