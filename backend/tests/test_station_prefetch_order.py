"""SM13/SE13 工位循环顺序：PASS 后先预取下一号/OEM，再等断电，最后才开测。"""
import threading

from backend.services.production import station_loop


def _make_task(events, updates, line="SM13", current_sn_id=1, current_sn="SN0",
               current_mac_id=11, current_mac="M0"):
    task = object.__new__(station_loop.StationTask)
    task.manager = None
    task.task_id = "t-prefetch"
    task.cfg = {
        "line": line, "station_ip": "10.0.0.5", "station_no": "5",
        "wo_no": "W1", "batch": "IDH-W1",
        "current_sn_id": current_sn_id, "current_sn": current_sn,
        "current_mac_id": current_mac_id, "current_mac": current_mac,
        "current_cycle": 1, "last_result": "", "consecutive_failures": 0,
        "total_pass": 0, "total_fail": 0,
        "max_cycles": 0, "max_consecutive_failures": 3,
        "wait_down_timeout": 600,
    }
    task._stop = threading.Event()
    task._pause = threading.Event()
    task._resume = threading.Event()
    task._resume.set()
    task._thread = None
    task._state_lock = threading.Lock()
    task._current_flow_id = ""
    task._flash_started = 0.0
    task._consecutive = 0
    task._cycle = 1
    task._lease_owner = "production:t-prefetch"
    task._lease_held = False
    task._leased_resources = []
    task._shared_lease = ""
    task._lease_stop = threading.Event()
    task._lease_thread = None
    task._log = lambda msg: events.append(("log", msg))
    def _update(**kw):
        updates.append(kw)
        task.cfg.update(kw)
    task._update = _update
    task._prefetched_pair = None
    task._prefetched_pending = 0
    task._last_tested_sn_id = None
    task._last_tested_mac_id = None
    task._last_passed_identity = {}
    task._round_board_identity = {}
    task._board_swap_confirmed = False
    task._read_board_identity = lambda ip: {}
    task._clean_marker = lambda ip: None
    task._release_claims = lambda force=False: None
    task._insert_run = lambda cur, result, err: None
    task._tftp_stage = lambda cur: None
    task._lease_stop_heartbeat = lambda: None
    task._lease_release = lambda: None
    task._ssh_ok = lambda ip: True
    return task


class _FakeFM:
    """按脚本返回 flow 状态；记录 start 调用顺序。"""

    def __init__(self, events, results, task):
        self.events = events
        self.results = list(results)
        self.task = task
        self._n = 0
        self._cur = {}

    def abort(self, fid):
        self.events.append(("abort", fid))

    def start(self, params):
        self._n += 1
        self.events.append(("fm_start", self._n, params.get("sn0")))
        self._cur = self.results.pop(0)
        if self._n == 2:
            # 第二轮启动后立刻停止，避免测试跑第三轮
            self.task._stop.set()
        return {"flow_id": f"f{self._n}"}

    def get(self, fid):
        if self.task._stop.is_set() and self._n >= 2:
            return {"status": "aborted", "step": "testing", "progress": {}}
        return self._cur


