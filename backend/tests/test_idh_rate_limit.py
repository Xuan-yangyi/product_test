"""IDH 限流：本地窗口等待、429 延后、outbox 延后重试不记失败。"""
import sqlite3
import time
import urllib.error

import pytest

from backend.config import Config
from backend.services import idh_service as idh


@pytest.fixture(autouse=True)
def _reset():
    idh._reset_rate_limit()
    yield
    idh._reset_rate_limit()


def _cfg(**kw):
    cfg = {
        "enabled": True,
        "base_url": "http://idh-rate.test",
        "test_code": "ABCD1234",
        "wo_no": "WO1",
        "timeout": 5,
        "rate_limit": {"max_requests": 1, "window_seconds": 0.3,
                       "max_wait_seconds": 0.05},
    }
    cfg.update(kw)
    return cfg


def test_throttle_raises_rate_limited_when_wait_too_long():
    cfg = _cfg()
    idh._throttle(cfg)
    t0 = time.monotonic()
    with pytest.raises(idh.IdhRateLimitedError) as e:
        idh._throttle(cfg)
    assert time.monotonic() - t0 < 0.5
    assert getattr(e.value, "retry_after", 0) > 0


def test_throttle_waits_when_within_max_wait():
    cfg = _cfg(
        rate_limit={"max_requests": 1, "window_seconds": 0.2,
                    "max_wait_seconds": 1.0},
    )
    idh._throttle(cfg)
    t0 = time.monotonic()
    idh._throttle(cfg)
    assert time.monotonic() - t0 >= 0.15


def test_request_429_marks_cooldown_and_raises_rate_limited(monkeypatch):
    cfg = _cfg()
    headers = {"Retry-After": "7"}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(
            req.full_url, 429, "Too Many Requests", headers, None)

    monkeypatch.setattr(idh.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(idh.IdhRateLimitedError) as e:
        idh._request(cfg, "POST", "/public/test/ABCD1234/sn", {})
    assert abs(e.value.retry_after - 7.0) < 0.01
    # 之前的请求令牌仍在窗口内；冷却也应已生效
    state = idh._rate_state(cfg)
    assert state.blocked_until > time.monotonic()


def test_flush_outbox_defers_rate_limited_row_without_attempts(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    cfg = _cfg(rate_limit={"max_requests": 1, "window_seconds": 60,
                           "max_wait_seconds": 0})
    mocker.patch.object(idh, "_load", return_value=cfg)
    # 占满令牌，flush_outbox 内部 max_wait=0 会立刻抛 IdhRateLimitedError
    idh._throttle(cfg)
    oid = idh._enqueue(
        test_id="t1", sn="SN1", passed=True, detail={},
        wo_no="WO1", test_code="ABCD1234", test_type="interface")
    # 让该行立即到期
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        con.execute("UPDATE idh_outbox SET next_retry_at='2000-01-01 00:00:00' "
                    "WHERE id=?", (oid,))
        con.commit()
    finally:
        con.close()

    res = idh.flush_outbox(force=False)

    assert res["ok"] is True
    assert res["deferred"] == 1
    assert res["sent"] == 0 and res["failed"] == 0
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        row = con.execute(
            "SELECT status, attempts, next_retry_at FROM idh_outbox WHERE id=?",
            (oid,)).fetchone()
    finally:
        con.close()
    assert row[0] == "pending"
    assert row[1] == 0          # 限流不累计失败次数
    assert row[2] > "2000-01-01 00:00:00"


def test_upload_log_failure_queues_log_row_and_flush_sends_it(
        tmp_path, monkeypatch, mocker):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    (tmp_path / "syslog_T1.log").write_text("syslog\n", encoding="utf-8")
    cfg = _cfg()
    mocker.patch.object(idh, "_load", return_value=cfg)
    task = {"test_id": "T1", "serial_number": "SN1", "wo_no": "WO1",
            "test_code": "ABCD1234", "params": {}}

    # 第一次上传抛限流，日志应入 outbox 而不是丢失
    monkeypatch.setattr(idh, "_upload_test_log_once",
                        lambda *a, **k: (_ for _ in ()).throw(
                            idh.IdhRateLimitedError("busy", retry_after=1)))
    assert idh.upload_test_log(task, "interface", "failed", cfg=cfg) == ""

    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        row = con.execute(
            "SELECT id, test_id, payload_json, status FROM idh_outbox").fetchone()
    finally:
        con.close()
    assert row is not None
    assert row[2].find('"kind": "log"') >= 0
    assert row[3] == "pending"

    # flush 时日志上传恢复正常，应标记 sent
    monkeypatch.setattr(idh, "_upload_test_log_once", lambda *a, **k: "/log/1")
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        con.execute("UPDATE idh_outbox SET next_retry_at='2000-01-01 00:00:00'")
        con.commit()
    finally:
        con.close()
    res = idh.flush_outbox(force=False)
    assert res["sent"] == 1
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        assert con.execute("SELECT status FROM idh_outbox WHERE id=?",
                           (row[0],)).fetchone()[0] == "sent"
    finally:
        con.close()


def test_rate_limit_config_merge_and_validation():
    cfg = idh._load()
    assert cfg["rate_limit"]["max_requests"] == 25
    out = idh._norm_rate_limit({"max_requests": 10}, {"max_requests": 25,
                                                     "window_seconds": 60,
                                                     "max_wait_seconds": 5})
    assert out["max_requests"] == 10
    assert out["window_seconds"] == 60
    with pytest.raises(ValueError):
        idh._norm_rate_limit({"max_requests": 0})
    with pytest.raises(ValueError):
        idh._norm_rate_limit({"max_wait_seconds": -1})


def test_rate_limit_is_per_platform_bucket():
    """不同产测平台地址各自计算配额，一个平台 429 不影响另一个平台。"""
    cfg_a = _cfg(base_url="http://idh-a.test")
    cfg_b = _cfg(base_url="http://idh-b.test")
    idh._throttle(cfg_a)
    # A 的第二发被限流
    with pytest.raises(idh.IdhRateLimitedError):
        idh._throttle(cfg_a)
    # B 不受影响，立即拿到令牌
    idh._throttle(cfg_b)


def test_concurrent_throttle_queues_without_exception():
    """多工位并发：窗口满时排队等待，等待足够长时全部成功，不再直接抛异常。"""
    import threading

    cfg = _cfg(
        rate_limit={"max_requests": 2, "window_seconds": 0.1,
                    "max_wait_seconds": 3.0},
    )
    errors = []
    done = []

    def worker(i):
        try:
            idh._throttle(cfg)
            done.append(i)
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    assert not errors
    assert len(done) == 8
