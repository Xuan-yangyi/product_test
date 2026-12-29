"""接口循环 stop/resume 响应优化回归。

- stop/resume 请求线程只落状态（stopped/starting）立即返回；网络/SSH 清理进后台；
- 后台按顺序执行：abort test → 确认未烧录 → 释放 claim → 预取 claim →
  SN 占用 → 停心跳 → TFTP → 落最终状态；
- 确认失败/超时按“已烧录保留 claim”，不误释放；
- 并发/重复 stop、resume 幂等；outbox 落库，服务重启可补跑。
"""
from __future__ import annotations

import threading
import time

from backend.config import Config
from backend.services import idh_service
from backend.services.interface_loop import (
    InterfaceLoopManager, InterfaceLoopTask, _db, _outbox_add,
    ensure_tables,
)


def _make_task(**cfg):
    base = {
        "id": "t-resp",
        "station_ip": "192.168.66.12",
        "test_code": "TEST1234",
        "wo_no": "WO1",
        "current_device_sn": "DEV1",
        "claim_key": "DEV1",
        "last_passed_sn": "DEV0",
        "status": "running",
        "current_step": "checking_device",
        "current_test_id": "tid-1",
        "reserve_token": "tok-1",
        "stop_cleanup_state": "",
    }
    base.update(cfg)
    task = InterfaceLoopTask(None, base)

    class _Mgr:
        def get(self, task_id):
            return dict(task.cfg)

    task.manager = _Mgr()
    task._log = lambda msg: None
    return task


