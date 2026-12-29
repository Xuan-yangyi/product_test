"""返工 no_flash 启动前隔离当前工位 IP 的 oem_<IP>.bin。

背景：返工 no_flash 的 `_write_oem_item` 会跳过 OEM 生成，但历史
`oem_<IP>.bin` 不会被 firmware_manager 删除；若工位 IP 被复用，U-Boot
可能从 TFTP 拉到旧 OEM 并误烧。保护范围：
- 仅 rework + no_flash 生效；flash 返工与生产流程不动；
- 任务启动 / 恢复 / 工位 IP 变更后 / 打开 TFTP 前触发；
- 只移动当前 station_ip 的 oem_<IP>.bin 到 DATA_DIR/oem-quarantine/<line>/<task>-<ts>/；
- 不删除、不动其它 IP、不动 oem.bin / 固件包 / config.txt；无文件静默跳过。
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from backend.config import Config
from backend.services.interface_loop import InterfaceLoopTask
from backend.services.production import flow_manager, tftp_server

IP = "10.80.40.64"
NAME = "oem_10_80_40_64.bin"


class _FakeTFTP:
    def __init__(self, root: str = ""):
        self.root = root
        self.running = False
        self.started = False
        self.extra = []

    def status(self):
        return {"root": str(self.root) if self.root else ""}

    def set_root(self, path):
        self.root = str(path)

    def set_extra_root(self, path):
        self.extra = [path] if path else []

    def start(self):
        self.started = True
        self.running = True
        return True


@pytest.fixture
def env(tmp_path, monkeypatch):
    """隔离 DATA_DIR / 产品 TFTP 目录 / 共享 TFTP 目录 / 实际 TFTP root。"""
    data = tmp_path / "data"
    prod = tmp_path / "Firmware" / "SM13"
    shared = tmp_path / "shared_tftp"
    root = tmp_path / "tftp_root"
    for d in (data, prod, shared, root):
        d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(Config, "DATA_DIR", data)
    monkeypatch.setattr(flow_manager, "product_tftp_dir", lambda line: prod)
    monkeypatch.setattr(flow_manager, "OEM_TFTP_DIR", shared)
    srv = _FakeTFTP(root=str(root))
    monkeypatch.setattr(tftp_server, "get_tftp_server", lambda *a, **k: srv)
    return {"data": data, "prod": prod, "shared": shared, "root": root, "srv": srv}


def _task(**cfg) -> InterfaceLoopTask:
    t = object.__new__(InterfaceLoopTask)
    t.task_id = "t-quar"
    base = {
        "station_ip": IP,
        "test_type": "sm13_interface_test",
        "product_model": "SM13",
        "order_type": "rework",
        "flash_policy": "no_flash",
        "identity_policy": "keep",
    }
    base.update(cfg)
    t.cfg = base
    t.logs = []
    t._log = lambda msg: t.logs.append(str(msg))
    t._stop = threading.Event()
    t._pause = threading.Event()
    t._resume = threading.Event()
    t._resume.set()
    t._stop_requested = False
    t._current_test_id = ""
    t._tftp_op_lock = threading.RLock()
    t._tftp_allow_ident = None
    t._lease_held = False
    t._leased_resources = []
    t._shared_lease = ""
    t._burned_sn = ""
    t._oem_transfer_seen = False
    t._oem_transfer_active = False
    t._thread = None
    t._update = lambda **kw: t.cfg.update(kw)
    return t


def _put(path: Path, text: str):
    path.write_text(text, encoding="utf-8")


def _quarantine_files(data: Path) -> list[Path]:
    return sorted((data / "oem-quarantine").rglob("*.bin*"))


# ---------------------------------------------------------------- 基本行为
def test_quarantine_moves_current_station_oem_and_logs(env):
    for d in (env["prod"], env["shared"], env["root"]):
        _put(d / NAME, f"oem-{d.name}")
    # 其它 IP / 非 oem 文件不得被移动
    _put(env["prod"] / "oem_10_80_40_38.bin", "other-ip")
    _put(env["prod"] / "oem.bin", "generic")
    _put(env["prod"] / "config.txt", "cfg")
    _put(env["prod"] / "boot.scr", "fw")

    t = _task()
    moved = t._quarantine_station_oem()

    assert len(moved) == 3
    for d in (env["prod"], env["shared"], env["root"]):
        assert not (d / NAME).exists()
    assert (env["prod"] / "oem_10_80_40_38.bin").read_text() == "other-ip"
    assert (env["prod"] / "oem.bin").read_text() == "generic"
    assert (env["prod"] / "config.txt").read_text() == "cfg"
    assert (env["prod"] / "boot.scr").read_text() == "fw"

    dsts = _quarantine_files(env["data"])
    assert len(dsts) == 3
    assert all(p.parent.parent.name == "SM13" for p in dsts)
    assert all(p.parent.name.startswith("t-quar-") for p in dsts)
    assert {p.read_text() for p in dsts} == {"oem-SM13", "oem-shared_tftp", "oem-tftp_root"}
    # 日志带源与目标
    assert len(t.logs) == 3
    assert all("隔离旧 OEM" in m and "→" in m for m in t.logs)


def test_quarantine_no_file_is_silent(env):
    t = _task()
    assert t._quarantine_station_oem() == []
    assert t.logs == []
    assert not (env["data"] / "oem-quarantine").exists()


def test_quarantine_skips_flash_rework_and_production(env):
    _put(env["prod"] / NAME, "x")

    flash_rework = _task(flash_policy="flash")
    assert flash_rework._quarantine_station_oem() == []
    assert (env["prod"] / NAME).exists()

    prod_noflash = _task(order_type="production", flash_policy="no_flash")
    assert prod_noflash._quarantine_station_oem() == []
    assert (env["prod"] / NAME).exists()

    prod_flash = _task(order_type="production", flash_policy="flash")
    assert prod_flash._quarantine_station_oem() == []
    assert (env["prod"] / NAME).exists()


# ---------------------------------------------------------------- 触发点
def test_start_triggers_quarantine_before_worker(env, monkeypatch):
    _put(env["prod"] / NAME, "stale")
    t = _task()
    t._budget_done = lambda: False
    t._lease_acquire_or_block = lambda: True
    t._run = lambda: None  # 不跑真实循环
    monkeypatch.setattr("backend.services.interface_loop.threading.Thread",
                        lambda target=None, **kw: _NoopThread(target))

    t.start()

    assert not (env["prod"] / NAME).exists()
    assert len(_quarantine_files(env["data"])) == 1
    assert any("隔离旧 OEM" in m for m in t.logs)


class _NoopThread:
    def __init__(self, target=None):
        self.target = target
        self._alive = False

    def start(self):
        self._alive = True

    def is_alive(self):
        return self._alive

    def join(self, timeout=None):
        self._alive = False


def test_resume_after_ip_change_quarantines_new_station_oem(env, monkeypatch):
    from backend.services.production import station_config

    _put(env["prod"] / "oem_10_80_40_65.bin", "new-ip-stale")
    t = _task(station_ip="10.80.40.64", station_no="2",
              status="stopped", last_result="fail", current_step="failed")
    t.refresh_work_order = lambda: None
    t._reset_failed_run = lambda: None
    t._regenerate_oem_on_resume = lambda: None
    t.start = lambda **kw: None
    t.manager = type("M", (), {"get": lambda self, tid: {}})()
    monkeypatch.setattr(station_config, "load", lambda: {"stations": [
        {"no": 2, "name": "工位2", "ip": "10.80.40.65", "enabled": True},
    ]})

    t.resume_sync()

    assert t.cfg["station_ip"] == "10.80.40.65"
    assert not (env["prod"] / "oem_10_80_40_65.bin").exists()
    assert len(_quarantine_files(env["data"])) == 1


def test_run_loop_quarantines_before_claim(env):
    _put(env["prod"] / NAME, "stale")
    t = _task()
    t.refresh_station_config = lambda: False
    t._lease_heartbeat_round = lambda: True
    t._claim_item = lambda: None
    t._wait_if_paused = lambda: True
    t._play_prompt = lambda ok, fails: None
    t._lease_release = lambda: None

    t._run()

    assert not (env["prod"] / NAME).exists()
    assert len(_quarantine_files(env["data"])) == 1
    assert any("隔离旧 OEM" in m for m in t.logs)


def test_ensure_tftp_quarantines_before_open(env, monkeypatch):
    from backend.services import firmware_manager as fm

    _put(env["prod"] / NAME, "stale")
    t = _task()
    t._attach_tftp_listener = lambda: None
    monkeypatch.setattr(fm, "tftp_sync_source", lambda line, allow_unverified=False: (None, "disabled"))
    monkeypatch.setattr(fm, "alert_if_package_but_disabled", lambda *a, **k: "")
    monkeypatch.setattr(fm, "line_config", lambda *a, **k: {})
    monkeypatch.setattr(flow_manager, "load_config", lambda: {})

    t._ensure_tftp()

    assert not (env["prod"] / NAME).exists()
    assert len(_quarantine_files(env["data"])) == 1
    assert env["srv"].started is True
