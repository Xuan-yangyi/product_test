"""测试结果 API"""
import csv
import os
from fastapi import APIRouter, Depends, Query, HTTPException
from fastapi.responses import StreamingResponse
from typing import List, Optional, Tuple
import io
from ..services.result_service import ResultService
from ..config import Config

router = APIRouter(prefix="/api/v1", tags=["results"])

_TAIL_BLOCK = 64 * 1024          # 反向分块读取块大小
_TAIL_MAX_BYTES = 2 * 1024 * 1024  # 最多从文件尾读 2MB
_MAX_EXPORT_ROWS = 50000         # CSV 导出最大数据行数


def _tail_lines(path, n: int) -> Tuple[List[str], int]:
    """从文件尾按块反向读取，最多 2MB，返回最后 n 行及读取窗口内的总行数。

    避免 readlines() 把整个日志读进内存（大日志会打爆内存/卡死事件循环）。
    若窗口未覆盖整个文件，首行可能被截断，丢弃它。
    """
    if n <= 0:
        return [], 0
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        pos = f.tell()
        data = b""
        read_size = 0
        # 行数够 n 行或已到 2MB/文件头就停
        while pos > 0 and data.count(b"\n") <= n and read_size < _TAIL_MAX_BYTES:
            step = min(_TAIL_BLOCK, pos, _TAIL_MAX_BYTES - read_size)
            if step <= 0:
                break
            pos -= step
            f.seek(pos)
            data = f.read(step) + data
            read_size += step

    text = data.decode("utf-8", errors="ignore")
    lines = text.splitlines()
    if pos > 0 and lines:
        lines = lines[1:]  # 头部那块可能从半行开始
    lines = [line.rstrip() for line in lines]
    return lines[-n:], len(lines)


_result_service: Optional[ResultService] = None


def get_result_service() -> ResultService:
    """复用单例：每请求新建 ResultService 会重复建 engine + create_all"""
    global _result_service
    if _result_service is None:
        _result_service = ResultService()
    return _result_service


@router.get("/results")
def query_results(
    serial_number: Optional[str] = Query(None),
    test_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    device_ip: Optional[str] = Query(None),
    cluster_id: Optional[str] = Query(None),
    test_code: Optional[str] = Query(None),
    wo_no: Optional[str] = Query(None),
    device_sn: Optional[str] = Query(None),
    station_no: Optional[str] = Query(None),
    ai_level: Optional[str] = Query(None),
    archive_state: Optional[str] = Query(None),
    history_tag: Optional[str] = Query(None),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    batch: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    rs: ResultService = Depends(get_result_service),
):
    """查询测试结果（含老化历史维度）"""
    filters = {
        "serial_number": serial_number,
        "test_type": test_type,
        "status": status,
        "device_ip": device_ip,
        "cluster_id": cluster_id,
        "test_code": test_code,
        "wo_no": wo_no,
        "device_sn": device_sn,
        "station_no": station_no,
        "ai_level": ai_level,
        "archive_state": archive_state,
        "history_tag": history_tag,
        "start_date": start_date,
        "end_date": end_date,
        "batch": batch,
        "page": page,
        "page_size": page_size,
    }
    return rs.query_results(filters)


@router.get("/aging/history")
def query_aging_history(
    test_code: Optional[str] = Query(None),
    wo_no: Optional[str] = Query(None),
    sn: Optional[str] = Query(None),
    device_sn: Optional[str] = Query(None),
    product_model: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    station_no: Optional[str] = Query(None),
    ai_level: Optional[str] = Query(None),
    archive_state: Optional[str] = Query(None),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    rs: ResultService = Depends(get_result_service),
):
    """老化历史：按产测码/工单/SN/Device SN 查询（只查 aging 类型）。"""
    filters = {
        "test_type": "%aging%",
        "test_code": test_code,
        "wo_no": wo_no,
        "serial_number": sn,
        "device_sn": device_sn,
        "product_model": product_model,
        "status": status,
        "station_no": station_no,
        "ai_level": ai_level,
        "archive_state": archive_state,
        "start_date": start_date,
        "end_date": end_date,
        "page": page,
        "page_size": page_size,
    }
    return rs.query_results(filters)


