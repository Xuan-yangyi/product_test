"""P1-4：IDH 回填 outbox 端到端用例（C-07 断网恢复 / C-09 超限降级 / C-10 dedupe / E-06 429/500/超时）。

用本地可编程 HTTP stub 模拟 IDH 公共接口（无需外网/真实 IDH），驱动
product_test 真实的 auto_fill_on_complete -> idh_outbox -> flush_outbox，
以及 upload_aging_history -> IdH 文件上传 的完整代码路径。

真实本地 IDH（127.0.0.1:8000）联调证据见 docs/idh-outbox-e2e-evidence-20261226.md。
"""
import json
import socket
import sqlite3
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.config import Config
from backend.services import idh_service as idh

WO_NO = "HQSN20261223001-ZB"
CODE = "VTEST234"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class IdhStub:
    """最小 IDH 公共接口模拟：结果按 test_id 幂等、可注入 429/500/慢响应。"""

    def __init__(self, port: int = 0):
        self.mode = "ok"       # ok | 429 | 500 | slow
        self.retry_after = 2
        self.slow_seconds = 2.0
        self.records = {}      # (test_type, test_id) -> payload
        self.aging_history = {}
        self.requests = []
        self.dedupe_hits = 0
        self._srv = ThreadingHTTPServer(("127.0.0.1", port), self._handler_cls())
        self.port = self._srv.server_address[1]
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        if self._srv is not None:
            self._srv.shutdown()
            self._srv.server_close()
            self._srv = None

    def _handler_cls(self):
        outer = self

        class _H(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, obj, headers=None):
                body = json.dumps(obj, ensure_ascii=False).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except BrokenPipeError:
                    pass

            def do_GET(self):
                outer.requests.append(("GET", self.path, b""))
                self._send(200, {"code": 0, "data": {"items": list(outer.aging_history.values())}})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                outer.requests.append(("POST", self.path, raw))
                if outer.mode == "429":
                    self._send(429, {"detail": {"code": 3002, "message": "请求过于频繁"}},
                               {"Retry-After": str(outer.retry_after)})
                    return
                if outer.mode == "500":
                    self._send(500, {"detail": {"message": "mock internal error"}})
                    return
                if outer.mode == "slow":
                    time.sleep(outer.slow_seconds)
                if "/aging/history" in self.path:
                    if "/file" in self.path:
                        self._send(200, {"code": 0, "data": {"url": "/uploads/x.zip", "size": len(raw)}})
                    else:
                        body = json.loads(raw or b"{}")
                        tid = body.get("test_id", "")
                        hid = outer.aging_history.get(tid, {}).get("history_id") or f"h-{tid}"
                        outer.aging_history[tid] = {**outer.aging_history.get(tid, {}), **body,
                                                    "history_id": hid}
                        self._send(200, {"code": 0, "data": {"history_id": hid}})
                    return
                body = json.loads(raw or b"{}")
                results = body.get("results") or []
                batch_type = body.get("test_type") or ""
                deduped = 0
                for item in results:
                    result = item.get("result") or {}
                    tid = result.get("test_id", "")
                    ttype = item.get("test_type") or batch_type or "interface"
                    key = (ttype, tid)
                    if key in outer.records:
                        deduped += 1
                        outer.dedupe_hits += 1
                    outer.records[key] = item
                self._send(200, {"code": 0, "message": "ok",
                                 "data": {"updated": len(results), "deduped": deduped}})

        return _H


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    idh._reset_rate_limit()
    state = {"cfg": None}

    def load():
        return dict(state["cfg"])

    monkeypatch.setattr(idh, "_load", load)
    monkeypatch.setattr(idh, "_sn_in_work_order", lambda *a, **k: True)
    monkeypatch.setattr(idh, "_sn_in_interface_claims", lambda *a, **k: True)
    monkeypatch.setattr(idh, "upload_device_identity", lambda *a, **k: {"item": {}})
    monkeypatch.setattr(idh, "upload_test_log", lambda *a, **k: "")
    yield state
    idh._reset_rate_limit()


def set_cfg(env, base_url, timeout=2):
    env["cfg"] = {
        "enabled": True, "base_url": base_url, "wo_no": WO_NO, "test_code": CODE,
        "auto_fill": True, "line": "SM13", "timeout": timeout, "idh_file_max_mb": 500,
        "rate_limit": {"max_requests": 100, "window_seconds": 60, "max_wait_seconds": 0},
    }
    idh._reset_rate_limit()


