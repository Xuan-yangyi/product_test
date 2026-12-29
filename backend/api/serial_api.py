"""串口监视接口（只读为主）。

- GET  /api/v1/serial/ports            列出端口（by-id、当前 tty、占用状态）
- POST /api/v1/serial/open             打开会话（同端口重复打开返回已有会话）
- POST /api/v1/serial/close            关闭会话
- GET  /api/v1/serial/tail             按绝对字节偏移增量拉取（Qt 200ms 轮询）
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services import serial_monitor as monitor

router = APIRouter(prefix="/api/v1/serial", tags=["serial"])


class OpenRequest(BaseModel):
    port: str
    baudrate: int = 115200
    watch_boot: bool = False  # true 时按启动关键字推导进度/卡死


class CloseRequest(BaseModel):
    session: str


class WriteRequest(BaseModel):
    session: str
    data: str


@router.get("/ports")
def list_ports():
    return {"ports": monitor.list_ports()}


@router.post("/open")
def open_port(req: OpenRequest):
    try:
        return {"code": 0, "data": monitor.open_session(
            req.port, req.baudrate, watch_boot=req.watch_boot)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/close")
def close_port(req: CloseRequest):
    return {"code": 0, "data": monitor.close_session(req.session)}


@router.post("/watch/reset")
def watch_reset(req: CloseRequest):
    try:
        return {"code": 0, "data": monitor.reset_watch(req.session)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="串口会话不存在或已关闭") from exc


@router.post("/write")
def write_port(req: WriteRequest):
    try:
        return {"code": 0, "data": monitor.write(req.session, req.data)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="串口会话不存在或已关闭") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/tail")
def tail(session: str, offset: int = 0):
    try:
        return {"code": 0, "data": monitor.tail(session, offset)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="串口会话不存在或已关闭") from exc
