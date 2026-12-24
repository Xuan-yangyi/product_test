"""老化日志上传：结束/失败/超时上传到 IDH，URL 随结果回填。"""
import backend.services.idh_service as idh
from backend.config import Config


class DummyResp:
    status_code = 200
    text = ""

    def json(self):
        return {"code": 0, "data": {"url": "/uploads/production_logs/ABCD1234/SN1/x.txt"}}


class DummyClient:
    last = None

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, files=None, data=None):
        DummyClient.last = {"url": url, "files": files, "data": data}
        return DummyResp()


def _cfg():
    return {"enabled": True, "base_url": "http://idh.local", "wo_no": "WO1",
            "test_code": "ABCD1234", "auto_fill": True, "timeout": 15}


def test_upload_aging_log_combines_aging_and_syslog(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    (tmp_path / "aging_T1.log").write_text("aging line\n", encoding="utf-8")
    (tmp_path / "syslog_T1.log").write_text("sys log\n", encoding="utf-8")
    monkeypatch.setattr(idh, "_throttle", lambda: None)
    monkeypatch.setattr(idh.httpx, "Client", DummyClient)

    task = {"serial_number": "SN1", "test_id": "T1", "wo_no": "WO1",
            "test_code": "ABCD1234", "params": {}}
    url = idh.upload_aging_log(task, "timeout", cfg=_cfg())

    assert url == "/uploads/production_logs/ABCD1234/SN1/x.txt"
    call = DummyClient.last
    assert call["url"] == "http://idh.local/public/test/WO1/ABCD1234/log"
    assert call["data"]["sn"] == "SN1"
    assert call["data"]["reason"] == "timeout"
    assert call["data"]["test_type"] == "aging"
    filename, blob, content_type = call["files"]["file"]
    assert filename == "SN1_T1_timeout.txt"
    assert content_type == "text/plain"
    assert b"aging line" in blob and b"sys log" in blob


def test_upload_aging_log_without_logs_returns_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    monkeypatch.setattr(idh, "_throttle", lambda: None)
    task = {"serial_number": "SN1", "test_id": "T9", "params": {}}
    assert idh.upload_aging_log(task, "failed", cfg=_cfg()) == ""


def test_upload_aging_log_disabled_returns_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    (tmp_path / "aging_T1.log").write_text("x\n", encoding="utf-8")
    cfg = dict(_cfg(), enabled=False)
    task = {"serial_number": "SN1", "test_id": "T1", "params": {}}
    assert idh.upload_aging_log(task, "completed", cfg=cfg) == ""


def test_looks_like_timeout():
    assert idh._looks_like_timeout({"error_message": "老化测试监控超时（72小时）"})
    assert idh._looks_like_timeout({"steps": [{"step_name": "monitor_aging",
                                               "message": "timeout"}]})
    assert not idh._looks_like_timeout({"error_message": "AGING_FAIL"})
