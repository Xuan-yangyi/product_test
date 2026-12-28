"""测试执行 API"""
import asyncio
from fastapi import APIRouter, Depends, HTTPException, Query
from ..config import Config
from ..services.test_manager import TestManager
from ..models.schemas import (
    TestRunRequest, TestRunResponse, TestInfo,
    InteractionResponse, InteractionRequest,
)
from .dependencies import get_test_manager

router = APIRouter(prefix="/api/v1", tags=["tests"])


# 已知测试类型：配置里未启用的 aging/mac 类型也要允许（集群老化/SN 校验会用）
KNOWN_TEST_TYPES = {
    "se9_interface_test", "se9_aging_test", "se9_mac_check", "se12_mac_check",
    "evb_interface_test", "evb_aging_test", "se10_interface_test",
    "se13_interface_test", "se13_aging_test", "se13_aging",
    "sm13_interface_test", "sm13_aging_test",
}


def _validate_create_request(req: TestRunRequest) -> None:
    """E-07：创建层参数校验，避免脏 pending 任务。"""
    tt = (req.test_type or "").strip().lower()
    if tt not in KNOWN_TEST_TYPES:
        raise HTTPException(status_code=400, detail=f"未知测试类型: {req.test_type}")
    if ("interface" in tt or "aging" in tt):
        if not str(req.device_ip or "").strip():
            raise HTTPException(status_code=400,
                                detail=f"{req.test_type} 必须填写 device_ip")
    else:
        if not (str(req.device_ip or "").strip()
                or str(req.serial_port or "").strip()):
            raise HTTPException(status_code=400,
                                detail=f"{req.test_type} 必须填写 device_ip 或 serial_port")
    profile = str((req.params or {}).get("profile")
                  or (req.params or {}).get("oem_profile") or "").strip()
    if profile:
        if not (Config.CFG_DIR / "profiles" / profile).is_dir():
            raise HTTPException(status_code=400,
                                detail=f"profile 不存在: {profile}")


@router.post("/tests", response_model=TestRunResponse)
async def create_test(req: TestRunRequest, tm: TestManager = Depends(get_test_manager)):
    """创建测试任务"""
    # 防止接口页/旧客户端把 SE13/SM13 测试类型和产品型号交错使用：
    # 一旦 test_type 带产品前缀，就必须与 product_model 匹配。
    _tt = (req.test_type or "").lower()
    _pm = (req.product_model or "").upper()
    for _line in ("se13", "sm13"):
        if _tt.startswith(_line) and _pm and _line.upper() not in _pm:
            raise HTTPException(
                status_code=400,
                detail=f"测试类型 {req.test_type} 与产品型号 {req.product_model} 不匹配",
            )
    _profile = str((req.params or {}).get("profile") or
                   (req.params or {}).get("oem_profile") or "").upper()
    if _profile:
        if _tt.startswith("sm13") and "SE13" in _profile:
            raise HTTPException(status_code=400,
                                detail="SM13 测试不能使用 SE13 profile")
        if _tt.startswith("se13") and "SM13" in _profile:
            raise HTTPException(status_code=400,
                                detail="SE13 测试不能使用 SM13 profile")
    # E-07：跨线校验之后再做 test_type/device_ip/profile 存在性校验
    _validate_create_request(req)
    try:
        task = await tm.create_test(
            test_type=req.test_type,
            product_model=req.product_model,
            serial_port=req.serial_port,
            device_ip=req.device_ip,
            device_count=req.device_count,
            params=req.params,
        )
    except ValueError as e:
        # 同一设备已有 pending/running/paused 测试时返回 409，避免并发抢设备
        raise HTTPException(status_code=409, detail=str(e))
    return TestRunResponse(
        test_id=task["test_id"],
        status=task["status"],
        created_at=task["created_at"],
    )


@router.get("/tests/interactions/pending")
async def list_pending_interactions(tm: TestManager = Depends(get_test_manager)):
    """列出待人工确认的交互请求（接口测试人工检查项）"""
    return {"interactions": tm.get_pending_interactions()}