def _setup_db(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    ensure_tables()
    con = _db()
    try:
        con.execute(
            "INSERT INTO interface_loop_tasks(id, station_ip, status, "
            "current_device_sn, test_code, current_test_id, reserve_token) "
            "VALUES('t-resp','192.168.66.12','running','DEV1','TEST1234','tid-1','tok-1')")
        con.commit()
    finally:
        con.close()


def _no_bg_network(task, mocker):
    """给后台步骤装可控替身，默认全部成功返回。"""
    mocker.patch("backend.services.interface_loop.httpx.post")
    svc = mocker.Mock()
    svc.read_device_oem.return_value = {"sn1": "OTHER", "read_ok": True}
    mocker.patch("backend.services.interface_loop.get_oem_service",
                 return_value=svc)
    mocker.patch("backend.services.idh_service.sn_pool_release", return_value={})
    return svc


# ---------------------------------------------------------------- stop 快路径
def test_stop_returns_immediately_and_background_cleans_claims(
        tmp_path, mocker):
    _setup_db(tmp_path, mocker)
    _no_bg_network(task := _make_task(current_step="oem_fetch"), mocker)
    task._release_tftp = lambda: None
    rel = mocker.patch(
        "backend.services.idh_service.release_work_order_sn_claim")
    burn = mocker.patch.object(task, "_is_sn_burned", return_value=False)

    t0 = time.monotonic()
    out = task.stop()
    elapsed = time.monotonic() - t0

    assert elapsed < 0.5, f"stop 请求路径过慢: {elapsed:.3f}s"
    assert out["status"] == "stopped"
    assert out["message"] == "已停止（后台清理中）"

    task._wait_background(timeout=3)
    burn.assert_called_with("DEV1", read_timeout=1.0, exec_timeout=1.0)
    rel.assert_called_once_with("TEST1234", "DEV1", "t-resp")
    idh_service.sn_pool_release.assert_called_once()
    # 后台完成后写最终状态
    assert task.cfg["message"] == "已停止"
    assert task.cfg["stop_cleanup_state"] == "done:1"


def test_stop_background_order_and_confirmed_burned_keeps_claim(
        tmp_path, mocker):
    _setup_db(tmp_path, mocker)
    order = []
    _no_bg_network(task := _make_task(), mocker)

    class _Resp:
        status_code = 200

    task_httpx = mocker.patch(
        "backend.services.interface_loop.httpx.post",
        side_effect=lambda url, **k: order.append(("abort", url)) or _Resp())
    burn = mocker.patch.object(
        task, "_is_sn_burned", side_effect=lambda *a, **k: order.append("burn") or True)
    rel = mocker.patch(
        "backend.services.idh_service.release_work_order_sn_claim",
        side_effect=lambda *a: order.append("release_claim"))
    pool = mocker.patch(
        "backend.services.idh_service.sn_pool_release", return_value={})
    task._stop_dut_heartbeat = lambda **kw: order.append("heartbeat")
    task._release_tftp = lambda: order.append("tftp")
    orig_update = task._update

    def _update(**kw):
        if kw.get("message") == "已停止":
            order.append("final")
        orig_update(**kw)

    task._update = _update

    task.stop()
    task._wait_background(timeout=3)

    assert task_httpx.called
    assert order[0][0] == "abort"
    # 确认已烧录：不释放 claim、不调用 IDH sn_pool_release（保留 pool 占用）
    assert order[1:] == ["burn", "heartbeat", "tftp", "final"]
    rel.assert_not_called()
    pool.assert_not_called()
    # 已烧录时 token 不清空（DB/内存保留，供后续人工处置/续租语义一致）
    assert task.cfg.get("reserve_token") == "tok-1"


def test_stop_burn_check_timeout_or_error_keeps_claim(tmp_path, mocker):
    _setup_db(tmp_path, mocker)
    _no_bg_network(task := _make_task(), mocker)
    task._is_sn_burned = mocker.Mock(side_effect=RuntimeError("ssh timeout"))
    rel = mocker.patch(
        "backend.services.idh_service.release_work_order_sn_claim")
    task._release_tftp = lambda: None

    task.stop()
    task._wait_background(timeout=3)

    rel.assert_not_called()
    assert task.cfg["stop_cleanup_state"] == "done:1"
    task._log = lambda msg: None


def test_stop_is_idempotent_for_repeated_and_concurrent_clicks(
        tmp_path, mocker):
    _setup_db(tmp_path, mocker)
    _no_bg_network(task := _make_task(), mocker)
    task._release_tftp = lambda: None
    burn = mocker.patch.object(task, "_is_sn_burned", return_value=False)
    rel = mocker.patch(
        "backend.services.idh_service.release_work_order_sn_claim")

    results = []
    threads = [threading.Thread(target=lambda: results.append(task.stop()))
               for _ in range(3)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=2)
    task.stop()          # 清理完成后再次点击
    task._wait_background(timeout=3)

    assert len(results) == 3
    assert all(r["status"] == "stopped" for r in results)
    # 只执行一次后台清理/一次 claim 判定与释放
    assert burn.call_count == 1
    rel.assert_called_once()
    con = _db()
    try:
        rows = con.execute(
            "SELECT COUNT(*) FROM interface_loop_cleanup_outbox "
            "WHERE task_id='t-resp'").fetchone()[0]
    finally:
        con.close()
    assert rows == 1


def test_stop_release_claim_false_does_not_release_sn(tmp_path, mocker):
    _setup_db(tmp_path, mocker)
    _no_bg_network(task := _make_task(), mocker)
    task._release_tftp = lambda: None
    burn = mocker.patch.object(task, "_is_sn_burned", return_value=False)
    rel = mocker.patch(
        "backend.services.idh_service.release_work_order_sn_claim")

    task.stop(release_claim=False)
    task._wait_background(timeout=3)

    burn.assert_not_called()
    rel.assert_not_called()
    idh_service.sn_pool_release.assert_not_called()
    assert task.cfg["stop_cleanup_state"] == "done:0"


# ---------------------------------------------------------------- outbox
def test_pending_outbox_replayed_on_restart(tmp_path, mocker):
    _setup_db(tmp_path, mocker)
    _no_bg_network(task := _make_task(), mocker)
    payload = {
        "release_claim": True,
        "test_id": "tid-1",
        "device_sn": "DEV1",
        "claim_key": "DEV1",
        "test_code": "TEST1234",
        "station_ip": "192.168.66.12",
        "last_passed_sn": "DEV0",
        "reserve_token": "tok-1",
        "prefetched": None,
        "cfg": dict(task.cfg),
        "generation": 1,
    }
    _outbox_add("t-resp", "stop_cleanup", payload)
    con = _db()
    try:
        con.execute("UPDATE interface_loop_tasks SET status='stopped', "
                    "stop_cleanup_state='pending:1' WHERE id='t-resp'")
        con.commit()
    finally:
        con.close()

    burn = mocker.patch(
        "backend.services.interface_loop.InterfaceLoopTask._is_sn_burned",
        return_value=False)
    rel = mocker.patch(
        "backend.services.idh_service.release_work_order_sn_claim")
    mocker.patch(
        "backend.services.interface_loop.InterfaceLoopTask._release_tftp",
        lambda self: None)
    mocker.patch(
        "backend.services.interface_loop.InterfaceLoopTask"
        "._stop_dut_heartbeat", lambda self, **kw: None)

    mgr = object.__new__(InterfaceLoopManager)
    mgr._lock = threading.Lock()
    mgr._create_lock = threading.Lock()
    mgr._tasks = {}
    mgr._recover()
    # 等后台补跑结束
    for t in list(mgr._tasks.values()):
        t._wait_background(timeout=3)
    time.sleep(0.05)

    burn.assert_called()
    rel.assert_called_once_with("TEST1234", "DEV1", "t-resp")
    con = _db()
    try:
        st = con.execute(
            "SELECT status FROM interface_loop_cleanup_outbox "
            "WHERE task_id='t-resp'").fetchone()[0]
    finally:
        con.close()
    assert st == "done"


# ---------------------------------------------------------------- resume
def test_resume_returns_immediately_and_background_prepares(
        tmp_path, mocker):
    _setup_db(tmp_path, mocker)
    task = _make_task(status="stopped", last_result="fail",
                      current_step="failed")
    mocker.patch("backend.services.idh_service.fetch_work_order",
                 side_effect=lambda *a, **k: (time.sleep(0.2) or {
                     "test_options": {}, "oem_config": {}}))
    task._reset_failed_run = mocker.Mock()
    task._ensure_tftp = mocker.Mock()
    task._regenerate_oem_on_resume = mocker.Mock()
    task.start = mocker.Mock()

    t0 = time.monotonic()
    out = task.resume()
    elapsed = time.monotonic() - t0

    assert elapsed < 0.2
    assert out["status"] == "starting"
    task._wait_background(timeout=3)

    task._reset_failed_run.assert_called_once()
    task._ensure_tftp.assert_called_once()
    task._regenerate_oem_on_resume.assert_called_once()
    task.start.assert_called_once()


def test_resume_idempotent_while_background_running(tmp_path, mocker):
    _setup_db(tmp_path, mocker)
    task = _make_task(status="stopped", last_result="pass",
                      current_step="stopped")
    gate = threading.Event()
    calls = {"n": 0}

    def _fetch(*a, **k):
        calls["n"] += 1
        gate.wait(timeout=2)
        return {}

    mocker.patch("backend.services.idh_service.fetch_work_order",
                 side_effect=_fetch)
    task._ensure_tftp = mocker.Mock()
    task._regenerate_oem_on_resume = mocker.Mock()
    start_calls = []
    task.start = lambda **kw: start_calls.append(kw)

    r1 = task.resume()
    r2 = task.resume()
    assert r1["status"] == "starting" and r2["status"] == "starting"
    gate.set()
    task._wait_background(timeout=3)

    assert calls["n"] == 1
    assert len(start_calls) == 1


def test_resume_budget_rejection_stays_synchronous(tmp_path, mocker):
    _setup_db(tmp_path, mocker)
    task = _make_task(status="stopped", max_cycles=1, current_cycle=1)
    import pytest
    with pytest.raises(ValueError, match="已完成计划轮次"):
        task.resume()
    assert task.cfg["status"] == "stopped"


def test_idh_request_budget_throttles_context_override(tmp_path, mocker):
    """后台清理窗口内，IDH 请求超时与本地限流等待都被收紧且自动恢复。"""
    from backend.services import idh_service as idh
    cfg = {
        "enabled": True, "base_url": "http://idh-budget.test",
        "test_code": "TEST1234", "wo_no": "WO1", "timeout": 15,
        "rate_limit": {"max_requests": 1, "window_seconds": 10,
                       "max_wait_seconds": 5},
    }
    seen = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"code":0,"data":{}}'

    def fake_urlopen(req, timeout=None):
        seen["timeout"] = timeout
        return _Resp()

    idh._reset_rate_limit()
    mocker.patch.object(idh.urllib.request, "urlopen", fake_urlopen)
    try:
        with idh.request_budget(timeout=1.0, max_wait=0.5):
            idh._request(cfg, "GET", "/x")
        assert seen["timeout"] == 1.0
        idh._reset_rate_limit()
        idh._request(cfg, "GET", "/x")
        assert seen["timeout"] == 15.0

        # 限流等待被压到 0.05s：要么很快成功，要么立刻 RateLimited
        idh._reset_rate_limit()
        idh._throttle(cfg)
        t0 = time.monotonic()
        with idh.request_budget(timeout=1.0, max_wait=0.05):
            try:
                idh._request(cfg, "GET", "/x")
            except idh.IdhRateLimitedError:
                pass
        assert time.monotonic() - t0 < 0.5
    finally:
        idh._reset_rate_limit()


