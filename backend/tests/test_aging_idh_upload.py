"""老化历史 IDH 上传/补传测试（不访问真实 IDH）。"""
import json
import time

import pytest

from backend.config import Config
from backend.services import aging_archive, idh_service, result_service


DETAIL = {
    "test_id": "t1",
    "test_code": "AX4C35AZ",
    "wo_no": "HQSN20261225001-ZB",
    "serial_number": "HQDZTE0BFABBE0000",
    "device_sn": "HQDZTE0BFABBE0000",
    "product_model": "SE13",
    "status": "completed",
    "aging_time": 60,
    "loop": 0,
    "reboot": 0,
    "max_temp": 38.4,
    "avg_temp": 37.2,
    "module_summary": {"TPU": 9},
    "fail_items": [],
    "ai_level": "PASS",
    "archive_state": "complete",
    "ai_summary": "AI 结论：温升正常",
    "created_at": "2026-12-25T20:32:55",
    "finished_at": "2026-12-25T20:37:37",
}


class FakeResp:
    status_code = 200
    text = ""

    def json(self):
        return {"code": 0, "data": {"url": "http://idh.test/u/full.zip", "size": 10}}


class FakeClient:
    calls = []

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def post(self, url, files=None, data=None):
        FakeClient.calls.append({"url": url, "data": data})
        return FakeResp()


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(idh_service.Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(idh_service, "_load",
                        lambda: {"enabled": True, "base_url": "http://idh.test",
                                 "timeout": 5})
    monkeypatch.setattr(idh_service.httpx, "Client", FakeClient)
    archive_dir = tmp_path / "archive"
    archive_dir.mkdir()
    (archive_dir / "meta.json").write_text("{}", encoding="utf-8")
    (archive_dir / "aging_log.log.gz").write_bytes(b"aging")
    (archive_dir / "syslog.log.gz").write_bytes(b"syslog")
    monkeypatch.setattr(
        result_service.ResultService, "get_test_detail",
        lambda self, tid: {**DETAIL, "archive_dir": str(archive_dir)})
    monkeypatch.setattr(idh_service, "_aging_ai_summary",
                        lambda tid: "风险：温度偏高；建议检查风扇")

    def fake_zip(test_id, summary_only=False):
        p = tmp_path / f"{test_id}{'_summary' if summary_only else ''}.zip"
        p.write_bytes(b"PK\x03\x04test")
        return p

    monkeypatch.setattr(aging_archive, "zip_archive", fake_zip)
    FakeClient.calls = []


def test_upload_history_meta_and_file(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    captured = {}

    def fake_request(cfg, method, path, body=None):
        captured.update({"method": method, "path": path, "body": body})
        return {"code": 0, "data": {"history_id": "h1"}}

    monkeypatch.setattr(idh_service, "_request", fake_request)
    res = idh_service.upload_aging_history("t1", full=True)
    assert res["ok"] is True
    assert captured["path"] == "/public/test/AX4C35AZ/aging/history"
    assert captured["body"]["device_sn"] == "HQDZTE0BFABBE0000"
    assert captured["body"]["wo_no"] == "HQSN20261225001-ZB"
    assert captured["body"]["result"] == "pass"
    assert captured["body"]["archive_state"] == "complete"
    assert captured["body"]["ai_summary"] == "风险：温度偏高；建议检查风扇"
    assert FakeClient.calls[0]["data"]["kind"] == "full"
    assert "/aging/history/h1/file" in FakeClient.calls[0]["url"]
    assert not (tmp_path / "t1.zip").exists()  # 上传后清理临时包


def test_upload_failure_goes_outbox(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)

    def boom(cfg, method, path, body=None):
        raise RuntimeError("HTTP 404")

    monkeypatch.setattr(idh_service, "_request", boom)
    res = idh_service.upload_aging_history("t1", full=False)
    assert res["ok"] is False
    items = idh_service.outbox_status()
    assert len(items) == 1 and items[0]["test_id"] == "t1"
    assert items[0]["full"] is False


def test_outbox_retry_success_removes(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    idh_service.outbox_add("t1", False, "x")
    idh_service._outbox_update("t1", next_at=time.time() - 1)
    monkeypatch.setattr(idh_service, "upload_aging_history",
                        lambda tid, full: {"ok": True})
    out = idh_service.retry_aging_outbox(limit=5)
    assert out and out[0]["ok"] is True
    assert idh_service.list_outbox()["items"] == []


def test_outbox_retry_backoff(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    idh_service.outbox_add("t1", True, "x")
    idh_service._outbox_update("t1", next_at=time.time() - 1)
    monkeypatch.setattr(idh_service, "upload_aging_history",
                        lambda tid, full: {"ok": False, "error": "404"})
    idh_service.retry_aging_outbox(limit=5)
    items = idh_service.outbox_status()
    assert len(items) == 1
    assert items[0]["attempts"] == 1
    assert items[0]["next_at"] > time.time()


def test_large_archive_uses_meta_log_fallback(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    cfg = {"enabled": True, "base_url": "http://idh.test", "timeout": 5,
           "idh_file_max_mb": 1}
    monkeypatch.setattr(idh_service, "_load", lambda: cfg)
    captured = {}

    def fake_request(c, method, path, body=None):
        captured.update(body or {})
        return {"code": 0, "data": {"history_id": "h1"}}

    def fake_zip(test_id, summary_only=False):
        p = tmp_path / f"{test_id}{'_summary' if summary_only else ''}.zip"
        p.write_bytes(b"x" * (2 * 1024 * 1024))
        return p

    def fake_fallback(archive_dir, test_id):
        p = tmp_path / f"{test_id}_fallback.zip"
        p.write_bytes(b"small")
        return p

    monkeypatch.setattr(idh_service, "_request", fake_request)
    monkeypatch.setattr(aging_archive, "zip_archive", fake_zip)
    monkeypatch.setattr(idh_service, "_zip_aging_fallback", fake_fallback)
    res = idh_service.upload_aging_history("t1", full=True)
    assert res["ok"] is True
    assert res["fallback"] is True
    assert captured["archive_state"] == "partial"
    assert FakeClient.calls[0]["data"]["kind"] == "full"


def test_fallback_still_too_large_skips_without_outbox(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    cfg = {"enabled": True, "base_url": "http://idh.test", "timeout": 5,
           "idh_file_max_mb": 1}
    monkeypatch.setattr(idh_service, "_load", lambda: cfg)

    def fake_request(c, method, path, body=None):
        return {"code": 0, "data": {"history_id": "h1"}}

    def fake_zip(test_id, summary_only=False):
        p = tmp_path / f"{test_id}.zip"
        p.write_bytes(b"x" * (2 * 1024 * 1024))
        return p

    def fake_fallback(archive_dir, test_id):
        p = tmp_path / f"{test_id}_fallback.zip"
        p.write_bytes(b"x" * (2 * 1024 * 1024))
        return p

    monkeypatch.setattr(idh_service, "_request", fake_request)
    monkeypatch.setattr(aging_archive, "zip_archive", fake_zip)
    monkeypatch.setattr(idh_service, "_zip_aging_fallback", fake_fallback)
    res = idh_service.upload_aging_history("t1", full=True)
    assert res["ok"] is False and res["skipped"] is True
    assert res["reason"] == "file_skipped_size"
    assert FakeClient.calls == []
    assert idh_service.list_outbox()["items"] == []


def test_aging_history_result_uses_ai_level_risk(monkeypatch, tmp_path):
    """PASS_WITH_RISK / INCONCLUSIVE 必须按 risk 上报，不能当 PASS/FAIL。"""
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        result_service.ResultService, "get_test_detail",
        lambda self, tid: dict(DETAIL, ai_level="PASS_WITH_RISK"))
    captured = {}

    def fake_request(c, method, path, body=None):
        captured.update(body or {})
        return {"code": 0, "data": {"history_id": "h1"}}

    monkeypatch.setattr(idh_service, "_request", fake_request)
    assert idh_service.upload_aging_history("t1", full=False)["ok"] is True
    assert captured["result"] == "risk"

    monkeypatch.setattr(
        result_service.ResultService, "get_test_detail",
        lambda self, tid: dict(DETAIL, status="failed", ai_level="FAIL"))
    idh_service.upload_aging_history("t1", full=False)
    assert captured["result"] == "fail"


def test_upload_history_risk_level_maps_result_risk(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    detail = dict(DETAIL, ai_level="PASS_WITH_RISK")
    monkeypatch.setattr(result_service.ResultService, "get_test_detail",
                        lambda self, tid: detail)
    captured = {}

    def fake_request(c, method, path, body=None):
        captured.update(body or {})
        return {"code": 0, "data": {"history_id": "h1"}}

    monkeypatch.setattr(idh_service, "_request", fake_request)
    res = idh_service.upload_aging_history("t1", full=False)
    assert res["ok"] is True
    assert captured["result"] == "risk"
    assert captured["ai_level"] == "PASS_WITH_RISK"


def test_outbox_aging_detail_keeps_ai_and_archive(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    idh_service._enqueue(
        test_id="t1", sn="SN1", passed=False,
        detail={"test_id": "t1", "test_type": "aging"},
        wo_no="WO1", test_code="AX4C35AZ", test_type="aging")
    import sqlite3
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        row = con.execute(
            "SELECT payload_json FROM idh_outbox WHERE test_id='t1'").fetchone()
    finally:
        con.close()
    assert row is not None
    result = json.loads(row[0])["result"]
    assert result.get("ai_level") == "PASS"
    assert result.get("archive_state") == "complete"