@router.post("/aging/history/backfill")
def backfill_aging_history(
    dry_run: bool = Query(True),
    rs: ResultService = Depends(get_result_service),
):
    """把旧老化记录 params 中的产测码/工单/Device SN 回填到显式列（幂等）。"""
    try:
        return rs.backfill_aging_history(dry_run=dry_run)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"回填失败: {e}")


@router.post("/aging/history/{test_id}/archive")
def archive_aging_test(test_id: str, full: Optional[bool] = Query(None),
                       rs: ResultService = Depends(get_result_service)):
    """手动归档一次老化记录（按 test 参数决定 summary/full；用于补归档/重试）。"""
    from ..services import aging_archive
    detail = rs.get_test_detail(test_id)
    if not detail:
        raise HTTPException(status_code=404, detail="测试记录不存在")
    task = dict(detail)
    task["params"] = detail.get("params") or {}
    res = aging_archive.archive_test(
        test_id, task=task, device_ip=str(detail.get("device_ip") or ""),
        full=full)
    return res


@router.get("/aging/history/{test_id}/artifacts")
def list_aging_artifacts(test_id: str):
    """列出该老化记录的归档文件（归档后才会有）。"""
    from ..services import aging_archive
    return {"items": aging_archive.list_artifacts(test_id)}


@router.get("/aging/history/{test_id}/artifacts/{artifact_id}")
def download_aging_artifact(test_id: str, artifact_id: int):
    """下载单个归档文件（只允许归档根目录下的文件）。"""
    from pathlib import Path
    from fastapi.responses import FileResponse
    from ..services import aging_archive

    row = aging_archive.artifact_by_id(test_id, artifact_id)
    if not row:
        raise HTTPException(status_code=404, detail="归档文件不存在")
    path = Path(row["path"])
    root = aging_archive._root().resolve()
    try:
        path.resolve().relative_to(root)
    except ValueError:
        raise HTTPException(status_code=403, detail="归档路径非法")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="归档文件已删除")
    return FileResponse(str(path), filename=path.name)


@router.get("/aging/history/{test_id}/archive.zip")
def download_aging_archive_zip(test_id: str):
    """把该 test 的归档目录打包成 zip 下载。"""
    import os
    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask
    from ..services import aging_archive

    path = aging_archive.zip_archive(test_id)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="没有可下载的归档")
    return FileResponse(str(path), filename=path.name,
                        background=BackgroundTask(lambda: os.path.exists(path) and os.remove(path)))


@router.post("/aging/history/cleanup")
def cleanup_aging_archive(dry_run: bool = Query(True)):
    """按保留策略清理过期归档文件（默认 dry-run）。"""
    from ..services import aging_archive
    try:
        return aging_archive.cleanup_expired(dry_run=dry_run)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清理失败: {e}")


