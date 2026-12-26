"""stopped/timeout 也必须上传日志并回填 IDH。"""
from backend.services import idh_service


def _cfg():
    return {
        "enabled": True, "base_url": "http://idh.example", "auto_fill": True,
        "wo_no": "WO1", "test_code": "AX4C35AZ", "line": "SE13",
    }


def _task(status="stopped", reason=""):
    return {
        "test_id": "t-stop",
        "status": status,
        "test_type": "se13_interface_test",
        "product_model": "SE13",
        "serial_number": "HQDZTE0BFABBE0000",
        "total_steps": 2,
        "passed": 1,
        "failed": 1,
        "skipped": 0,
        "duration_seconds": 12.5,
        "stop_reason": reason,
        "error_message": ("接口测试超时（已停止）" if reason == "timeout" else ""),
        "steps": [
            {"step_name": "chip_check", "step_label": "芯片检查",
             "result": "fail", "message": "寄存器值不符"},
        ],
    }


def test_stopped_uploads_log_and_fills_idh(monkeypatch):
    monkeypatch.setattr(idh_service, "_load", _cfg)
    monkeypatch.setattr(idh_service, "upload_device_identity",
                        lambda *a, **k: {"item": {}})
    monkeypatch.setattr(idh_service, "_sn_in_work_order",
                        lambda sn, cfg, wo: True)
    monkeypatch.setattr(idh_service, "_sn_in_interface_claims",
                        lambda sn, code: True)
    logs, fills = [], []
    monkeypatch.setattr(
        idh_service, "upload_test_log",
        lambda task, test_type, reason, cfg=None: logs.append(
            (test_type, reason)) or "http://idh/log/1")
    monkeypatch.setattr(
        idh_service, "fill_results",
        lambda results, wo, code, test_type="": fills.append(results) or {"ok": True})
    monkeypatch.setattr(idh_service, "supersede_pending", lambda *a, **k: 0)
    monkeypatch.setattr(idh_service, "maybe_auto_release",
                        lambda *a, **k: None)

    idh_service.auto_fill_on_complete(_task("stopped", "timeout"))

    assert logs == [("interface", "timeout")]
    assert len(fills) == 1
    item = fills[0][0]
    assert item["passed"] is False
    assert item["result"]["status"] == "stopped"
    assert item["result"]["duration_seconds"] == 12.5
    assert item["result"]["error"] == "接口测试超时（已停止）"


def test_stopped_without_timeout_is_failed_reason(monkeypatch):
    monkeypatch.setattr(idh_service, "_load", _cfg)
    monkeypatch.setattr(idh_service, "upload_device_identity",
                        lambda *a, **k: {"item": {}})
    monkeypatch.setattr(idh_service, "_sn_in_work_order",
                        lambda sn, cfg, wo: True)
    monkeypatch.setattr(idh_service, "_sn_in_interface_claims",
                        lambda sn, code: True)
    logs = []
    monkeypatch.setattr(
        idh_service, "upload_test_log",
        lambda task, test_type, reason, cfg=None: logs.append(reason) or "")
    monkeypatch.setattr(idh_service, "fill_results",
                        lambda *a, **k: {"ok": True})
    monkeypatch.setattr(idh_service, "supersede_pending", lambda *a, **k: 0)
    monkeypatch.setattr(idh_service, "maybe_auto_release",
                        lambda *a, **k: None)

    idh_service.auto_fill_on_complete(_task("stopped", "aborted"))

    assert logs == ["failed"]


def test_manual_stop_without_failures_has_reason(monkeypatch):
    """人工停止没有失败步骤时，IDH 也要能看出是人为中止。"""
    monkeypatch.setattr(idh_service, "_load", _cfg)
    monkeypatch.setattr(idh_service, "upload_device_identity",
                        lambda *a, **k: {"item": {}})
    monkeypatch.setattr(idh_service, "_sn_in_work_order",
                        lambda sn, cfg, wo: True)
    monkeypatch.setattr(idh_service, "_sn_in_interface_claims",
                        lambda sn, code: True)
    monkeypatch.setattr(idh_service, "upload_test_log",
                        lambda *a, **k: "")
    fills = []
    monkeypatch.setattr(
        idh_service, "fill_results",
        lambda results, wo, code, test_type="": fills.append(results) or {"ok": True})
    monkeypatch.setattr(idh_service, "supersede_pending", lambda *a, **k: 0)
    monkeypatch.setattr(idh_service, "maybe_auto_release",
                        lambda *a, **k: None)

    task = _task("stopped", "aborted")
    task["steps"] = [
        {"step_name": "chip_check", "step_label": "芯片检查",
         "result": "pass", "message": "通过"},
    ]
    task["failed"] = 0

    idh_service.auto_fill_on_complete(task)

    item = fills[0][0]
    assert item["passed"] is False
    assert item["fail_items"] == ["测试被人工停止，未完成"]
    assert item["result"]["stop_reason"] == "aborted"
