"""WebSocket 端点"""
import asyncio
import json
import logging
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from typing import Dict, Set

logger = logging.getLogger(__name__)

router = APIRouter()

# WebSocket 连接管理：同一 test_id 可能被多个页面同时订阅
active_connections: Dict[str, Set[WebSocket]] = {}

# 单次推送超时，避免慢客户端把广播卡死
_SEND_TIMEOUT = 2.0


async def _safe_send(websocket: WebSocket, payload: dict) -> bool:
    try:
        await asyncio.wait_for(websocket.send_json(payload), timeout=_SEND_TIMEOUT)
        return True
    except Exception as e:
        logger.error(f"WebSocket 推送失败: {e}")
        return False


@router.websocket("/ws/v1/tests/{test_id}")
async def websocket_test(websocket: WebSocket, test_id: str):
    """WebSocket 连接 - 测试实时状态推送

    接收消息：
    - {"type": "subscribe", "topics": ["log", "progress", "interaction"]}

    推送消息：
    - {"type": "log", "data": {"level": "INFO", "source": "chip_check", "message": "..."}}
    - {"type": "step_update", "data": {"step_index": 0, "status": "pass", ...}}
    - {"type": "status_change", "data": {"old": "running", "new": "completed"}}
    - {"type": "interaction", "data": {"step_name": "...", "message": "...", ...}}
    """
    await websocket.accept()
    active_connections.setdefault(test_id, set()).add(websocket)
    logger.info(f"WebSocket 连接: test_id={test_id}")

    try:
        while True:
            data = await websocket.receive_text()
            msg = json.loads(data)
            logger.debug(f"WebSocket 收到 [{test_id}]: {msg}")

            if msg.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
            elif msg.get("type") == "subscribe":
                await websocket.send_json({
                    "type": "subscribed",
                    "topics": msg.get("topics", []),
                })

    except WebSocketDisconnect:
        logger.info(f"WebSocket 断开: test_id={test_id}")
    except Exception as e:
        logger.error(f"WebSocket 异常 [{test_id}]: {e}")
    finally:
        sockets = active_connections.get(test_id)
        if sockets is not None:
            sockets.discard(websocket)
            if not sockets:
                active_connections.pop(test_id, None)


async def broadcast_to_test(test_id: str, msg_type: str, data: dict):
    """向指定测试的所有连接推送消息"""
    payload = {"type": msg_type, "data": data}
    sockets = list(active_connections.get(test_id, set()))
    for ws in sockets:
        if not await _safe_send(ws, payload):
            sockets_set = active_connections.get(test_id)
            if sockets_set is not None:
                sockets_set.discard(ws)
    sockets_set = active_connections.get(test_id)
    if sockets_set is not None and not sockets_set:
        active_connections.pop(test_id, None)


async def broadcast_to_all(msg_type: str, data: dict):
    """向所有连接的 WebSocket 推送消息"""
    payload = {"type": msg_type, "data": data}
    for test_id, sockets in list(active_connections.items()):
        for ws in list(sockets):
            if not await _safe_send(ws, payload):
                sockets.discard(ws)
        if not sockets:
            active_connections.pop(test_id, None)