def test_read_device_oem_total_budget_bounds_ssh_exec(mocker):
    """read_device_oem 的 exec_timeout 覆盖建连+读 OEM 总耗时。"""
    from backend.services import oem_service

    class _SSH:
        def __init__(self):
            self.budget = None
            self.ended = False

        def connect(self, *a, **k):
            return True

        def begin_step_budget(self, t):
            self.budget = t

        def end_step_budget(self):
            self.ended = True

        def close(self):
            pass

    ssh = _SSH()
    mocker.patch.object(oem_service, "SSHClient", lambda: ssh)
    svc = object.__new__(oem_service.OemService)
    mocker.patch.object(
        svc, "_read_oem_fields_ex",
        side_effect=lambda s: (s.budget, True) and ({"DEVICE_SN": "DEV1"}, True))
    out = svc.read_device_oem("10.0.0.9", timeout=5, exec_timeout=1.0)
    assert out["sn1"] == "DEV1"
    assert ssh.budget is not None and 0 < ssh.budget <= 1.0
    assert ssh.ended is True


def test_is_sn_burned_hard_timeout_keeps_claim(mocker):
    """后台预算下回读超过 2s 时按已烧录保留 claim（不误释放）。"""
    import backend.services.interface_loop as il
    task = _make_task()

    class _Svc:
        def read_device_oem(self, *a, **k):
            time.sleep(3.0)
            return {"sn1": "OTHER", "read_ok": True}

    mocker.patch.object(il, "get_oem_service", lambda: _Svc())
    old = il.STOP_SN_CHECK_TIMEOUT
    il.STOP_SN_CHECK_TIMEOUT = 0.2
    try:
        t0 = time.monotonic()
        keep = task._is_sn_burned("DEV1", read_timeout=0.2, exec_timeout=0.2)
    finally:
        il.STOP_SN_CHECK_TIMEOUT = old
    assert keep is True
    assert time.monotonic() - t0 < 2.5


