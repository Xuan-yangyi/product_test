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
    monkeypatch.setattr(result_service.ResultService, "get_test_detail",
                        lambda self, tid: dict(DETAIL))

    def fake_zip(test_id):
        p = tmp_path / f"{test_id}.zip"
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
    assert idh_service.outbox_status() == []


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