@router.post("/tests/{test_id}/start")
async def start_test(test_id: str, tm: TestManager = Depends(get_test_manager)):
    """启动测试"""
    # E-03：串口不存在/被占用时直接 409 精确报错，不进入执行器、不持锁。
    _pending = tm.get_test(test_id) or {}
    _serial = str(_pending.get("serial_port") or "").strip()
    if _serial:
        _ser_err = tm.resource_pool.serial_port_error(_serial)
        if _ser_err:
            # E-03/E-02：串口校验失败也必须把任务标记失败并释放租约；
            # 否则 409 后任务停在 pending、station 租约被占住。
            try:
                tm.fail_start(test_id, _ser_err)
            except Exception:
                pass
            raise HTTPException(status_code=409, detail=_ser_err)
    try:
        await tm.start_test(test_id)
        return {"test_id": test_id, "status": "running"}
    except ValueError as e:
        # E-02：启动失败（如 SSH 不可达）不能留 pending + 占租约；
        # 重复启动/任务不存在除外。统一 409，不抛 500。
        msg = str(e)
        if "测试已在运行" not in msg and "任务不存在" not in msg:
            try:
                tm.fail_start(test_id, msg)
            except Exception:
                pass
        raise HTTPException(status_code=409, detail=msg)


@router.post("/tests/{test_id}/stop")
async def stop_test(test_id: str, reason: str = Query("", description="停止原因，如 timeout"),
                    tm: TestManager = Depends(get_test_manager)):
    """停止测试（已终态任务 no-op，返回现状状态，不改写结果）"""
    await tm.stop_test(test_id, reason=reason)
    detail = tm.get_test(test_id) or {}
    return {"test_id": test_id,
            "status": str(detail.get("status") or "stopped")}


@router.post("/tests/{test_id}/pause")
async def pause_test(test_id: str, tm: TestManager = Depends(get_test_manager)):
    """暂停测试"""
    await tm.pause_test(test_id)
    return {"test_id": test_id, "status": "paused"}


@router.post("/tests/{test_id}/resume")
async def resume_test(test_id: str, tm: TestManager = Depends(get_test_manager)):
    """恢复测试"""
    await tm.resume_test(test_id)
    return {"test_id": test_id, "status": "running"}


@router.post("/tests/{test_id}/interact")
async def resolve_interaction(test_id: str, resp: InteractionResponse,
                              tm: TestManager = Depends(get_test_manager)):
    """响应交互请求"""
    await tm.resolve_interaction(test_id, resp.dict())
    return {"status": "ok"}


@router.get("/tests/{test_id}", response_model=TestInfo)
async def get_test(test_id: str, tm: TestManager = Depends(get_test_manager)):
    """获取测试详情"""
    task = tm.get_test(test_id)
    if not task:
        raise HTTPException(status_code=404, detail="测试任务不存在")
    return tm._clean_task(task)


@router.get("/tests")
async def list_tests(tm: TestManager = Depends(get_test_manager)):
    """获取所有测试任务"""
    return {"tests": tm.get_all_tests()}


@router.get("/tests/{test_id}/logs")
async def get_test_logs(test_id: str, after_seq: int = 0, limit: int = 500,
                        tm: TestManager = Depends(get_test_manager)):
    """增量拉取测试实时日志（Qt 控制台/网页轮询用）

    WebSocket 只推给已连接的客户端；轮询端用 after_seq 续传，不会重复。
    """
    entries, latest = tm.get_logs(test_id, after_seq=after_seq, limit=limit)
    return {"seq": latest, "logs": entries}


@router.get("/tests/{test_id}/loop-timing")
async def get_loop_timing(test_id: str):
    """获取老化测试每轮耗时数据"""
    from ..services.log_parser import parse_loop_timing
    from ..config import Config
    return parse_loop_timing(test_id, Config.LOG_DIR)
