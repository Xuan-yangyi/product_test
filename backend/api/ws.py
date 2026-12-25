"""WebSocket 端点"""
import asyncio
import codecs
import json
import logging
import threading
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


# ---------------------------------------------------------------------------
# 老化节点 SSH Shell（WebSocket PTY，真实交互式 shell）
# ---------------------------------------------------------------------------
_MAX_SHELLS = 8
_MAX_SHELL_SECONDS = 4 * 3600
_shell_count = 0
_shell_lock = threading.Lock()


def _shell_allowed_ips() -> set[str]:
    """可打开 shell 的 IP：老化集群节点 + 已配置工位 + 最近扫描到的在线设备。"""
    try:
        from .device import _exec_allowed_ips
        return _exec_allowed_ips()
    except Exception as e:
        logger.warning(f"获取 shell 允许列表失败: {e}")
        return set()


@router.websocket("/ws/v1/devices/{ip}/shell")
async def websocket_device_shell(websocket: WebSocket, ip: str,
                                 cols: int = 120, rows: int = 30):
    """在老化设备上打开真实 PTY shell（linaro/linaro）。"""
    global _shell_count
    await websocket.accept()
    ip = (ip or "").strip()

    if ip not in _shell_allowed_ips():
        await websocket.send_json({
            "type": "error",
            "message": f"IP {ip} 不在可访问列表（老化节点 / 已配置工位 / 最近扫描）",
        })
        await websocket.close(code=1008)
        return
    with _shell_lock:
        if _shell_count >= _MAX_SHELLS:
            await websocket.send_json({
                "type": "error",
                "message": f"同时打开的 shell 已达上限（{_MAX_SHELLS}），请先关闭其它终端",
            })
            await websocket.close(code=1013)
            return
        _shell_count += 1

    import paramiko
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    chan = None
    try:
        await asyncio.to_thread(
            client.connect, ip, username="linaro", password="linaro",
            timeout=10, banner_timeout=10, auth_timeout=10,
            look_for_keys=False, allow_agent=False)
        chan = await asyncio.to_thread(
            client.invoke_shell, term="xterm-256color",
            width=max(20, int(cols)), height=max(5, int(rows)))
        chan.settimeout(None)
        logger.info(f"SSH shell 打开: linaro@{ip} client={websocket.client}")
        await websocket.send_json({
            "type": "output",
            "data": f"\r\n*** SSH shell: linaro@{ip} ***\r\n",
        })
    except Exception as e:
        logger.warning(f"SSH shell 连接失败 {ip}: {e}")
        try:
            await websocket.send_json({"type": "error",
                                       "message": f"SSH 连接失败: {e}"})
            await websocket.close(code=1011)
        except Exception:
            pass
        try:
            client.close()
        except Exception:
            pass
        with _shell_lock:
            _shell_count -= 1
        return

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    stop = threading.Event()

    def _reader():
        try:
            while not stop.is_set():
                data = chan.recv(4096)
                if not data:
                    break
                loop.call_soon_threadsafe(queue.put_nowait, data)
        except Exception as e:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, e)
            except Exception:
                pass
        finally:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, None)
            except Exception:
                pass

    threading.Thread(target=_reader, daemon=True).start()
    decoder = codecs.getincrementaldecoder("utf-8")("replace")

    async def pump_out():
        while True:
            item = await queue.get()
            if item is None:
                break
            if isinstance(item, Exception):
                try:
                    await websocket.send_json({"type": "error",
                                               "message": str(item)})
                except Exception:
                    pass
                break
            text = decoder.decode(item)
            if text:
                await websocket.send_json({"type": "output", "data": text})
        try:
            await websocket.send_json({"type": "exit"})
        except Exception:
            pass

    async def pump_in():
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            kind = msg.get("type")
            if kind == "input":
                data = str(msg.get("data") or "")
                if data:
                    await asyncio.to_thread(chan.send, data)
            elif kind == "resize":
                try:
                    await asyncio.to_thread(
                        chan.resize_pty,
                        width=max(20, int(msg.get("cols") or cols)),
                        height=max(5, int(msg.get("rows") or rows)))
                except Exception:
                    pass
            elif kind == "ping":
                await websocket.send_json({"type": "pong"})

    tasks = [asyncio.create_task(pump_out()), asyncio.create_task(pump_in())]
    try:
        done, pending = await asyncio.wait(
            tasks, timeout=_MAX_SHELL_SECONDS,
            return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            if not task.cancelled():
                try:
                    task.exception()
                except Exception:
                    pass
    except Exception as e:
        logger.warning(f"SSH shell 异常 {ip}: {e}")
    finally:
        stop.set()
        try:
            chan.close()
        except Exception:
            pass
        try:
            client.close()
        except Exception:
            pass
        with _shell_lock:
            _shell_count -= 1
        logger.info(f"SSH shell 关闭: linaro@{ip}")