def make_task(tid, sn="VTSN26122300001"):
    return {
        "test_id": tid, "status": "completed", "test_type": "se13_interface_test",
        "product_model": "SM13", "serial_number": sn, "total_steps": 2,
        "passed": 2, "failed": 0, "skipped": 0, "duration_seconds": 1.5,
        "params": {"wo_no": WO_NO, "test_code": CODE},
        "steps": [{"step_name": "chip_check", "step_label": "芯片检查",
                   "result": "pass", "message": ""}],
    }


def _outbox_rows(tid):
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"))
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(
            "SELECT id, status, attempts, last_error, next_retry_at FROM idh_outbox "
            "WHERE test_id=?", (tid,))]
    finally:
        con.close()


def _set_due(tid):
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"))
    try:
        con.execute("UPDATE idh_outbox SET next_retry_at='2000-01-01 00:00:00' WHERE test_id=?",
                    (tid,))
        con.commit()
    finally:
        con.close()


# ---------------- C-07 断网恢复回填 ----------------

def test_c07_offline_then_recover_flush(env):
    port = _free_port()
    set_cfg(env, f"http://127.0.0.1:{port}")  # 无监听端口 = 断网
    tid = "c07-t1"
    assert idh.auto_fill_on_complete(make_task(tid)) is None
    rows = _outbox_rows(tid)
    assert len(rows) == 1 and rows[0]["status"] == "pending"
    assert "无法连接 IDH" in (rows[0]["last_error"] or "")

    stub = IdhStub(port)
    try:
        _set_due(tid)
        res = idh.flush_outbox(force=False)
        assert res["sent"] == 1 and res["failed"] == 0
        assert _outbox_rows(tid)[0]["status"] == "sent"
        assert len(stub.records) == 1
        assert (("interface", tid) in stub.records)
    finally:
        stub.stop()


# ---------------- C-10 同 test_id 重复上报（幂等 dedupe） ----------------

def test_c10_same_test_id_dedupe(env):
    stub = IdhStub()
    try:
        set_cfg(env, stub.url)
        tid = "c10-t1"
        idh.auto_fill_on_complete(make_task(tid))         # 第 1 次
        idh.auto_fill_on_complete(make_task(tid))         # 第 2 次（同 test_id）
        assert len(stub.records) == 1
        assert stub.dedupe_hits == 1                      # 第 2 次走 IDH 幂等

        # 老化历史元数据同 test_id 重复上传也只保留一条
        detail = {
            "test_id": tid, "test_code": CODE, "wo_no": WO_NO, "serial_number": "VTSN26122300001",
            "device_sn": "VTSN26122300001", "product_model": "SM13", "status": "completed",
            "aging_time": 60, "loop": 0, "reboot": 0, "max_temp": 39.0, "avg_temp": 38.0,
            "module_summary": {"TPU": 2}, "fail_items": [], "ai_level": "INCONCLUSIVE",
            "archive_state": "complete", "archive_dir": "",
        }
        from backend.services import result_service as rs
        mp = pytest.MonkeyPatch()
        try:
            mp.setattr(rs.ResultService, "get_test_detail",
                       lambda self, tid2: dict(detail))
            mp.setattr(idh, "_aging_ai_summary", lambda tid2: "")
            zp = Config.DATA_DIR / "tiny.zip"
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("meta.json", "{}")
            from backend.services import aging_archive
            mp.setattr(aging_archive, "zip_archive",
                       lambda tid2, summary_only=False: zp)
            r1 = idh.upload_aging_history(tid, full=False)
            r2 = idh.upload_aging_history(tid, full=False)
            assert r1.get("history_id") == r2.get("history_id")
            assert len(stub.aging_history) == 1
            meta_posts = [p for (m, p, b) in stub.requests
                          if m == "POST" and p.endswith("/aging/history")]
            assert len(meta_posts) == 2  # 两次都发了，但 IDH 侧按 test_id 幂等
        finally:
            mp.undo()
    finally:
        stub.stop()


# ---------------- C-09 超限降级 / 精简包仍超限 ----------------

