"""设备管理 API"""
import logging
import threading
import time
from collections import OrderedDict
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from typing import List
from ..config import Config
from ..services.device_manager import DeviceManager
from ..services.resource_pool import ResourcePool

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["devices"])

# 最近扫描到的在线设备（供“SSH 执行命令”的允许列表使用；扫描是显式动作）
_SCAN_CACHE_TTL = 600.0
_scanned_online: dict[str, float] = {}
_scan_lock = threading.Lock()

# 远程执行限制：命令长度、超时、并发、同 IP 串行 + 最小间隔
EXEC_MAX_COMMAND = 512
EXEC_MAX_TIMEOUT = 60
EXEC_MAX_CONCURRENCY = 4
EXEC_MIN_INTERVAL = 0.5
_exec_sem = threading.Semaphore(EXEC_MAX_CONCURRENCY)
_exec_ip_locks: dict[str, threading.Lock] = {}
_exec_last: dict[str, float] = {}
_exec_lock = threading.Lock()
_exec_audit_lock = threading.Lock()


def _remember_scanned(ips: list[str]) -> None:
    now = time.time()
    with _scan_lock:
        for ip in ips:
            ip = str(ip or "").strip()
            if ip:
                _scanned_online[ip] = now
        # 清理过期项
        for ip, ts in list(_scanned_online.items()):
            if now - ts > _SCAN_CACHE_TTL:
                _scanned_online.pop(ip, None)


def _exec_allowed_ips() -> set[str]:
    """SSH 命令执行允许的 IP：老化集群节点 + 已配置工位 + 最近扫描到的在线设备。"""
    ips: set[str] = set()
    try:
        from .cluster_api import get_cluster_manager
        cm = get_cluster_manager()
        for cid, cluster in getattr(cm, "_clusters", {}).items():
            for sub in cluster.get("sub_tests") or []:
                ip = str(sub.get("device_ip") or "").strip()
                if ip:
                    ips.add(ip)
    except Exception as e:
        logger.warning(f"获取老化集群节点失败（忽略）: {e}")
    try:
        from ..services.production import station_config
        for st in station_config.load().get("stations") or []:
            ip = str(st.get("ip") or "").strip()
            if ip:
                ips.add(ip)
    except Exception as e:
        logger.warning(f"获取工位配置失败（忽略）: {e}")
    now = time.time()
    with _scan_lock:
        for ip, ts in _scanned_online.items():
            if now - ts <= _SCAN_CACHE_TTL:
                ips.add(ip)
    return ips


def _audit_exec(client_ip: str, target_ip: str, command: str,
                exit_code: int, duration_ms: int) -> None:
    line = (f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] "
            f"client={client_ip or '-'} target={target_ip} "
            f"exit={exit_code} duration={duration_ms}ms "
            f"cmd={command[:200]!r}\n")
    try:
        Config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        with _exec_audit_lock:
            with open(Config.LOG_DIR / "remote_exec.log", "a", encoding="utf-8") as f:
                f.write(line)
    except Exception as e:
        logger.warning(f"写远程执行审计日志失败: {e}")


class ExecRequest(BaseModel):
    command: str
    timeout: int = 30


@router.post("/devices/{ip}/exec")
def exec_on_device(ip: str, req: ExecRequest, request: Request):
    """在指定设备上以 linaro/linaro 执行一条命令（老化节点 SSH 控制台）。"""
    ip = (ip or "").strip()
    command = (req.command or "").strip()
    if not ip:
        raise HTTPException(status_code=400, detail="IP 不能为空")
    if not command:
        raise HTTPException(status_code=400, detail="命令不能为空")
    if len(command) > EXEC_MAX_COMMAND:
        raise HTTPException(status_code=400,
                            detail=f"命令过长（上限 {EXEC_MAX_COMMAND} 字符）")
    timeout = max(1, min(int(req.timeout or 30), EXEC_MAX_TIMEOUT))
    allowed = _exec_allowed_ips()
    if ip not in allowed:
        raise HTTPException(
            status_code=403,
            detail=f"{ip} 不在允许列表（老化集群节点/已配置工位/最近扫描到的在线设备）")

    with _exec_lock:
        ip_lock = _exec_ip_locks.setdefault(ip, threading.Lock())
        last = _exec_last.get(ip, 0.0)
    if time.time() - last < EXEC_MIN_INTERVAL:
        raise HTTPException(status_code=429, detail="操作过于频繁，请稍后再试")
    if not ip_lock.acquire(blocking=False):
        raise HTTPException(status_code=429, detail=f"{ip} 已有命令在执行，请等待完成")
    acquired_sem = False
    started = time.time()
    exit_code = -1
    stdout = stderr = ""
    try:
        if not _exec_sem.acquire(blocking=False):
            raise HTTPException(status_code=429, detail="平台并发执行已达上限，请稍后再试")
        acquired_sem = True
        from ..engine.ssh_client import SSHClient
        ssh = SSHClient()
        try:
            if not ssh.connect(ip, user="linaro", password="linaro",
                               timeout=min(timeout, 10)):
                raise HTTPException(status_code=502, detail=f"SSH 连接 {ip} 失败")
            stdout, stderr, exit_code = ssh.exec_cmd(command, timeout=timeout)
        finally:
            try:
                ssh.close()
            except Exception:
                pass
        duration_ms = int((time.time() - started) * 1000)
        _audit_exec(request.client.host if request.client else "", ip,
                    command, exit_code, duration_ms)
        # 输出截断，避免超大输出把页面拖死
        limit = 64 * 1024
        return {"stdout": stdout[-limit:], "stderr": stderr[-limit:],
                "exit_code": exit_code, "duration_ms": duration_ms,
                "truncated": len(stdout) > limit or len(stderr) > limit}
    except HTTPException:
        raise
    except Exception as e:
        duration_ms = int((time.time() - started) * 1000)
        _audit_exec(request.client.host if request.client else "", ip,
                    command, -1, duration_ms)
        raise HTTPException(status_code=500, detail=f"执行失败: {e}")
    finally:
        with _exec_lock:
            _exec_last[ip] = time.time()
        if acquired_sem:
            _exec_sem.release()
        ip_lock.release()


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
    _remember_scanned([d.get("ip") for d in devices])
    return {"devices": devices}


@router.get("/devices/network")
def scan_network_devices(dm: DeviceManager = Depends(get_device_manager)):
    """扫描网络设备"""
    devices = dm.scan_network_devices()
    _remember_scanned([d.get("ip") for d in devices])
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