def test_stop_pool_release_matrix_burned_and_token(tmp_path, mocker):
    """_is_sn_burned × token 有无 四种组合：burned/不确定保留 pool 占用，未烧录才释放。"""
    results = {}
    for burned in (True, False):
        for has_tok in (True, False):
            case_dir = tmp_path / f"{burned}-{has_tok}"
            case_dir.mkdir()
            _setup_db(case_dir, mocker)
            tok = "tok-1" if has_tok else ""
            con = _db()
            try:
                con.execute(
                    "UPDATE interface_loop_tasks SET reserve_token=? "
                    "WHERE id='t-resp'", (tok,))
                con.commit()
            finally:
                con.close()
            task = _make_task(reserve_token=tok)
            _no_bg_network(task, mocker)
            task._release_tftp = lambda: None
            task._is_sn_burned = mocker.Mock(return_value=burned)
            pool = mocker.patch.object(
                idh_service, "sn_pool_release", return_value={})
            task.stop()
            task._wait_background(timeout=3)
            results[(burned, has_tok)] = (pool.call_count,
                                          str(task.cfg.get("reserve_token") or ""))
    assert results == {
        (True, True): (0, "tok-1"),
        (True, False): (0, ""),
        (False, True): (1, ""),
        (False, False): (0, ""),
    }


