"""结果详情必须带 error/error_message，页面/离线导出/IDH 才能看到失败原因。"""
from datetime import datetime

from backend.config import Config
from backend.services.result_service import ResultService


def test_test_detail_includes_error_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    svc = ResultService()
    now = datetime.now()

    svc.save_test_result({
        "test_id": "t-err",
        "test_type": "se13_interface_test",
        "product_model": "SE13",
        "status": "failed",
        "created_at": now,
        "finished_at": now,
        "error": "芯片检查: 寄存器值不符",
        "error_message": "芯片检查: 寄存器值不符",
    })

    detail = svc.get_test_detail("t-err")
    assert detail["error"] == "芯片检查: 寄存器值不符"
    assert detail["error_message"] == "芯片检查: 寄存器值不符"