def test_c09_oversized_archive_fallback_partial(env, monkeypatch):
    stub = IdhStub()
    try:
        set_cfg(env, stub.url)
        env["cfg"]["idh_file_max_mb"] = 0.001   # 1KB 上限，模拟 500MB 护栏
        from backend.services import aging_archive, result_service as rs
        big = Config.DATA_DIR / "big.zip"
        big.write_bytes(b"x" * 5000)
        small = Config.DATA_DIR / "small.zip"
        small.write_bytes(b"x" * 50)
        monkeypatch.setattr(rs.ResultService, "get_test_detail",
                            lambda self, tid: {"test_id": tid, "test_code": CODE,
                                               "wo_no": WO_NO, "serial_number": "VTSN26122300001",
                                               "device_sn": "VTSN26122300001",
                                               "status": "completed", "ai_level": "INCONCLUSIVE",
                                               "archive_state": "complete", "archive_dir": ""})
        monkeypatch.setattr(idh, "_aging_ai_summary", lambda tid: "")
        monkeypatch.setattr(aging_archive, "zip_archive", lambda tid, summary_only=False: big)
        monkeypatch.setattr(idh, "_zip_aging_fallback", lambda d, tid: small)
        res = idh.upload_aging_history("c09-t1", full=True)
        assert res["ok"] is True and res["fallback"] is True
        assert stub.aging_history["c09-t1"]["archive_state"] == "partial"
        assert idh.list_outbox()["items"] == []          # 降级成功，不进 outbox
    finally:
        stub.stop()


def test_c09_fallback_still_over_limit_skips_without_outbox(env, monkeypatch):
    stub = IdhStub()
    try:
        set_cfg(env, stub.url)
        env["cfg"]["idh_file_max_mb"] = 0.001
        from backend.services import aging_archive, result_service as rs
        big = Config.DATA_DIR / "big.zip"
        big.write_bytes(b"x" * 5000)
        fb = Config.DATA_DIR / "fallback.zip"
        fb.write_bytes(b"y" * 5000)
        monkeypatch.setattr(rs.ResultService, "get_test_detail",
                            lambda self, tid: {"test_id": tid, "test_code": CODE,
                                               "wo_no": WO_NO, "serial_number": "VTSN26122300001",
                                               "device_sn": "VTSN26122300001",
                                               "status": "completed", "ai_level": "INCONCLUSIVE",
                                               "archive_state": "complete", "archive_dir": ""})
        monkeypatch.setattr(idh, "_aging_ai_summary", lambda tid: "")
        monkeypatch.setattr(aging_archive, "zip_archive", lambda tid, summary_only=False: big)
        monkeypatch.setattr(idh, "_zip_aging_fallback", lambda d, tid: fb)
        res = idh.upload_aging_history("c09-t2", full=True)
        assert res["ok"] is False and res.get("skipped") is True
        assert res.get("reason") == "file_skipped_size"
        assert idh.outbox_status() == []                 # 不重试、不写 outbox
        assert stub.aging_history["c09-t2"]["archive_state"] == "partial"
        # 仅元数据 POST，没有文件 POST
        file_posts = [p for (m, p, b) in stub.requests if "/file" in p]
        assert file_posts == []
    finally:
        stub.stop()


# ---------------- E-06 429 / 500 / 超时 ----------------

def test_e06_429_deferred_then_recover(env):
    stub = IdhStub()
    try:
        set_cfg(env, stub.url)
        stub.mode = "429"
        stub.retry_after = 2
        tid = "e06-429"
        assert idh.auto_fill_on_complete(make_task(tid)) is None
        assert _outbox_rows(tid)[0]["status"] == "pending"

        _set_due(tid)
        assert idh.flush_outbox(force=False)["deferred"] == 1
        row = _outbox_rows(tid)[0]
        assert row["status"] == "pending" and row["attempts"] == 0
        assert row["next_retry_at"] > "2020-01-01"

        # 冷却期内即使到期也会继续延后（不累计 attempts）
        stub.mode = "ok"
        _set_due(tid)
        assert idh.flush_outbox(force=False)["deferred"] == 1
        assert _outbox_rows(tid)[0]["attempts"] == 0

        # 冷却到期后补传成功
        idh._rate_state(env["cfg"]).blocked_until = 0
        _set_due(tid)
        assert idh.flush_outbox(force=False)["sent"] == 1
        assert _outbox_rows(tid)[0]["status"] == "sent"
        assert idh.list_outbox()["dead"] == 0
    finally:
        stub.stop()


def test_e06_500_backoff_no_dead_then_recover(env):
    stub = IdhStub()
    try:
        set_cfg(env, stub.url)
        stub.mode = "500"
        tid = "e06-500"
        t0 = time.monotonic()
        assert idh.auto_fill_on_complete(make_task(tid)) is None
        assert time.monotonic() - t0 < 3.0           # 不阻塞测试主流程
        for expect_attempts in (1, 2):
            _set_due(tid)
            r = idh.flush_outbox(force=False)
            assert r["failed"] == 1
            row = _outbox_rows(tid)[0]
            assert row["status"] == "pending" and row["attempts"] == expect_attempts
        assert idh.list_outbox()["dead"] == 0

        stub.mode = "ok"
        _set_due(tid)
        assert idh.flush_outbox(force=False)["sent"] == 1
        assert _outbox_rows(tid)[0]["status"] == "sent"
        assert idh.list_outbox()["dead"] == 0
    finally:
        stub.stop()