@router.get("/results/{test_id}/logs")
def get_test_logs(test_id: str):
    """获取测试日志（老化日志）"""
    log_dir = Config.LOG_DIR
    # 优先查找老化日志，其次是一般测试日志
    log_file = log_dir / f"aging_{test_id}.log"
    if not log_file.exists():
        log_file = log_dir / f"{test_id}.log"

    if not log_file.exists():
        return {"test_id": test_id, "log_file": None, "lines": [], "total_lines": 0,
                "message": "日志文件尚未生成，请等待老化监控步骤开始"}

    try:
        lines, total = _tail_lines(log_file, 500)
        return {
            "test_id": test_id,
            "log_file": str(log_file),
            "lines": lines,
            "total_lines": total,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/results/{test_id}/syslog")
def get_test_syslog(test_id: str):
    """获取测试系统日志（syslog），自动过滤测试框架噪音"""
    import re
    log_dir = Config.LOG_DIR
    syslog_file = log_dir / f"syslog_{test_id}.log"

    # 噪音过滤器：排除测试框架自身的 sudo/SSH 会话日志
    _NOISE_RE = re.compile(
        r'pam_unix\((sudo|sshd):session\): session (opened|closed)'
        r'|sshd\[\d+\]: Accepted password for '
        r'|sshd\[\d+\]: pam_unix\(sshd:session\): session (opened|closed)'
        r'|systemd-logind\[\d+\]: (New|Removed) session \S+ of user'
        r'|systemd\[\d+\]: (Started|Removed) [Ss]ession \S+ of [Uu]ser'
        r'|sudo\[\d+\]:\s+\S+\s+:\s+PWD=.*;\s*USER=root\s*;\s*COMMAND='
        r'|sudo\[\d+\]:\s+pam_unix\(sudo:session\):'
    )

    if not syslog_file.exists():
        return {"test_id": test_id, "log_file": None, "lines": [], "total_lines": 0,
                "message": "系统日志文件尚未生成，请等待 SSH 连接建立后开始采集"}

    try:
        # 先取尾部窗口（最多 2MB / 5000 行），过滤后再截取最后 500 行
        raw_lines, _ = _tail_lines(syslog_file, 5000)
        filtered = [line for line in raw_lines if not _NOISE_RE.search(line)]
        return {
            "test_id": test_id,
            "log_file": str(syslog_file),
            "lines": filtered[-500:],
            "total_lines": len(filtered),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/results/statistics")
def get_statistics(
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    rs: ResultService = Depends(get_result_service),
):
    """获取测试结果统计"""
    filters = {}
    if start_date:
        filters["start_date"] = start_date
    if end_date:
        filters["end_date"] = end_date
    return rs.get_statistics(filters)


@router.get("/results/{test_id}")
def get_test_result(test_id: str, rs: ResultService = Depends(get_result_service)):
    """获取单个测试结果详情（含步骤）"""
    detail = rs.get_test_detail(test_id)
    if not detail:
        raise HTTPException(status_code=404, detail="测试结果不存在")
    return detail


@router.get("/results/export/csv")
def export_results_csv(
    test_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    serial_number: Optional[str] = Query(None),
    batch: Optional[str] = Query(None),
    test_code: Optional[str] = Query(None),
    wo_no: Optional[str] = Query(None),
    device_sn: Optional[str] = Query(None),
    station_no: Optional[str] = Query(None),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    rs: ResultService = Depends(get_result_service),
):
    """导出测试结果为 CSV 文件"""
    filters = {
        "test_type": test_type,
        "status": status,
        "serial_number": serial_number,
        "batch": batch,
        "test_code": test_code,
        "wo_no": wo_no,
        "device_sn": device_sn,
        "station_no": station_no,
        "start_date": start_date,
        "end_date": end_date,
    }
    csv_content = rs.export_csv(filters)
    # 限制导出行数，避免一次导出把内存/响应撑爆
    reader = csv.reader(io.StringIO(csv_content))
    out = io.StringIO()
    writer = csv.writer(out)
    for idx, row in enumerate(reader):
        if idx > _MAX_EXPORT_ROWS:  # 前 _MAX_EXPORT_ROWS 行数据 + 1 行表头
            break
        writer.writerow(row)
    csv_content = out.getvalue()
    return StreamingResponse(
        io.BytesIO(csv_content.encode("utf-8-sig")),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=test_results.csv"},
    )

@router.get("/result-batches")
def list_result_batches(
    limit: int = Query(30, ge=1, le=100),
    days: int = Query(7, ge=1, le=365),
):
    """列出最近的测试批次（按 cluster_id 聚合），供"按批次分析"选择"""
    import sqlite3
    db = Config.DATA_DIR / "results.db"
    if not db.exists():
        return {"batches": []}
    con = sqlite3.connect(str(db), timeout=5)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT cluster_id, COUNT(*) AS count, MAX(test_type) AS test_type, "
            "MIN(created_at) AS first_at, MAX(created_at) AS last_at, "
            "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed "
            "FROM web_test_records "
            "WHERE cluster_id != '' AND date(created_at) >= date('now', ?) "
            "GROUP BY cluster_id ORDER BY last_at DESC LIMIT ?",
            (f"-{days} days", limit),
        ).fetchall()
        return {"batches": [dict(r) for r in rows]}
    finally:
        con.close()