def _patch_common(mocker, task, events, prefetch_return, poweroff_return=True,
                  prefetch_exc=None):
    calls = []

    def fake_retry():
        calls.append("pick_retry")
        sid = task.cfg.get("current_sn_id")
        if not sid:
            return (None, None)
        sn = {"id": sid, "sn0": task.cfg.get("current_sn") or "SN",
              "sn1": "DEV", "status": "used"}
        mac = None
        if str(task.cfg.get("line")).upper() != "SE13":
            mid = task.cfg.get("current_mac_id")
            if not mid:
                return (None, None)
            mac = {"id": mid, "mac0": task.cfg.get("current_mac") or "M",
                   "mac1": "M1", "status": "used"}
        return sn, mac

    def fake_claim(line, batch=""):
        calls.append("claim_pair")
        events.append(("prefetch",))
        if prefetch_exc:
            raise prefetch_exc
        return prefetch_return

    def fake_pregenerate():
        calls.append("pregenerate")
        events.append(("pregenerate",))

    def fake_poweroff(ip, timeout, old_identity=None):
        calls.append("power_off")
        events.append(("power_off",))
        if isinstance(poweroff_return, tuple):
            return poweroff_return
        if poweroff_return:
            return "new_board", {}
        return "timeout", {}

    task._flow_params = lambda sn, mac: {"sn0": sn["sn0"], "line": task.cfg.get("line")}
    task._pick_retry = fake_retry
    task._pick_next = lambda line, batch="": calls.append("pick_next") or (None, None)
    task._wait_for_next_ids = lambda line: (None, None)
    mocker.patch.object(
        station_loop.StationTask, "_claim_first_pair",
        lambda line, batch="": fake_claim(line, batch))
    mocker.patch.object(
        station_loop.StationTask, "_claim_first_sn",
        lambda line, batch="": fake_claim(line, batch)[0])
    task.pregenerate_oem = fake_pregenerate
    task._wait_for_board_power_off = fake_poweroff
    mocker.patch.object(station_loop, "load_config", return_value={})
    mocker.patch.object(station_loop, "product_tftp_base", return_value=None)
    return calls


def test_pass_prefetches_next_then_waits_poweroff_then_starts(mocker):
    events, updates = [], []
    task = _make_task(events, updates)
    nxt = ({"id": 2, "sn0": "SN1", "sn1": "DEV1", "status": "used"},
           {"id": 12, "mac0": "M1", "mac1": "M1B", "status": "used"})
    _patch_common(mocker, task, events, nxt)
    fm = _FakeFM(events, [
        {"status": "done", "step": "done", "progress": {"passed": 1}},
        {"status": "aborted", "step": "testing", "progress": {}},
    ], task)
    mocker.patch.object(station_loop, "get_flow_manager", return_value=fm)

    task._run()

    names = [e[0] for e in events]
    assert names.index("prefetch") < names.index("pregenerate") < names.index("power_off")
    second_start = [i for i, e in enumerate(events)
                    if e[0] == "fm_start" and e[1] == 2]
    assert second_start and second_start[0] > names.index("power_off")
    # 第二次启动用预取的 SN1
    assert events[second_start[0]][2] == "SN1"
    # PASS 后立即更新 Qt 显示为下一号（在等断电之前）
    pw = names.index("power_off")
    shown = [u.get("current_sn") for u in updates]
    assert "SN1" in shown
    first_sn1_update = next(i for i, u in enumerate(updates)
                            if u.get("current_sn") == "SN1")
    pw_update_idx = max(i for i, u in enumerate(updates)
                        if u.get("current_step") == "waiting_power_off")
    assert first_sn1_update <= pw_update_idx


def test_pass_no_next_pair_pauses_and_keeps_current_sn(mocker):
    events, updates = [], []
    task = _make_task(events, updates, current_sn="SN0")
    _patch_common(mocker, task, events, (None, None))

    def wait_stop():
        task._stop.set()
        return False
    task._resume.wait = wait_stop

    sn, mac = task._prefetch_next_pair("SM13")
    assert sn is None and mac is None
    assert task._pause.is_set()
    states = [u for u in updates if u.get("current_step") == "waiting_pool"]
    assert states and "号池无可用" in states[0]["message"]
    # 不生成空 SN、不改当前显示
    assert not any(u.get("current_sn") == "" for u in updates)
    assert all("current_sn" not in u for u in updates)
    assert task.cfg["current_sn"] == "SN0"


