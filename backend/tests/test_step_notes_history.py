"""历史结果详情也必须带 step.notes 和整机 skipped_items（P1-6 收尾）。"""
from datetime import datetime

from backend.config import Config
from backend.services.result_service import ResultService


def test_history_step_notes_and_skipped_items(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    svc = ResultService()
    now = datetime.now()
    svc.save_test_result({
        "test_id": "t-notes",
        "test_type": "se13_interface_test",
        "product_model": "SE13",
        "status": "stopped",
        "created_at": now,
        "finished_at": now,
        "stop_reason": "aborted",
    })
    svc.save_step_result(
        "t-notes", 0, "hdmi_camera_check", "skip", "测试已停止", 10,
        step_label="HDMI自动识别", notes="测试已停止",
    )

    detail = svc.get_test_detail("t-notes")

    assert detail["steps"][0]["notes"] == "测试已停止"
    assert detail["skipped_items"] == [{
        "step_name": "hdmi_camera_check",
        "step_label": "HDMI自动识别",
        "message": "测试已停止",
    }]


def test_skipped_items_step_name_comes_from_step_table(tmp_path, monkeypatch):
    """旧记录 JSON 里错位的 skipped_items 不能覆盖步骤表真实 step_name。"""
    from backend.services import result_service as rs

    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    svc = rs.ResultService()
    now = datetime.now()
    svc.save_test_result({
        "test_id": "t-skip-name",
        "test_type": "se13_aging_test",
        "product_model": "SE13",
        "status": "stopped",
        "created_at": now,
        "finished_at": now,
    })
    svc.save_step_result(
        "t-skip-name", 7, "remove_aging_files", "skip", "测试已停止", 0,
        step_label="清理老化文件", notes="测试已停止",
    )

    original = rs._record_to_dict
    monkeypatch.setattr(
        rs, "_record_to_dict",
        lambda rec: {**original(rec), "skipped_items": [{
            "step_name": "monitor_aging",
            "step_label": "监控老化日志",
            "message": "测试已停止",
        }]})

    detail = svc.get_test_detail("t-skip-name")

    assert detail["skipped_items"] == [{
        "step_name": "remove_aging_files",
        "step_label": "清理老化文件",
        "message": "测试已停止",
    }]


def test_skipped_items_use_step_table_names_not_previous_step(tmp_path, monkeypatch):
    """C-08：两条 skip 的 step_name 必须取各自 step 表真实值，不能重复上一步名。"""
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    svc = ResultService()
    now = datetime.now()
    svc.save_test_result({
        "test_id": "t-c08-names",
        "test_type": "se13_aging_test",
        "product_model": "SE13",
        "status": "stopped",
        "created_at": now,
        "finished_at": now,
        "stop_reason": "c08_monitor",
    })
    svc.save_step_result("t-c08-names", 6, "monitor_aging", "skip",
                         "测试已停止", 0, step_label="监控老化日志",
                         notes="测试已停止")
    svc.save_step_result("t-c08-names", 7, "remove_aging_files", "skip",
                         "测试已停止", 0, step_label="清理老化文件",
                         notes="测试已停止")

    detail = svc.get_test_detail("t-c08-names")
    assert detail["skipped_items"] == [
        {"step_name": "monitor_aging", "step_label": "监控老化日志",
         "message": "测试已停止"},
        {"step_name": "remove_aging_files", "step_label": "清理老化文件",
         "message": "测试已停止"},
    ]
