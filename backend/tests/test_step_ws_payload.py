"""步骤完成 WebSocket 推送字段契约：step_label 是展示名，message 是结果说明。"""
import pytest

from backend.services.test_manager import TestManager


@pytest.mark.asyncio
async def test_step_update_ws_sends_label_and_message(monkeypatch):
    captured = {}

    async def fake_broadcast(test_id, event, data):
        captured.update(test_id=test_id, event=event, data=data)

    monkeypatch.setattr("backend.api.ws.broadcast_to_test", fake_broadcast)

    tm = object.__new__(TestManager)
    tm._tests = {"t1": {}}
    tm.result_service = type("R", (), {
        "save_step_result": lambda *a, **k: True})()
    tm.executor = type("E", (), {"get_status": lambda self, tid: None})()

    await tm._on_step_complete("t1", 2, "fail", "步骤 USB检测 失败: 无设备",
                               120, "USB检测")

    assert captured["event"] == "step_update"
    assert captured["data"]["step_label"] == "USB检测"
    assert captured["data"]["message"] == "步骤 USB检测 失败: 无设备"
    assert captured["data"]["result"] == "fail"