def test_pass_poweroff_timeout_pauses_with_next_ready(mocker):
    events, updates = [], []
    task = _make_task(events, updates)
    nxt = ({"id": 2, "sn0": "SN1", "sn1": "DEV1", "status": "used"},
           {"id": 12, "mac0": "M1", "mac1": "M1B", "status": "used"})
    _patch_common(mocker, task, events, nxt, poweroff_return=False)
    fm = _FakeFM(events, [
        {"status": "done", "step": "done", "progress": {"passed": 1}},
        {"status": "aborted", "step": "testing", "progress": {}},
    ], task)
    mocker.patch.object(station_loop, "get_flow_manager", return_value=fm)

    def wait_stop():
        task._stop.set()
        return False
    task._resume.wait = wait_stop

    task._run()
    paused = [u for u in updates
              if u.get("status") == "paused"
              and u.get("current_step") == "waiting_power_off"]
    assert paused
    assert "SN1" in paused[-1]["message"]
    assert "OEM 已就绪" in paused[-1]["message"]
    # 超时暂停前已预取并生成 OEM
    names = [e[0] for e in events]
    assert names.index("prefetch") < names.index("pregenerate") < names.index("power_off")
    # 未启动第二轮 flow
    assert [e for e in events if e[0] == "fm_start"] == [("fm_start", 1, "SN0")]


def test_fail_does_not_prefetch(mocker):
    events, updates = [], []
    task = _make_task(events, updates)
    calls = _patch_common(mocker, task, events, (None, None))
    fm = _FakeFM(events, [
        {"status": "failed", "step": "uboot", "error": "u-boot 阶段失败",
         "progress": {}},
    ], task)
    mocker.patch.object(station_loop, "get_flow_manager", return_value=fm)

    task._run()
    assert "prefetch" not in calls
    assert "claim_pair" not in calls
    assert "pregenerate" not in calls
    # 失败后 next cycle 仍走 _pick_retry（重测同一 SN），不是 _pick_next
    assert calls.count("pick_retry") >= 1
    assert "pick_next" not in calls


def test_se13_prefetches_via_claim_first_sn(mocker):
    events, updates = [], []
    task = _make_task(events, updates, line="SE13", current_mac_id=None,
                      current_mac="")
    nxt_sn = {"id": 2, "sn0": "SN1", "sn1": "DEV1", "status": "used"}
    _patch_common(mocker, task, events, (nxt_sn, None))
    fm = _FakeFM(events, [
        {"status": "done", "step": "done", "progress": {"passed": 1}},
        {"status": "aborted", "step": "testing", "progress": {}},
    ], task)
    mocker.patch.object(station_loop, "get_flow_manager", return_value=fm)

    task._run()
    names = [e[0] for e in events]
    assert names.index("prefetch") < names.index("pregenerate") < names.index("power_off")
    second = [e for e in events if e[0] == "fm_start" and e[1] == 2]
    assert second and second[0][2] == "SN1"


def test_r1_resume_without_poweroff_does_not_start_next_round(mocker):
    """R1：超时暂停后未断电点恢复，不得第二次 fm.start，重新暂停提示。"""
    events, updates = [], []
    task = _make_task(events, updates)
    nxt = ({"id": 2, "sn0": "SN1", "sn1": "DEV1", "status": "used"},
           {"id": 12, "mac0": "M1", "mac1": "M1B", "status": "used"})
    calls = _patch_common(mocker, task, events, nxt, poweroff_return=False)
    fm = _FakeFM(events, [
        {"status": "done", "step": "done", "progress": {"passed": 1}},
    ], task)
    mocker.patch.object(station_loop, "get_flow_manager", return_value=fm)
    seq = iter([True, True, False])
    task._wait_if_paused = lambda: next(seq, False)

    task._run()

    assert [e for e in events if e[0] == "fm_start"] == [("fm_start", 1, "SN0")]
    assert calls.count("power_off") >= 2
    assert any("等待断电" in (u.get("message") or "") for u in updates)


