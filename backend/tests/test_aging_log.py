"""Simulate an aging log that grows/rotates between SSH reads."""
import re
import threading

import pytest

from backend.config import Config
from backend.services.config_service import ConfigService


class Device:
    is_connected = True

    def __init__(self, data=b""):
        self.data = data
        self.offsets = []
        self.started = False
        self.start_code = 0

    def exec_cmd(self, cmd, **kw):
        if "bm_version" in cmd:
            return "CV84X6", "", 0
        if "nohup" in cmd:
            self.started = True
            return "AGING_STARTED", "", self.start_code
        if "stat -c" in cmd:
            return str(len(self.data)), "", 0
        if "tail -c" in cmd:
            start = int(re.search(r"tail -c \+(\d+)", cmd).group(1)) - 1
            self.offsets.append(start)
            raw = self.data[start:start + 65536]
            return (raw if kw.get("raw_stdout") else raw.decode(errors="ignore")), "", 0
        return "", "", 0


@pytest.fixture
def aging(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    steps = ConfigService().build_test_steps("sm13_aging_test", "SM13", {})
    device = Device()
    ctx = {"ssh_client": device, "device_ip": "192.0.2.1", "test_id": "aging",
           "params": {}, "_stop_event": threading.Event()}
    return device, ctx, {s.name: s for s in steps}


def test_start_checks_command_exit(aging):
    device, ctx, steps = aging
    device.start_code = 1
    assert not steps["run_aging_test"](ctx)


@pytest.mark.parametrize("loop,reboot,expected", [(1, 0, True), (0, 0, False), (1, -1, False)])
def test_se9_default_allows_aging_without_reboot(aging, monkeypatch, loop, reboot, expected):
    device, ctx, steps = aging
    original = device.exec_cmd
    monkeypatch.setattr(device, "exec_cmd", lambda cmd, **kw: (
        ("bm1688", "", 0) if "bm_version" in cmd else original(cmd, **kw)))
    ctx["params"] = {"loop": loop, "reboot": reboot}
    assert steps["run_aging_test"](ctx) is expected
    assert device.started is expected


@pytest.mark.parametrize("tail,expected", [
    (b"AGING_PASS_ALL\n", True),
    (b"AGING_PASS_ALL\nAGING_FAIL: final\n", False),
    (b"AGING_FAIL_MEMORY\nAGING_PASS_TEST", True),
])
def test_monitor_does_not_skip_fast_completion(aging, monkeypatch, tail, expected):
    device, ctx, steps = aging
    assert steps["run_aging_test"](ctx)
    device.data = tail
    monkeypatch.setattr(ctx["_stop_event"], "wait", lambda _: ctx["_stop_event"].set())
    assert steps["monitor_aging"](ctx) is expected
    assert device.offsets == [0]


def test_split_marker_and_byte_positions(aging, monkeypatch, tmp_path):
    device, ctx, steps = aging
    assert steps["run_aging_test"](ctx)
    first = "一轮\n\nAGING_PA".encode()
    device.data = first

    def grow(_):
        if len(device.offsets) > 1:
            ctx["_stop_event"].set()
        device.data += b"SS_ALL\n"

    monkeypatch.setattr(ctx["_stop_event"], "wait", grow)
    assert steps["monitor_aging"](ctx)
    assert device.offsets == [0, len(first)]
    log = (tmp_path / "aging_aging.log").read_text()
    assert "AGING_PASS_ALL" in log and log.count("一轮") == 1


def test_monitor_without_launch_skips_old_log_and_handles_truncation(aging, monkeypatch):
    device, ctx, steps = aging
    device.data = b"old" * 30 + b"AGING_FAIL: old\n"

    def rotate(_):
        if len(device.offsets) > 3:
            ctx["_stop_event"].set()
        device.data = b"AGING_PASS_TEST\n"

    monkeypatch.setattr(ctx["_stop_event"], "wait", rotate)
    assert steps["monitor_aging"](ctx)
    assert device.offsets[-1] == 0


def test_large_log_drains_before_returning_pass(aging, tmp_path):
    device, ctx, steps = aging
    assert steps["run_aging_test"](ctx)
    device.data = b"AGING_PASS_TEST\n".ljust(65535, b"\n") + "一轮\nAGING_FAIL: final\n".encode()
    assert not steps["monitor_aging"](ctx)
    assert device.offsets == [0, 65536]
    assert "一轮" in (tmp_path / "aging_aging.log").read_text()
