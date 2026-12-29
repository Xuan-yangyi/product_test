"""生产测试流 API（与现有页面隔离，复用号池/接口测试能力）"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services.production import firmware_service, station_config
from ..services.production.flow_manager import (
    apply_dts_line_inference, expected_tftp_files, get_flow_manager,
    load_config, save_config,
)
from ..services.production.station_loop import get_station_task_manager
from ..services import station_lease

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/production", tags=["production"])


class FlowRequest(BaseModel):
    line: str = "SM13"
    product_type: str = ""
    module_type: str = ""
    dts_type: str = ""
    restore_dts: str = ""      # 测试通过后切回的正式 dts；留空按 oem_rules 的 production_restore_dts
    product: str = ""
    chip: str = "BM1688"
    hw_version: str = "V1.0"
    sn_id: Optional[int] = None
    mac_id: Optional[int] = None
    device_ip: str = ""          # 系统 IP（SSH/接口测试）
    uboot_ip: str = ""           # u-boot 的 ipaddr（TFTP 网）；留空则同 device_ip
    ethact: str = ""             # u-boot 网卡，如 ethernet@290e0000 / ethernet@290d0000
    server_ip: str = ""
    firmware: str = ""
    tftp_root: str = ""          # 任务级 TFTP root；留空用 tftp.root/固件包目录
    station_no: str = ""         # 工位号（语音提示用）；留空按设备 IP 末段推断
    test_type: str = ""
    profile: str = ""
    test_timeout: int = 3600
    test_options: dict = {}      # 任务级测试选项（产测码接口下发）
    wo_no: str = ""              # IDH 工单号
    wo_id: str = ""              # IDH 工单 ID
    test_code: str = ""          # IDH 产测码
    idh_task_no: str = ""        # IDH 产测任务号
    idh_task_id: str = ""        # IDH 产测任务 ID


class LoopRequest(FlowRequest):
    name: str = ""
    max_cycles: int = 0                 # 0 = 不限，直到手动停止/号池耗尽/连续失败停机
    max_consecutive_failures: int = 3
    wait_down_timeout: int = 600        # 等操作员断电的秒数


class StationsReq(BaseModel):
    stations: list[dict] = []


class BatchTasksRequest(BaseModel):
    """按工位号批量创建循环任务（工位 IP 来自 station_config.json）。"""
    station_nos: list[int] = []
    line: str = "SM13"
    product_type: str = "0x16"
    module_type: str = "S64-N3-83-10"
    dts_type: str = "cv84x6_sm13v1_32G"
    restore_dts: str = "cv84x6_sm13v1_32G"
    product: str = "SM13"
    chip: str = "CV84X6"
    hw_version: str = "V1.0"
    firmware: str = ""
    tftp_root: str = ""
    test_type: str = ""
    profile: str = ""
    test_timeout: int = 3600
    max_cycles: int = 0
    max_consecutive_failures: int = 3
    wait_down_timeout: int = 600
    wo_no: str = ""
    wo_id: str = ""
    test_code: str = ""
    idh_task_no: str = ""
    idh_task_id: str = ""
    test_options: dict = {}
    # 返工策略字段：生产循环不支持返工（P1 只做接口循环），显式接住后拒绝，
    # 避免 Pydantic 静默丢弃后按生产逻辑顺序领号（危险）。
    order_type: str = ""
    identity_policy: str = ""
    flash_policy: str = ""
    dry_run: bool = False        # 只解析工位/IP/参数，不真正建任务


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
    params = apply_dts_line_inference(req.model_dump())
    # 生产测试流支持 SM13 / SE13；其它产品线仍拒绝
    if (params.get("line") or "SM13") not in ("SM13", "SE13"):
        raise HTTPException(status_code=400, detail="生产测试流程仅支持 SM13 / SE13")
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
    params = apply_dts_line_inference(req.model_dump())
    if (params.get("line") or "SM13") not in ("SM13", "SE13"):
        raise HTTPException(status_code=400, detail="生产测试流程仅支持 SM13 / SE13")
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


@router.post("/loop/tasks/{task_id}/confirm-board-swap")
def confirm_loop_board_swap(task_id: str):
    """人工兜底：确认已换板/继续下一台（只放行一次，不默认跳过换板校验）。"""
    task = get_station_task_manager().confirm_board_swap(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"code": 0, "data": task}


@router.post("/loop/tasks/{task_id}/cancel")
def cancel_loop_task(task_id: str):
    task = get_station_task_manager().cancel(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"code": 0, "data": task}


@router.delete("/loop/tasks/{task_id}")
def delete_loop_task(task_id: str):
    """删除工位任务并清空数据；本轮 SN/MAC 还回号池。"""
    task = get_station_task_manager().delete(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"code": 0, "data": task}


class FailureActionReq(BaseModel):
    action: str = "retry"


@router.post("/loop/tasks/{task_id}/failure-action")
def loop_failure_action(task_id: str, req: FailureActionReq):
    """测试失败后的产品处置：retry=恢复测试（同 SN/MAC），defective=不良品。"""
    mgr = get_station_task_manager()
    task = mgr.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    action = str(req.action or "").strip().lower()
    if action == "retry":
        return {"code": 0, "data": mgr.resume(task_id)}
    if action != "defective":
        raise HTTPException(status_code=400, detail="action 必须是 retry 或 defective")
    # 标记不良：当前 SN/MAC 不再分配，然后用同工位配置取下一组号继续
    mgr.mark_defective(task_id)
    params = {k: v for k, v in task.items() if k in {
        "name", "station_ip", "line", "server_ip", "firmware", "tftp_root",
        "station_no", "test_options", "wo_no", "wo_id", "test_code",
        "idh_task_no", "idh_task_id", "profile", "product_type", "module_type",
        "product", "chip", "hw_version", "test_timeout", "dts_type",
        "restore_dts", "test_type", "max_cycles", "max_consecutive_failures",
        "wait_down_timeout",
    }}
    if isinstance(params.get("test_options"), str):
        import json as _json
        try:
            params["test_options"] = _json.loads(params["test_options"] or "{}")
        except Exception:
            params["test_options"] = {}
    try:
        new_task = mgr.create(params)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"code": 0, "data": new_task}


# 兼容旧的单循环接口
@router.post("/loop/start")
def start_loop(req: LoopRequest):
    params = _loop_params(req)
    mgr = get_station_task_manager()
    for t in mgr.list():
        if t.get("station_ip") == params["station_ip"] and t.get("status") in (
                "running", "pausing", "paused", "interrupted"):
            raise HTTPException(
                status_code=409,
                detail=(f"工位 {params['station_ip']} 已有任务 "
                        f"{t.get('id')}（{t.get('status')}），请先停止或使用该任务"))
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


@router.get("/tftp/status")
def tftp_status():
    """TFTP 传输状态，并把对端 IP 映射到工位号/任务。

    u-boot 的 TFTP 请求里带客户端 IP（peer），内置服务逐传输记录；
    这里用工位固定 IP 和运行中流程的 uboot_ip 做匹配。
    """
    from ..services.production.tftp_server import get_tftp_server
    st = get_tftp_server().status()

    ip_map: dict[str, dict] = {}
    for s in station_config.load().get("stations") or []:
        ip = str(s.get("ip") or "").strip()
        if ip:
            ip_map[ip] = {"station_no": s.get("no"), "station_name": s.get("name") or f"工位{s.get('no')}"}
    tasks = get_station_task_manager().list()
    for t in tasks:
        if t.get("status") not in ("running", "pausing", "paused", "interrupted"):
            continue
        info = {"station_no": t.get("station_no"), "station_name": t.get("name"),
                "task_id": t.get("id"), "wo_no": t.get("wo_no") or "",
                "test_code": t.get("test_code") or ""}
        for k in ("station_ip", "device_ip"):
            ip = str(t.get(k) or "").strip()
            if ip:
                ip_map[ip] = {**ip_map.get(ip, {}), **info}
    flows = []
    try:
        flows = get_flow_manager().list(50)
        for f in flows:
            if f.get("status") != "running":
                continue
            p = f.get("params") or {}
            key_ip = str(p.get("uboot_ip") or p.get("device_ip") or "").strip()
            dev_ip = str(p.get("device_ip") or f.get("station_id") or "").strip()
            info = ip_map.get(dev_ip) or {}
            if key_ip:
                ip_map[key_ip] = {**ip_map.get(key_ip, {}), **info}
    except Exception:
        pass

    # 本轮 TFTP 预期文件清单（从 u-boot .cmd 解析），按文件完成数计算进度。
    # 多工单可能使用不同固件包，必须按工位/流程各自的清单计算，不能拿
    # 第一条流程的清单套到所有工位。
    expected_by_ip: dict[str, set[str]] = {}
    total_by_ip: dict[str, int] = {}
    fallback_expected: list[str] = []
    for f in flows:
        if f.get("status") != "running":
            continue
        ex = [str(x) for x in (f.get("tftp_expected") or [])]
        if not ex:
            continue
        base = {Path(x).name for x in ex if not Path(x).name.startswith("oem_")}
        total = len(base) + 1
        p = f.get("params") or {}
        for ip in (str(p.get("uboot_ip") or "").strip(),
                   str(p.get("device_ip") or "").strip(),
                   str(f.get("station_id") or "").strip()):
            if ip:
                expected_by_ip[ip] = base
                total_by_ip[ip] = total
        if not fallback_expected:
            fallback_expected = ex
    if not fallback_expected:
        try:
            fallback_expected = expected_tftp_files(st.get("root") or "")
        except Exception:
            fallback_expected = []
    base_default = {Path(x).name for x in fallback_expected
                    if not Path(x).name.startswith("oem_")}
    total_default = len(base_default) + 1 if fallback_expected else 0
    completed_map = st.get("completed") or {}

    transfers = []
    for x in st.get("transfers") or []:
        peer = str(x.get("peer") or "")
        peer_ip = peer.rsplit(":", 1)[0] if ":" in peer else peer
        size = int(x.get("size") or 0)
        sent = int(x.get("sent") or 0)
        started = float(x.get("started") or 0)
        elapsed = max(0.1, time.time() - started) if started else 0
        info = ip_map.get(peer_ip) or {}
        no = info.get("station_no")
        try:
            no = int(no) if no not in (None, "") else None
        except (TypeError, ValueError):
            pass
        transfers.append({
            **x,
            "peer_ip": peer_ip,
            "station_no": no,
            "station_name": info.get("station_name") or "未匹配工位",
            "task_id": info.get("task_id") or "",
            "wo_no": info.get("wo_no") or "",
            "test_code": info.get("test_code") or "",
            "percent": round(sent * 100.0 / size, 1) if size else 0,
            "sent_mb": round(sent / 1048576, 1),
            "size_mb": round(size / 1048576, 1),
            "speed_mibps": round(sent / 1048576 / elapsed, 1) if elapsed else 0,
        })
    # 按工位聚合，前端只展示「整个 TFTP 升级进度」，不再逐个文件显示
    peer_files: dict[str, tuple[int, int]] = {}
    for t in transfers:
        ip = t["peer_ip"]
        if ip in peer_files:
            continue
        comp = set((completed_map or {}).get(ip) or [])
        base = expected_by_ip.get(ip, base_default)
        total = total_by_ip.get(ip, total_default)
        done = sum(1 for n in comp if n in base)
        if any(str(n).startswith("oem_") for n in comp):
            done += 1
        if total and done > total:
            done = total
        peer_files[ip] = (done, total)

    groups: dict[str, dict] = {}
    for t in transfers:
        key = t["peer_ip"]
        done, total = peer_files.get(
            key, (0, total_by_ip.get(key, total_default)))
        g = groups.setdefault(key, {
            "peer_ip": key,
            "station_no": t.get("station_no"),
            "station_name": t.get("station_name"),
            "task_id": t.get("task_id"),
            "wo_no": t.get("wo_no"),
            "test_code": t.get("test_code"),
            "files": 0, "sent": 0, "size": 0, "started": 0,
            "files_done": done, "files_total": total,
        })
        g["files"] += 1
        g["sent"] += int(t.get("sent") or 0)
        g["size"] += int(t.get("size") or 0)
        started = float(t.get("started") or 0)
        if started and (not g["started"] or started < g["started"]):
            g["started"] = started

    # 文件之间会有短暂空档（上一个传完、下一个还没开始），
    # 用处于升级阶段的工位任务补一行，保证进度条持续显示到文件全部传完。
    for t in tasks:
        if t.get("status") not in ("running", "pausing", "paused", "interrupted"):
            continue
        step = str(t.get("current_step") or "")
        t_done = int(t.get("tftp_done") or 0)
        t_total = int(t.get("tftp_total") or 0)
        # 只要还没传完就保留；传完后仅在仍处于升级阶段时保留 100% 行
        if not ((t_total > 0 and t_done < t_total)
                or step in ("uboot", "upgrading", "preparing")):
            continue
        ip = str(t.get("station_ip") or t.get("device_ip") or "").strip()
        if not ip or ip in groups:
            continue
        done, total = peer_files.get(
            ip, (0, total_by_ip.get(ip, total_default)))
        done = max(done, t_done)
        total = t_total or total
        groups[ip] = {
            "peer_ip": ip,
            "station_no": t.get("station_no"),
            "station_name": t.get("name"),
            "task_id": t.get("id"),
            "wo_no": t.get("wo_no") or "",
            "test_code": t.get("test_code") or "",
            "files": 0, "sent": 0, "size": 0, "started": 0,
            "files_done": done, "files_total": total,
        }
    stations = []
    now = time.time()
    for g in groups.values():
        size, sent = g["size"], g["sent"]
        elapsed = max(0.1, now - g["started"]) if g["started"] else 0
        stations.append({
            "peer_ip": g["peer_ip"],
            "station_no": g["station_no"],
            "station_name": g["station_name"],
            "task_id": g["task_id"],
            "wo_no": g["wo_no"],
            "test_code": g["test_code"],
            "files": g["files"],
            "files_done": g.get("files_done", 0),
            "files_total": g.get("files_total", 0),
            "percent": (round(g["files_done"] * 100.0 / g["files_total"], 1)
                        if g.get("files_total") else
                        (round(sent * 100.0 / size, 1) if size else 0)),
            "sent_mb": round(sent / 1048576, 1),
            "size_mb": round(size / 1048576, 1),
            "speed_mibps": round(sent / 1048576 / elapsed, 1) if elapsed else 0,
        })
    stations.sort(key=lambda x: (x["station_no"] is None, x["station_no"] or 0, x["peer_ip"]))

    # 再按工单聚合：一个工单一段升级进展，多工单同时生产时互不混淆
    order_map: dict[str, dict] = {}
    for s in stations:
        key = s.get("wo_no") or s.get("test_code") or "__unknown__"
        o = order_map.setdefault(key, {
            "wo_no": s.get("wo_no") or "",
            "test_code": s.get("test_code") or "",
            "stations": {},
            "files_done": 0, "files_total": 0,
            "sent_mb": 0.0, "speed": 0.0,
        })
        o["stations"][s["peer_ip"]] = s.get("station_name") or s["peer_ip"]
        o["files_done"] += int(s.get("files_done") or 0)
        o["files_total"] += int(s.get("files_total") or 0)
        o["sent_mb"] += float(s.get("sent_mb") or 0)
        o["speed"] += float(s.get("speed_mibps") or 0)
    orders = []
    for o in order_map.values():
        done, total = o["files_done"], o["files_total"]
        orders.append({
            "wo_no": o["wo_no"] or "未关联工单",
            "test_code": o["test_code"],
            "station_count": len(o["stations"]),
            "station_names": "、".join(sorted(o["stations"].values())),
            "files_done": done,
            "files_total": total,
            "percent": round(done * 100.0 / total, 1) if total else 0,
            "sent_mb": round(o["sent_mb"], 1),
            "speed_mibps": round(o["speed"], 1),
        })
    orders.sort(key=lambda x: x["wo_no"])
    return {
        "running": st.get("running"),
        "bind": st.get("bind"),
        "error": st.get("error") or "",
        "max_concurrent": st.get("max_concurrent"),
        "transfers": transfers,
        "stations": stations,
        "orders": orders,
    }


# --------------------------------------------------------------------------
# 工位配置
# --------------------------------------------------------------------------
@router.get("/stations")
def get_stations():
    return station_config.load()


@router.get("/stations/leases")
def get_station_leases():
    """当前工位租约；生产循环/接口循环互斥状态。"""
    try:
        leases = station_lease.list_leases()
    except Exception as e:
        logger.warning("读取工位租约失败: %s", e)
        leases = []
    return {"leases": leases, "count": len(leases)}


@router.put("/stations")
def put_stations(req: StationsReq):
    try:
        return station_config.save(req.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# --------------------------------------------------------------------------
# 按工位号批量建任务
# --------------------------------------------------------------------------
@router.post("/loop/tasks/batch")
def create_loop_tasks_batch(req: BatchTasksRequest):
    # 安全 guard：返工单只允许走接口循环（/api/v1/interface/loop），
    # 生产循环没有返工分支，走这里会按生产逻辑顺序领号并烧错号。
    if str(req.order_type or "").strip().lower() == "rework":
        raise HTTPException(
            status_code=400,
            detail="返工单请使用接口循环（interface_loop）")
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

    cfg = load_config()
    inferred = apply_dts_line_inference({
        "line": req.line or "SM13", "dts_type": req.dts_type,
        "product": req.product, "test_type": req.test_type,
    })
    base = {
        "line": inferred.get("line") or req.line or "SM13",
        "product_type": req.product_type,
        "module_type": req.module_type,
        "dts_type": req.dts_type,
        "restore_dts": req.restore_dts,
        "product": req.product,
        "chip": req.chip,
        "hw_version": req.hw_version,
        "firmware": req.firmware or (cfg.get("firmware") or {}).get("file", ""),
        "tftp_root": req.tftp_root,
        "test_type": inferred.get("test_type") or req.test_type or (cfg.get("test") or {}).get("test_type", ""),
        "profile": req.profile or (cfg.get("test") or {}).get("profile", ""),
        "test_timeout": int(req.test_timeout or 3600),
        "max_cycles": int(req.max_cycles or 0),
        "max_consecutive_failures": int(req.max_consecutive_failures or 3),
        "wait_down_timeout": int(req.wait_down_timeout or 600),
    }
    opts = req.test_options or {}
    batch_key = req.wo_no or req.test_code
    # 与接口循环一致：创建任务时重新拉工单，平台删除的测试项不能靠旧缓存复活。
    platform_opts = {}
    if batch_key:
        try:
            from ..services import idh_service
            order = idh_service.fetch_work_order(req.wo_no, req.test_code)
            platform_opts = order.get("test_options") or {}
        except idh_service.IdhHttpError as e:
            if e.status_code == 410:
                raise HTTPException(status_code=410,
                                    detail=idh_service.ORDER_CANCELLED_MESSAGE)
            if e.status_code == 404:
                raise HTTPException(status_code=404,
                                    detail=idh_service.ORDER_NOT_FOUND_MESSAGE)
            logger.warning("创建生产循环任务时刷新工单测试项失败，使用本地选项: %s", e)
        except Exception as e:
            logger.warning("创建生产循环任务时刷新工单测试项失败，使用本地选项: %s", e)
    if platform_opts:
        opts = platform_opts
    elif not opts and batch_key:
        try:
            from ..services import idh_service
            opts = idh_service.get_batch_test_options(batch_key)
        except Exception:
            opts = {}
    base["test_options"] = opts if isinstance(opts, dict) else {}
    base.update({
        "wo_no": req.wo_no,
        "wo_id": req.wo_id,
        "test_code": req.test_code,
        "idh_task_no": req.idh_task_no,
        "idh_task_id": req.idh_task_id,
    })

    from ..services.network_service import get_ip_for_peer
    mgr = get_station_task_manager()
    items, errors = [], []
    for no in nos:
        st = station_config.get_station(no)
        if not st:
            errors.append({"station_no": no, "error": "工位未配置"})
            continue
        if not st.get("enabled"):
            errors.append({"station_no": no, "error": "工位已禁用"})
            continue
        ip = st["ip"]
        try:
            server_ip = get_ip_for_peer(ip)
        except Exception:
            server_ip = ""
        if server_ip in ("", "127.0.0.1", "localhost"):
            errors.append({"station_no": no, "error": f"无法确定到 {ip} 的本机地址"})
            continue
        # u-boot 只能同网段 ARP：本机地址必须和工位 IP 在同一 /24
        if ".".join(server_ip.split(".")[:3]) != ".".join(ip.split(".")[:3]):
            errors.append({"station_no": no,
                           "error": f"本机地址 {server_ip} 与工位 IP {ip} 不在同一网段"})
            continue
        params = dict(base)
        params.update({
            "name": st.get("name") or f"工位{no}",
            "station_no": str(no),
            "device_ip": ip,
            "station_ip": ip,
            "station_id": ip,
            "server_ip": server_ip,
        })
        if req.dry_run:
            items.append({"station_no": no, "station_ip": ip,
                          "name": params["name"], "server_ip": server_ip,
                          "test_options": base.get("test_options") or {}})
            continue
        try:
            items.append(mgr.create(params))
        except Exception as e:
            errors.append({"station_no": no, "station_ip": ip, "error": str(e)})
    return {"code": 0, "data": {"items": items, "errors": errors}}