# ---------------------------------------------------------------- 重启恢复
def test_restart_restores_reserve_token_and_stop_keeps_when_burned(
        tmp_path, mocker):
    """重启后从 DB 行还原 _reserve_token；burned 时 stop 仍保留 pool 占用。"""
    _setup_db(tmp_path, mocker)
    row = dict(_db().execute(
        "SELECT * FROM interface_loop_tasks WHERE id='t-resp'").fetchone())
    task = InterfaceLoopTask(None, row)
    assert task._reserve_token == "tok-1"
    task._log = lambda msg: None
    task._is_sn_burned = mocker.Mock(return_value=True)
    task._release_tftp = lambda: None
    pool = mocker.patch.object(idh_service, "sn_pool_release", return_value={})

    class _Mgr:
        def get(self, tid):
            return dict(task.cfg)

    task.manager = _Mgr()
    task.stop()
    task._wait_background(timeout=3)
    pool.assert_not_called()
    assert task.cfg.get("reserve_token") == "tok-1"


def test_restart_resume_reuses_current_sn_without_reclaim_and_renews(
        tmp_path, mocker):
    """暂停任务重启后恢复：还原 _retry_item，复用 current_device_sn，不重新领号。"""
    _setup_db(tmp_path, mocker)
    task = _make_task(status="paused", last_result="fail",
                      current_step="waiting_retry",
                      current_device_sn="DEV1", reserve_token="tok-1")
    task._retry_item = None
    task._prefetched_item = None
    mocker.patch("backend.services.interface_loop.httpx.post")
    mocker.patch("backend.services.production.station_config.load",
                 return_value={"stations": []})
    mocker.patch.object(task, "_ensure_tftp", lambda: None)
    mocker.patch.object(task, "_write_oem_item", lambda item: None)
    mocker.patch.object(task, "start", lambda **kw: None)
    mocker.patch("backend.services.idh_service._work_order_claim_items",
                 return_value=[{"device_sn": "DEV1", "sn": "SN1",
                                "mac0": "M0", "mac1": "M1"}])
    claim = mocker.patch("backend.services.idh_service.sn_pool_claim",
                         return_value={"device_sn": "NEW", "reserve_token": "t2"})
    renew = mocker.patch("backend.services.idh_service.sn_pool_renew",
                         return_value={})

    task.resume()
    task._wait_background(timeout=3)

    assert task._retry_item and task._retry_item["device_sn"] == "DEV1"
    claim.assert_not_called()
    renew.assert_called_once_with("TEST1234", "DEV1", "tok-1")


def test_restart_resume_restores_prefetched_item(mocker):
    task = _make_task(status="paused", last_result="pass",
                      current_step="waiting_unplug",
                      current_device_sn="DEV2", last_passed_sn="DEV1",
                      reserve_token="tok-2")
    task._prefetched_item = None
    mocker.patch("backend.services.idh_service.get_work_order_snapshot",
                 return_value={"items": [
                     {"device_sn": "DEV2", "sn": "SN2",
                      "mac0": "M0", "mac1": "M1"}]})
    task._restore_inflight_item_on_resume()
    assert task._prefetched_item["device_sn"] == "DEV2"
    assert task._retry_item is None
