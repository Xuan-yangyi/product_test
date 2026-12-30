"""接口循环：计划轮次用完后不得再「领号→烧板→立即停」。

现场：max_cycles=1 的任务跑完一轮进入 stopped/done，UI 再点恢复，
任务先领下一个号并烧进板子，然后才因 cycle>=max_cycles 停止 →
板上 Device SN 变成没测过的号，identity 还回传了一条「有身份无测试」。
"""
import threading

import pytest

from backend.services.interface_loop import InterfaceLoopTask


def _task(max_cycles=1, cycle=1, status="stopped", step="done"):
    t = object.__new__(InterfaceLoopTask)
    t.task_id = "t1"
    t.cfg = {"station_ip": "192.168.1.9", "test_type": "se13_interface_test",
             "product_model": "SE13", "max_cycles": max_cycles,
             "current_cycle": cycle, "status": status, "current_step": step,
             "test_code": "AX4C35AZ"}
    t._stop = threading.Event()
    t._pause = threading.Event()
    t._resume = threading.Event()
    t._resume.set()
    t._stop_requested = False
    t._thread = None
    t._tftp_allow_ident = None
    t._logs = []
    t._log = lambda msg: t._logs.append(msg)
    t._updates = []
    t._update = lambda **kw: (t.cfg.update(kw), t._updates.append(kw))
    return t


# ------------------------------------------------------------------ resume
def test_resume_rejected_when_budget_used_up():
    t = _task(max_cycles=1, cycle=1)
    with pytest.raises(ValueError, match="已完成计划轮次"):
        t.resume()
    # 被拒时不能动 OEM / 不能改状态
    assert t.cfg["status"] == "stopped"
    assert not t._updates


def test_resume_allowed_with_higher_max_cycles(monkeypatch):
    t = _task(max_cycles=1, cycle=1)
    monkeypatch.setattr(t, "refresh_work_order", lambda: None)
    monkeypatch.setattr(t, "refresh_station_config", lambda: False)
    monkeypatch.setattr(t, "_ensure_tftp", lambda: None)
    monkeypatch.setattr(t, "_regenerate_oem_on_resume", lambda: None)
    started = {"n": 0}
    monkeypatch.setattr(t, "start",
                        lambda message="": started.__setitem__("n", started["n"] + 1))
    t.manager = type("M", (), {"get": lambda self, tid: None})()
    t.resume_sync(max_cycles=3)
    assert t.cfg["max_cycles"] == 3
    assert started["n"] == 1


def test_resume_max_cycles_must_exceed_cycle():
    t = _task(max_cycles=1, cycle=2)
    with pytest.raises(ValueError, match="必须大于已完成轮次"):
        t.resume(max_cycles=2)


def test_resume_invalid_max_cycles_rejected():
    t = _task(max_cycles=1, cycle=1)
    with pytest.raises(ValueError, match="正整数"):
        t.resume(max_cycles="abc")


# ------------------------------------------------------------------ start
def test_start_rejected_when_budget_used_up():
    t = _task(max_cycles=1, cycle=1)
    t._thread = None
    with pytest.raises(ValueError, match="已完成计划轮次"):
        t.start()


def test_start_allowed_with_room(monkeypatch):
    t = _task(max_cycles=2, cycle=1)
    t._thread = None
    monkeypatch.setattr(t, "_lease_acquire_or_block", lambda: False)
    t.start()          # 租约拿不到直接返回，不触发预算异常
    assert t.cfg["status"] == "stopped"


# ------------------------------------------------------------------ _run
def test_run_stops_before_claim_when_budget_exhausted(monkeypatch):
    t = _task(max_cycles=1, cycle=1)
    claimed = {"n": 0}

    def _claim():
        claimed["n"] += 1
        return {"device_sn": "SHOULD_NOT"}

    t._claim_item = _claim
    t._release_tftp = lambda: None
    monkeypatch.setattr(t, "_wait_if_paused", lambda: True)
    monkeypatch.setattr(t, "_lease_heartbeat_round", lambda: True)

    t._run()

    assert claimed["n"] == 0, "预算用完时不能领号"
    assert t.cfg["status"] == "stopped"
    assert t.cfg["current_step"] == "done"
    assert any("达到计划轮次" in str(u.get("message", "")) for u in t._updates)


def test_run_claims_next_cycle_when_room(monkeypatch):
    t = _task(max_cycles=3, cycle=1)
    calls = {"claim": 0}

    def _claim():
        calls["claim"] += 1
        return None          # 没有可用号 → 任务暂停，走到 waiting_sn

    t._claim_item = _claim
    t._release_tftp = lambda: None
    t._play_prompt = lambda ok, fails: None
    monkeypatch.setattr(t, "_wait_if_paused", lambda: True)
    monkeypatch.setattr(t, "_lease_heartbeat_round", lambda: True)

    t._run()
    assert calls["claim"] == 1
    assert t.cfg["status"] == "paused"
    assert t.cfg["current_step"] == "waiting_sn"

def test_run_one_cycle_then_stops_without_second_claim(monkeypatch, tmp_path):
    """max_cycles=1：跑完这一轮就停，不能在同一 worker 里再领第二个号。"""
    from backend.config import Config
    from backend.services import interface_loop as il
    from backend.services import idh_service

    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    il.ensure_tables()
    monkeypatch.setattr(idh_service, "set_work_order_sn_claim",
                        lambda *a, **k: None)

    t = _task(max_cycles=1, cycle=0, status="running", step="starting")
    claims = {"n": 0}

    def _claim():
        claims["n"] += 1
        return {"device_sn": f"HQDZTE0BFABBF000{claims['n']}"}

    t._claim_item = _claim
    t._write_oem_item = lambda item: None
    t._line = lambda: "SE13"
    t._burn_device_sn_on_board = lambda item: {"ok": True, "skipped": True}
    t._check_device = lambda ds, item=None: {}
    t._upload_identity_async = lambda: None
    t._start_test = lambda ds: "tid-1"
    t._wait_test = lambda tid: (True, [], "")
    t._release_tftp = lambda: None
    t._play_prompt = lambda ok, fails: None

    monkeypatch.setattr(t, "_wait_if_paused", lambda: True)
    monkeypatch.setattr(t, "refresh_station_config", lambda: False)
    monkeypatch.setattr(t, "_lease_heartbeat_round", lambda: True)

    t._run()

    assert claims["n"] == 1, "只允许领一个号"
    assert t.cfg["current_cycle"] == 1
    assert t.cfg["status"] == "stopped"
    assert t.cfg["current_step"] == "done"
    assert any("达到计划轮次" in str(u.get("message", "")) for u in t._updates)
