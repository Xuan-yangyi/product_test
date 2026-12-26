"""老化失败/中断前的补归档。"""
import asyncio

from backend.services.test_manager import TestManager


def _manager():
    return object.__new__(TestManager)


def test_archive_aging_on_failure_before_monitor(monkeypatch):
    calls = []

    def fake_archive(test_id, **kwargs):
        calls.append((test_id, kwargs))
        return {"state": "partial"}

    monkeypatch.setattr("backend.services.aging_archive.archive_test", fake_archive)
    task = {
        "test_type": "se13_aging_test",
        "device_ip": "10.0.0.1",
        "_context": {},
    }
    asyncio.run(_manager()._archive_aging_if_missing(task, "t1"))
    assert calls and calls[0][0] == "t1"
    assert calls[0][1]["upload_idh"] is True
    assert task["_context"]["_archive_state"] == "partial"


def test_archive_skips_if_monitor_already_archived(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "backend.services.aging_archive.archive_test",
        lambda *a, **k: calls.append((a, k)) or {"state": "complete"})
    task = {"test_type": "se13_aging_test", "_context": {"_archive_state": "complete"}}
    asyncio.run(_manager()._archive_aging_if_missing(task, "t2"))
    assert calls == []


def test_failed_before_monitor_writes_placeholder_archive(tmp_path, monkeypatch):
    """上传/启动失败时还没有 aging 日志，也要落 meta 占位并更新 archive_state。"""
    import json
    from backend.config import Config
    from backend.services import aging_archive
    from backend.services.result_service import ResultService

    data = tmp_path / "data"; data.mkdir()
    log = tmp_path / "log"; log.mkdir()
    cfg = tmp_path / "cfg"; cfg.mkdir()
    monkeypatch.setattr(Config, "DATA_DIR", data)
    monkeypatch.setattr(Config, "LOG_DIR", log)
    monkeypatch.setattr(Config, "ATHENA2_ROOT", tmp_path)
    monkeypatch.setattr(Config, "CFG_DIR", cfg)
    monkeypatch.setattr(aging_archive, "CONFIG_PATH", cfg / "aging_history.json")
    (cfg / "aging_history.json").write_text(json.dumps({
        "enabled": True, "archive_dir": "data/aging_archive"}), encoding="utf-8")

    svc = ResultService()
    task = {
        "test_id": "tf1", "test_type": "se13_aging_test",
        "status": "failed", "product_model": "SE13",
        "serial_number": "SN1", "device_ip": "",
        "params": {"test_code": "AX4C35AZ", "wo_no": "WO1", "device_sn": "DSN1"},
        "steps": [{"step_name": "upload_aging_files", "result": "fail"}],
        "_context": {},
    }
    svc.save_test_result(task)
    asyncio.run(_manager()._archive_aging_if_missing(task, "tf1"))

    state = task["_context"].get("_archive_state")
    assert state == "partial"
    arch_dir = task["_context"].get("_archive_dir") or ""
    # 从 DB 读 archive_state
    detail = svc.get_test_detail("tf1")
    assert detail["archive_state"] == "partial"
    meta_files = list((tmp_path / "data" / "aging_archive").rglob("meta.json"))
    assert len(meta_files) == 1
    meta = json.loads(meta_files[0].read_text(encoding="utf-8"))
    assert meta["status"] == "failed"
    assert meta["analysis"]["level"] == "INCONCLUSIVE"