def test_e06_timeout_backoff_then_recover(env):
    stub = IdhStub()
    try:
        set_cfg(env, stub.url, timeout=1)
        stub.mode = "slow"
        stub.slow_seconds = 2.0
        tid = "e06-timeout"
        t0 = time.monotonic()
        assert idh.auto_fill_on_complete(make_task(tid)) is None
        elapsed = time.monotonic() - t0
        assert elapsed < 3.0
        row = _outbox_rows(tid)[0]
        assert row["status"] == "pending" and row["attempts"] == 0
        assert "timed out" in (row["last_error"] or "")

        _set_due(tid)
        r = idh.flush_outbox(force=False)
        assert r["failed"] == 1
        row = _outbox_rows(tid)[0]
        assert row["status"] == "pending" and row["attempts"] == 1
        assert idh.list_outbox()["dead"] == 0

        stub.mode = "ok"
        _set_due(tid)
        assert idh.flush_outbox(force=False)["sent"] == 1
        assert _outbox_rows(tid)[0]["status"] == "sent"
    finally:
        stub.stop()


# ---------------- P1-3 blocked/dead 处置（discard） ----------------

def test_p1_3_discard_blocked_only(env):
    from backend.config import Config as C
    import sqlite3
    con = sqlite3.connect(str(C.DATA_DIR / "results.db"))
    con.execute("""CREATE TABLE IF NOT EXISTS idh_outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT, test_id TEXT, sn TEXT,
        payload_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, next_retry_at TEXT,
        created_at TEXT, updated_at TEXT)""")
    con.execute("""INSERT INTO idh_outbox(test_id,sn,payload_json,status,attempts,last_error)
        VALUES('identity:6AAN2NJJ:DEV1','DEV1','{}','blocked',0,'SN 已存在'),
              ('identity:6AAN2NJJ:DEV2','DEV2','{}','blocked',0,'MAC 地址已存在'),
              ('t-pending','SN9','{}','pending',0,'')""")
    con.commit(); con.close()

    before = idh.list_outbox()
    assert before["blocked"] == 2 and before["pending"] == 1

    out = idh.discard_outbox(sn="DEV1")
    assert out["discarded"] == 1
    after = idh.list_outbox()
    assert after["blocked"] == 1 and after["discarded"] == 1 and after["pending"] == 1

    # pending 不允许不带 ids 批量丢弃（断网待补传结果不能误删）
    with pytest.raises(ValueError):
        idh.discard_outbox(status="pending")
    # 显式 ids 可以丢弃确认无效的 pending（例如旧远程 IDH 的过期身份记录）
    con = sqlite3.connect(str(C.DATA_DIR / "results.db"))
    pid = con.execute("SELECT id FROM idh_outbox WHERE test_id='t-pending'").fetchone()[0]
    con.close()
    o = idh.discard_outbox(ids=[pid], status="pending")
    assert o["discarded"] == 1

    # 批量丢剩下 blocked，不影响 pending
    out2 = idh.discard_outbox(status="blocked")
    assert out2["discarded"] == 1
    after2 = idh.list_outbox()
    assert after2["blocked"] == 0 and after2["discarded"] == 3 and after2["pending"] == 0


def test_p1_3_blocked_then_unbind_force_retry_still_works(env):
    """解绑后 force 补传 blocked 成功；丢弃是不删除、可审计的终态。"""
    stub = IdhStub()
    try:
        set_cfg(env, stub.url)
        oid = idh._enqueue_identity(
            [{"device_sn": "DEV1", "sn": "SN1"}], WO_NO, CODE,
            "IDH 返回错误：SN 已存在: SN1（Device SN OLD）", blocked=True)
        assert oid
        assert idh.list_outbox()["blocked"] == 1
        # 未解绑前自动 flush 不处理 blocked
        assert idh.flush_outbox(force=False)["sent"] == 0
        # 解绑后人工 force 补传成功
        r = idh.flush_outbox(force=True)
        assert r["sent"] == 1
        row = [i for i in idh.list_outbox()["items"] if i["id"] == oid][0]
        assert row["status"] == "sent"
    finally:
        stub.stop()
