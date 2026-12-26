"""P1-10 补全：重启清理残留 running 时写 stop_reason='interrupted'。"""
from datetime import datetime

from backend.config import Config
from backend.services.result_service import ResultService


def test_clean_stale_running_sets_interrupted_stop_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    svc = ResultService()
    now = datetime.now()
    svc.save_test_result({
        "test_id": "t-int",
        "test_type": "se13_interface_test",
        "product_model": "SE13",
        "status": "running",
        "created_at": now,
    })

    cleaned = svc.clean_stale_running_records(set())

    assert cleaned == 1
    detail = svc.get_test_detail("t-int")
    assert detail["status"] == "interrupted"
    assert detail["stop_reason"] == "interrupted"
