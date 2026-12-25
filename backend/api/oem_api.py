"""SE13 OEM 烧录 API（按产品线隔离）"""
from typing import List

import anyio
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from ..services.oem_service import get_oem_service

router = APIRouter(prefix="/api/v1/oem", tags=["oem"])

_MAX_CSV_BYTES = 20 * 1024 * 1024  # CSV 导入上限 20MB
_READ_CHUNK = 1024 * 1024


async def _read_limited(file: UploadFile, max_bytes: int) -> bytes:
    """分块读取上传内容，累计超过上限立即 413，避免大文件全量入内存。"""
    chunks = []
    total = 0
    while True:
        chunk = await file.read(_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="文件过大")
        chunks.append(chunk)
    return b"".join(chunks)


class ReserveReq(BaseModel):
    kind: str
    ids: List[int]


class ReleaseReq(BaseModel):
    kind: str
    ids: List[int]
    token: str = ""


class BurnReq(BaseModel):
    device_ip: str
    sn_ids: List[int] = []
    mac_ids: List[int] = []
    manual_device_sn: str = ""
    product_type: str
    module_type: str = ""
    dts_type: str = ""
    test_id: str = ""
    operator: str = ""
    reserve_token: str = ""
    force: bool = False
    test_code: str = ""
    wo_no: str = ""


class DtsReq(BaseModel):
    device_ip: str
    dts_type: str


class ImportDirReq(BaseModel):
    kind: str
    line: str = "SE13"


class ImportFileReq(BaseModel):
    kind: str
    line: str = "SE13"
    filename: str


@router.get("/rules")
def oem_rules():
    return get_oem_service().rules()


@router.get("/lines")
def oem_lines():
    """各产品线的数据目录与号池状态"""
    return get_oem_service().lines_status()


@router.post("/import/{kind}")
async def oem_import(kind: str, file: UploadFile = File(...),
                     batch: str = Form(""), line: str = Form("SE13")):
    if kind not in ("sn", "mac"):
        raise HTTPException(status_code=400, detail="kind 必须为 sn 或 mac")
    data = await _read_limited(file, _MAX_CSV_BYTES)
    try:
        # import_csv 内有同步文件/DB 操作，放线程池避免阻塞事件循环
        return await anyio.to_thread.run_sync(
            get_oem_service().import_csv, kind, data, batch, line
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/files")
def oem_files(line: str = Query("SE13")):
    """列出产品线目录下的 CSV 文件与上次选择"""
    return get_oem_service().files_list(line)


@router.post("/import-file")
def oem_import_file(req: ImportFileReq):
    """导入目录中任选的一个 CSV"""
    try:
        return get_oem_service().import_file(req.kind, req.line, req.filename)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/import-from-dir")
def oem_import_from_dir(req: ImportDirReq):
    """从 oem_cfg_data/<line>/sn_pool.csv|mac_pool.csv 导入"""
    try:
        return get_oem_service().import_from_dir(req.kind, req.line)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/pool/{kind}")
def oem_pool(kind: str,
             q: str = Query(""), status: str = Query(""), line: str = Query("SE13"),
             batch: str = Query(""),
             page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=200)):
    if kind not in ("sn", "mac"):
        raise HTTPException(status_code=400, detail="kind 必须为 sn 或 mac")
    return get_oem_service().list_pool(kind, q, status, page, page_size, line, batch)


@router.post("/reserve")
def oem_reserve(req: ReserveReq):
    try:
        return get_oem_service().reserve(req.kind, req.ids)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/release")
def oem_release(req: ReleaseReq):
    return get_oem_service().release(req.kind, req.ids, req.token)


@router.post("/burn")
def oem_burn(req: BurnReq):
    try:
        return get_oem_service().burn(req.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/device-info")
def oem_device_info(device_ip: str = Query(...)):
    """读取设备当前 OEM 信息（SN/MAC 等）"""
    try:
        return get_oem_service().read_device_oem(device_ip)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/dts")
def oem_switch_dts(req: DtsReq):
    try:
        return get_oem_service().switch_dts(req.device_ip, req.dts_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/bindings")
def oem_bindings(q: str = Query(""), start: str = Query(""), end: str = Query(""),
                 line: str = Query(""), page: int = Query(1, ge=1),
                 page_size: int = Query(20, ge=1, le=200)):
    return get_oem_service().list_bindings(q, start, end, line, page, page_size)


@router.get("/bindings/export.csv")
def oem_export_bindings(line: str = Query("")):
    try:
        text, archive = get_oem_service().export_bindings_csv(line)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    headers = {"Content-Disposition": "attachment; filename=oem_bindings.csv"}
    if archive:
        headers["X-Archive-Path"] = archive
    return PlainTextResponse(text, headers=headers, media_type="text/csv; charset=utf-8")