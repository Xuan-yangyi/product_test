"""skip 可见性：整机标签、跳过项列表、IDH 字段、AI 汇总。"""
import sqlite3
from datetime import datetime

from backend.config import Config
from backend.services import ai_service, idh_service
from backend.services.test_manager import TestManager


def _task_with_skips():
    now = datetime.now()
    return {
        "test_id": "t-skip",
        "test_type": "se13_interface_test",
        "product_model": "SE13",
        "status": "completed",
        "created_at": now,
        "finished_at": now,
        "steps": [
            {"step_name": "chip_type_check", "step_label": "芯片型号检查",
             "result": "pass", "message": "通过"},
            {"step_name": "hdmi_camera_check", "step_label": "HDMI自动识别",
             "result": "skip", "message": "接口循环无人值守，跳过 HDMI 相机检查"},
            {"step_name": "set_interface_flag", "step_label": "设置接口标志",
             "result": "pass", "message": "通过"},
        ],
    }


def test_task_stats_exposes_result_label_and_skipped_items():
    task = _task_with_skips()

    TestManager._apply_task_stats(task, "completed")

    assert task["skipped"] == 1
    assert task["result_label"] == "PASS（含跳过 1 项）"
    assert task["skipped_items"] == [{
        "step_name": "hdmi_camera_check",
        "step_label": "HDMI自动识别",
        "message": "接口循环无人值守，跳过 HDMI 相机检查",
    }]


def test_task_stats_plain_pass_without_skip():
    task = _task_with_skips()
    task["steps"] = [s for s in task["steps"] if s["result"] != "skip"]

    TestManager._apply_task_stats(task, "completed")

    assert task["result_label"] == "PASS"
    assert task["skipped_items"] == []


def _patch_idh(monkeypatch):
    monkeypatch.setattr(idh_service, "_load", lambda: {
        "enabled": True, "base_url": "http://idh.example", "auto_fill": True,
        "wo_no": "WO1", "test_code": "AX4C35AZ", "line": "SE13",
    })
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
    monkeypatch.setattr(idh_service, "maybe_auto_release", lambda *a, **k: None)
    return fills


def test_idh_fill_carries_skipped_count_and_items(monkeypatch):
    fills = _patch_idh(monkeypatch)
    task = _task_with_skips()
    task["serial_number"] = "SN1"
    task["params"] = {"wo_no": "WO1", "test_code": "AX4C35AZ"}
    TestManager._apply_task_stats(task, "completed")

    idh_service.auto_fill_on_complete(task)

    detail = fills[0][0]["result"]
    assert detail["skipped"] == 1
    assert detail["skipped_items"] == [{
        "step_name": "hdmi_camera_check",
        "step_label": "HDMI自动识别",
        "message": "接口循环无人值守，跳过 HDMI 相机检查",
    }]


def test_ai_prompt_names_skipped_items(monkeypatch):
    svc = object.__new__(ai_service.AiService)
    monkeypatch.setattr(svc, "_get_test_meta",
                        lambda test_id: ("se13_interface_test", "SE13"))
    monkeypatch.setattr(svc, "_get_skipped_items",
                        lambda test_id: [
                            {"step_label": "HDMI自动识别",
                             "message": "接口循环无人值守，跳过 HDMI 相机检查"}
                        ])

    prompt = svc._build_analysis_prompt("", "", "t-skip")

    assert "跳过项" in prompt
    assert "HDMI自动识别" in prompt
    assert "跳过 HDMI 相机检查" in prompt


def test_ai_reads_skipped_items_from_db(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "ATHENA2_ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    con = sqlite3.connect(tmp_path / "data" / "results.db")
    con.execute("CREATE TABLE web_test_step_results "
                "(test_id TEXT, step_name TEXT, step_label TEXT, "
                "result TEXT, message TEXT)")
    con.execute("INSERT INTO web_test_step_results VALUES "
                "('t1','hdmi_camera_check','HDMI自动识别','skip','人工跳过，未验证')")
    con.commit()
    con.close()

    items = ai_service.AiService._get_skipped_items("t1")

    assert items == [{"step_name": "hdmi_camera_check",
                      "step_label": "HDMI自动识别",
                      "message": "人工跳过，未验证"}]