def test_r1_direct_guard_blocks_when_board_online_and_allows_on_confirm(mocker):
    """R1 guard：旧板仍在线→False 重暂停；confirm 人工放行一次；无预取号→True。"""
    events, updates = [], []
    task = _make_task(events, updates)
    task.cfg["current_step"] = "waiting_power_off"
    task._prefetched_pair = (
        {"id": 2, "sn0": "SN1", "sn1": "DEV1", "status": "used"},
        {"id": 12, "mac0": "M1", "mac1": "M1B", "status": "used"})
    task._wait_for_board_power_off = mocker.Mock(return_value=("timeout", {}))

    assert task._ensure_board_offline_before_next_round() is False
    assert task._pause.is_set()
    assert any(u.get("message") == "旧板仍在线，请断电/换板" for u in updates)

    # 人工确认放行一次（第二次仍需重新检查）
    task._board_swap_confirmed = True
    assert task._ensure_board_offline_before_next_round() is True
    assert task._board_swap_confirmed is False
    task._wait_for_board_power_off.return_value = ("timeout", {})
    assert task._ensure_board_offline_before_next_round() is False

    # 无预取号且首轮（cycle=0）时直接放行
    task._prefetched_pair = None
    task.cfg["current_cycle"] = 0
    assert task._ensure_board_offline_before_next_round() is True


def test_r1_guard_allows_after_board_offline(mocker):
    events, updates = [], []
    task = _make_task(events, updates)
    task.cfg["current_step"] = "waiting_power_off"
    task._prefetched_pair = (
        {"id": 2, "sn0": "SN1", "sn1": "DEV1", "status": "used"},
        {"id": 12, "mac0": "M1", "mac1": "M1B", "status": "used"})
    task._wait_for_board_power_off = mocker.Mock(return_value=("new_board", {}))
    assert task._ensure_board_offline_before_next_round() is True
    assert not task._pause.is_set()


def test_r1_guard_after_restart_persisted_waiting_step(mocker):
    """R1：服务重启后 _prefetched_pair 丢失，但 current_cycle>=1 且 waiting
    step 仍须复查旧板离线，未离线不得开测。"""
    events, updates = [], []
    task = _make_task(events, updates)
    task.cfg["current_step"] = "waiting_power_off"
    task.cfg["current_cycle"] = 3
    task._prefetched_pair = None
    task._prefetched_pending = 1
    task._wait_for_board_power_off = mocker.Mock(return_value=("timeout", {}))
    assert task._ensure_board_offline_before_next_round() is False
    assert task._pause.is_set()
    task._wait_for_board_power_off.return_value = ("new_board", {})
    assert task._ensure_board_offline_before_next_round() is True


def test_r1_guard_not_applied_first_round(mocker):
    """首轮 current_cycle=0 且无预取号：不因 waiting_power_off 初始值暂停。"""
    events, updates = [], []
    task = _make_task(events, updates)
    task.cfg["current_step"] = "waiting_power_off"
    task.cfg["current_cycle"] = 0
    task._prefetched_pair = None
    task._prefetched_pending = 0
    task._wait_for_board_power_off = mocker.Mock(return_value=("timeout", {}))
    assert task._ensure_board_offline_before_next_round() is True
    task._wait_for_board_power_off.assert_not_called()


def test_r1_resume_after_board_offline_allows_next_round(mocker):
    """R1：超时暂停→断电后 resume→允许第二轮 fm.start（用预取 SN1）。"""
    events, updates = [], []
    task = _make_task(events, updates)
    nxt = ({"id": 2, "sn0": "SN1", "sn1": "DEV1", "status": "used"},
           {"id": 12, "mac0": "M1", "mac1": "M1B", "status": "used"})
    # 第一次等待：timeout；resume 后第二次等待：new_board
    outcomes = [("timeout", {}), ("new_board", {})]
    _patch_common(mocker, task, events, nxt, poweroff_return=("timeout", {}))
    task._wait_for_board_power_off = mocker.Mock(
        side_effect=lambda *a, **k: (outcomes.pop(0) if outcomes
                                     else ("new_board", {})))
    fm = _FakeFM(events, [
        {"status": "done", "step": "done", "progress": {"passed": 1}},
        {"status": "aborted", "step": "testing", "progress": {}},
    ], task)
    mocker.patch.object(station_loop, "get_flow_manager", return_value=fm)
    seq = iter([True, True, True, False])
    task._wait_if_paused = lambda: next(seq, False)
    task._ensure_board_offline_before_next_round = lambda: True  # 聚焦 PASS 等待路径

    task._run()

    starts = [e for e in events if e[0] == "fm_start"]
    assert len(starts) == 2 and starts[1][2] == "SN1"


