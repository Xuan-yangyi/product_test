"""步骤结果 step_label 必须是展示名，不能落成 message。"""
from datetime import datetime

import pytest

from backend.config import Config
from backend.services.result_service import ResultService
from backend.services.test_manager import TestManager


def test_save_step_result_keeps_label(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    svc = ResultService()
    now = datetime.now()
    svc.save_test_result({
        "test_id": "t-label",
        "test_type": "se13_interface_test",
        "product_model": "SE13",
        "status": "failed",
        "created_at": now,
        "finished_at": now,
    })
    svc.save_step_result(
        "t-label", 0, "chip_check", "fail", "寄存器值不符", 123,
        step_label="芯片检查",
    )

    detail = svc.get_test_detail("t-label")
    step = detail["steps"][0]
    assert step["step_name"] == "chip_check"
    assert step["step_label"] == "芯片检查"
    assert step["message"] == "寄存器值不符"
    assert step["duration_ms"] == 123


@pytest.mark.asyncio
async def test_manager_forwards_step_label(mocker):
    tm = object.__new__(TestManager)
    tm._tests = {"t": {"_step_names": {0: "chip_check"}}}
    tm.result_service = mocker.Mock()
    tm.executor = mocker.Mock()
    tm.executor.get_status.return_value = None

    await tm._on_step_complete(
        "t", 0, "fail", "寄存器值不符", 123, "芯片检查")

    tm.result_service.save_step_result.assert_called_once_with(
        "t", 0, "chip_check", "fail", "寄存器值不符", 123,
        step_label="芯片检查", notes="")
