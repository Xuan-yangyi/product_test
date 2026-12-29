"""集群老化 API"""
import logging
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from ..models.schemas import ClusterTestRequest, ClusterDevice
from ..services.cluster_manager import ClusterManager
from ..config import Config
from .dependencies import get_test_manager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["cluster"])

# 全局单例
cluster_manager: ClusterManager = None


def get_cluster_manager() -> ClusterManager:
    global cluster_manager
    if cluster_manager is None:
        cluster_manager = ClusterManager(get_test_manager())
    return cluster_manager


@router.post("/tests/cluster")
async def create_cluster_test(
    req: ClusterTestRequest,
    cm: ClusterManager = Depends(get_cluster_manager),
):
    """创建集群老化测试"""
    try:
        cluster = await cm.create_cluster(
            test_type=req.test_type,
            product_model=req.product_model,
            devices=[d.model_dump() for d in req.devices],
            write_oem=req.write_oem,
            oem_profile=req.oem_profile,
        )
        return cluster
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/tests/cluster/{cluster_id}/start")
async def start_cluster_test(
    cluster_id: str,
    cm: ClusterManager = Depends(get_cluster_manager),
):
    """启动集群老化测试"""
    try:
        await cm.start_cluster(cluster_id)
        return {"cluster_id": cluster_id, "status": "running"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/tests/cluster/{cluster_id}/stop")
async def stop_cluster_test(
    cluster_id: str,
    cm: ClusterManager = Depends(get_cluster_manager),
):
    """停止集群老化测试"""
    try:
        await cm.stop_cluster(cluster_id)
        return {"cluster_id": cluster_id, "status": "stopped"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/tests/cluster/{cluster_id}/resume")
async def resume_cluster_test(
    cluster_id: str,
    cm: ClusterManager = Depends(get_cluster_manager),
):
    """恢复中断的集群测试（重新连接 SSH 并启动监控）"""
    try:
        await cm.resume_cluster(cluster_id)
        return {"cluster_id": cluster_id, "status": "running"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/tests/cluster/{cluster_id}")
async def delete_cluster_test(
    cluster_id: str,
    cm: ClusterManager = Depends(get_cluster_manager),
):
    """删除集群测试"""
    try:
        await cm.delete_cluster(cluster_id)
        return {"cluster_id": cluster_id, "status": "deleted"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


class ReageRequest(BaseModel):
    device_ips: list[str] = []


@router.post("/tests/cluster/{cluster_id}/reage")
async def reage_cluster(
    cluster_id: str,
    req: ReageRequest = None,
    cm: ClusterManager = Depends(get_cluster_manager),
):
    """按原集群参数重新创建一个老化任务（completed/failed/stopped）。"""
    try:
        cluster = await cm.reage_cluster(
            cluster_id, (req.device_ips if req else []) or [])
        return cluster
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/tests/cluster/{cluster_id}")
async def get_cluster(
    cluster_id: str,
    cm: ClusterManager = Depends(get_cluster_manager),
):
    """获取集群状态"""
    try:
        return cm.get_cluster_status(cluster_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/tests/cluster")
async def list_clusters(
    cm: ClusterManager = Depends(get_cluster_manager),
):
    """获取所有集群列表"""
    return {"clusters": cm.get_all_clusters()}


@router.get("/tests/{test_id}/temperature")
def get_temperature_data(test_id: str):
    """获取温度数据（从 aging log 解析）

    同步文件解析，用 def 交给 FastAPI 线程池，不阻塞事件循环。
    """
    from ..services.log_parser import parse_temperature
    return parse_temperature(test_id, Config.LOG_DIR)


@router.get("/tests/{test_id}/metrics")
def get_metrics_data(test_id: str,
                     from_: str = Query("", alias="from"),
                     to: str = Query("", description="截止时间 ISO/epoch"),
                     step: Optional[float] = Query(
                         None, description="降采样步长(秒)；默认最多 1000 点")):
    """获取老化多指标采样数据（log/aging_metrics_<id>.jsonl 解析）。

    返回 data + summary + count；保留旧 /temperature 兼容。
    """
    from ..services.aging_metrics import query_metrics
    return query_metrics(test_id, Config.LOG_DIR,
                         from_=from_, to=to, step=step)


@router.get("/tests/{test_id}/loop-timing")
async def get_loop_timing(test_id: str):
    """获取每轮时间分布（含运行中状态和重启检测）"""
    from ..services.log_parser import parse_loop_timing
    return parse_loop_timing(test_id, Config.LOG_DIR)


MODULE_NAMES = ["cpu", "dpu", "jpu", "tpu", "vpss_convertto", "vpss_csc", "vpu_dec", "vpu_enc"]

# SE13/cv84x6 老化包的模块日志落在 results/0/<case>.log，而不是 SE9 的
# /data/soc_aging/result/aging_<module>.log。
CV84X6_MODULE_LOGS = {
    "cpu": "cpu/stress-ng.log",
    "tpu": "tpu/bmrt_test.log",
    "vpu_dec": "vpu/bm_test.log",
    "vpu_enc": "vpu/bmvpuenc.log",
    "jpu": "jpu/jpumulti.log",
    "vpss_convertto": "vpss/test_vpss_convert_to_thread.log",
    "vpss_csc": "vpss/test_vpss_random_thread.log",
}


def _is_cv84x6_task(task: dict) -> bool:
    params = task.get("params") or {}
    text = " ".join(str(x or "") for x in (
        task.get("product_model"), task.get("test_type"),
        params.get("chip_model"), params.get("product"),
    )).lower()
    return "cv84x6" in text or "se13" in text or "sm13" in text


def _module_log_path(module: str, chip: str = "") -> str:
    if str(chip).lower() == "cv84x6":
        rel = CV84X6_MODULE_LOGS.get(module)
        if not rel:
            return ""
        return f"/data/cv84x6_soc_aging/results/0/{rel}"
    return f"/data/soc_aging/result/aging_{module}.log"


# 同步 SSH 调用放线程池执行，避免阻塞事件循环
def _fetch_module_log(device_ip: str, module: str, tail: int,
                      chip: str = "") -> dict:
    from ..engine.ssh_client import SSHClient

    remote_path = _module_log_path(module, chip)
    if not remote_path:
        return {"lines": [], "module": module, "count": 0,
                "message": f"{chip or '当前芯片'} 没有模块 {module} 的日志映射"}

    ssh = SSHClient()
    try:
        if not ssh.connect(device_ip, user="linaro", password="linaro", timeout=10):
            return {"lines": [], "message": f"SSH 连接设备 {device_ip} 失败"}

        stdout, stderr, code = ssh.exec_cmd(
            f"tail -n {tail} {remote_path} 2>/dev/null || true",
            timeout=15, sudo=True, sudo_password="linaro"
        )

        if stdout.strip():
            lines = [l.rstrip() for l in stdout.splitlines() if l.strip()]
        else:
            lines = []

        return {"lines": lines, "module": module, "count": len(lines),
                "path": remote_path,
                "message": None if lines else "日志文件为空或不存在"}
    finally:
        ssh.close()


@router.get("/tests/{test_id}/module-log/{module}")
def get_module_log(test_id: str, module: str,
                   tail: int = Query(200, ge=1, le=2000)):
    """读取 SE9 设备上的模块老化日志

    从 /data/soc_aging/result/aging_{module}.log 读取最后 tail 行
    """
    # 获取测试的 device_ip
    tm = get_test_manager()
    task = tm.get_test(test_id)
    if not task:
        return {"lines": [], "message": f"测试任务不存在: {test_id}"}

    device_ip = task.get("device_ip")
    if not device_ip:
        return {"lines": [], "message": "测试未关联设备 IP"}

    if module not in MODULE_NAMES:
        return {"lines": [], "message": f"未知模块: {module}，可用: {MODULE_NAMES}"}

    chip = "cv84x6" if _is_cv84x6_task(task) else ""
    if chip == "cv84x6" and module not in CV84X6_MODULE_LOGS:
        return {"lines": [], "module": module, "count": 0,
                "message": f"cv84x6 没有模块 {module} 的日志"}
    return _fetch_module_log(device_ip, module, tail, chip)