def test_r3_mark_defective_does_not_touch_prefetched_pair(tmp_path, mocker):
    """R3：已预取下一号时 mark_defective 只标上一轮实际测试号，不污染预取号。"""
    import sqlite3
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = sqlite3.connect(str(tmp_path / "results.db"))
    for t in ("oem_sn_pool", "oem_mac_pool"):
        con.execute(f"CREATE TABLE {t}(id INTEGER PRIMARY KEY, status TEXT, "
                    "reserve_token TEXT, reserved_at TEXT)")
        con.execute(f"INSERT INTO {t}(id,status) VALUES(1,'used')")
        con.execute(f"INSERT INTO {t}(id,status) VALUES(2,'used')")
    con.commit()
    con.close()

    task = object.__new__(station_loop.StationTask)
    task.task_id = "t-r3"
    task.cfg = {"current_sn_id": 2, "current_mac_id": 2}  # 已指向预取号 2
    task._prefetched_pair = ({"id": 2}, {"id": 2})
    task._last_tested_sn_id = 1
    task._last_tested_mac_id = 1
    task._log = lambda msg: None
    task.cancel = lambda release_pool=True: None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}

    task.mark_defective()

    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        sn1 = con.execute("SELECT status FROM oem_sn_pool WHERE id=1").fetchone()[0]
        sn2 = con.execute("SELECT status FROM oem_sn_pool WHERE id=2").fetchone()[0]
        mac1 = con.execute("SELECT status FROM oem_mac_pool WHERE id=1").fetchone()[0]
        mac2 = con.execute("SELECT status FROM oem_mac_pool WHERE id=2").fetchone()[0]
    finally:
        con.close()
    assert sn1 == "defective" and mac1 == "defective"
    assert sn2 == "used" and mac2 == "used"


def test_r3_mark_defective_rejects_when_only_prefetched(tmp_path, mocker):
    """R3：只有预取号、没有上一轮测试号时拒绝标不良，不污染预取号。"""
    import sqlite3
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = sqlite3.connect(str(tmp_path / "results.db"))
    for t in ("oem_sn_pool", "oem_mac_pool"):
        con.execute(f"CREATE TABLE {t}(id INTEGER PRIMARY KEY, status TEXT, "
                    "reserve_token TEXT, reserved_at TEXT)")
        con.execute(f"INSERT INTO {t}(id,status) VALUES(2,'used')")
    con.commit()
    con.close()

    task = object.__new__(station_loop.StationTask)
    task.task_id = "t-r3b"
    task.cfg = {"current_sn_id": 2, "current_mac_id": 2}
    task._prefetched_pair = ({"id": 2}, {"id": 2})
    task._last_tested_sn_id = None
    task._last_tested_mac_id = None
    task._log = lambda msg: None
    task.cancel = lambda release_pool=True: None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}

    task.mark_defective()

    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        assert con.execute("SELECT status FROM oem_sn_pool WHERE id=2").fetchone()[0] == "used"
        assert con.execute("SELECT status FROM oem_mac_pool WHERE id=2").fetchone()[0] == "used"
    finally:
        con.close()


def test_r4_exception_clears_prefetched_pair(mocker):
    """R4：异常退出时清 _prefetched_pair。"""
    events, updates = [], []
    task = _make_task(events, updates)
    task._prefetched_pair = ({"id": 2, "sn0": "SN1"}, {"id": 12, "mac0": "M1"})
    task._prefetched_pending = 1
    task._update = lambda **kw: updates.append(kw)
    task._release_claims = lambda force=False: None
    task._lease_stop_heartbeat = lambda: None
    task._lease_release = lambda: None
    mocker.patch.object(station_loop, "get_flow_manager",
                        return_value=mocker.Mock())
    task._wait_if_paused = mocker.Mock(side_effect=RuntimeError("boom"))
    task._run()
    assert task._prefetched_pair is None
    assert any(u.get("status") == "failed" for u in updates)
