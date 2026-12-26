"""E-10：老化进程被 kill 后 monitor 必须在空闲检测时判失败并归档。"""
import time

from backend.config import Config
from backend.services.config_service import ConfigService
from backend.services import aging_archive


class DeadProcessSSH:
    is_connected = True

    def __init__(self):
        self.calls = []

    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        self.calls.append(cmd)
        if "pkill -9" in cmd:
            return "CLEAN\n", "", 0
        if "pgrep -f" in cmd:
            return "1\n", "", 0
        if "stat -c%s /data/aging.log" in cmd:
            return "0\n", "", 0
        if "tail -c +" in cmd:
            return "", "", 0
        return "", "", 0


def _fake_clock(monkeypatch, start=1000.0):
    """让 time.sleep 推进假时钟，避免 30s 二次确认在单测里真等待。"""
    clock = {"t": start}
    monkeypatch.setattr(time, "time", lambda: clock["t"])
    monkeypatch.setattr(time, "sleep",
                        lambda s: clock.__setitem__("t", clock["t"] + s))
    return clock


def test_monitor_fails_when_aging_process_killed(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    _fake_clock(monkeypatch)

    archived = {}

    def fake_archive_test(test_id, task=None, ssh=None, device_ip="", full=False):
        archived["test_id"] = test_id
        archived["full"] = full
        archived["status"] = (task or {}).get("status")
        return {"state": "partial", "error": ""}

    monkeypatch.setattr(aging_archive, "archive_test", fake_archive_test)

    svc = ConfigService()
    task = {"test_type": "se13_aging_test", "product_model": "SE13",
            "params": {"aging_time": 60, "device_sn": "SN"}}
    step = next(s for s in svc.build_test_steps("se13_aging_test", "SE13", task)
                if s.name == "monitor_aging")

    ssh = DeadProcessSSH()
    logs = []
    context = {
        "ssh_client": ssh,
        "device_ip": "192.168.1.9",
        "test_id": "t-killed",
        "params": task["params"],
        "_on_log_callback": lambda *args: logs.append(args),
    }

    assert step.execute(context) is False
    assert archived == {"test_id": "t-killed", "full": True, "status": "failed"}
    assert context["_archive_state"] == "partial"
    assert context["_archive_ok"] is True
    assert "老化进程已不存在" in context["_step_details"]["monitor_aging"]
    assert "老化进程已退出但未产生结果" in context["_step_details"]["monitor_aging"]
    # 30s 无日志后才查进程，且必须连续 2 次确认
    pgrep_calls = [c for c in ssh.calls
                   if "pgrep -f '[c]v84x6_soc_aging --aging_time'" in c]
    assert len(pgrep_calls) >= 2
    assert any("老化进程已不存在" in str(a) for a in logs)


def test_monitor_exits_immediately_when_stopped(monkeypatch, tmp_path):
    """stop 后监控线程必须退出，否则 _tasks 存活会挡住下一次测试。"""
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    monkeypatch.setattr(aging_archive, "archive_test",
                        lambda *a, **k: {"state": "partial"})

    svc = ConfigService()
    task = {"test_type": "se13_aging_test", "product_model": "SE13",
            "params": {"aging_time": 600, "device_sn": "SN"}}
    step = next(s for s in svc.build_test_steps("se13_aging_test", "SE13", task)
                if s.name == "monitor_aging")

    ssh = DeadProcessSSH()
    context = {
        "ssh_client": ssh,
        "device_ip": "192.168.1.9",
        "test_id": "t-stopped",
        "params": task["params"],
        "_stopped": True,
        "_on_log_callback": lambda *args: None,
    }

    assert step.execute(context) is False
    # stop 后不再读日志/等空闲，直接杀进程并退出
    assert not any("tail -c +" in c for c in ssh.calls)
    assert any("pkill -9 -f '[c]v84x6_soc_aging'" in c for c in ssh.calls)


class CleanSSH(DeadProcessSSH):
    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        self.calls.append(cmd)
        if "rm -rf /data/cv84x6_soc_aging" in cmd:
            return "PASS\n", "", 0
        return "", "", 0


def test_remove_aging_kills_children_then_verifies(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    svc = ConfigService()
    task = {"test_type": "se13_aging_test", "product_model": "SE13",
            "params": {"aging_time": 60}}
    step = next(s for s in svc.build_test_steps("se13_aging_test", "SE13", task)
                if s.name == "remove_aging_files")

    ssh = CleanSSH()
    context = {"ssh_client": ssh, "device_ip": "192.168.1.9",
               "test_id": "t-clean", "_archive_state": "complete"}

    assert step.execute(context) is True
    kill_idx = next(i for i, c in enumerate(ssh.calls)
                    if "pkill -9 -f '[c]v84x6_soc_aging'" in c)
    rm_idx = next(i for i, c in enumerate(ssh.calls)
                  if "rm -rf /data/cv84x6_soc_aging" in c)
    assert kill_idx < rm_idx
    assert "LEFTOVER" in ssh.calls[rm_idx]


class EndMarkerSSH(DeadProcessSSH):
    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        self.calls.append(cmd)
        if "tail -c +" in cmd:
            return "AGING_PASS_ALL\nEND elapsed=60s\n", "", 0
        return super().exec_cmd(cmd, timeout=timeout, sudo=sudo,
                                sudo_password=sudo_password)


def test_monitor_does_not_fail_when_end_marker_present(monkeypatch, tmp_path):
    """END 是正常收尾，进程退出不能判成“被 kill 未产生结果”。"""
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    archived = {}

    def fake_archive(test_id, task=None, ssh=None, device_ip="", full=False):
        archived.update(test_id=test_id, full=full)
        return {"state": "complete"}

    monkeypatch.setattr(aging_archive, "archive_test", fake_archive)

    svc = ConfigService()
    task = {"test_type": "se13_aging_test", "product_model": "SE13",
            "params": {"aging_time": 60, "device_sn": "SN"}}
    step = next(s for s in svc.build_test_steps("se13_aging_test", "SE13", task)
                if s.name == "monitor_aging")
    context = {"ssh_client": EndMarkerSSH(), "device_ip": "192.168.1.9",
               "test_id": "t-end", "params": task["params"]}

    assert step.execute(context) is True
    assert "_step_details" not in context
    assert archived["full"] is False


class RestartingSSH(DeadProcessSSH):
    def __init__(self):
        super().__init__()
        self.pgrep_n = 0

    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        if "pgrep -f" in cmd:
            self.pgrep_n += 1
            self.calls.append(cmd)
            return ("1\n" if self.pgrep_n == 1 else "0\n"), "", 0
        if "tail -c +" in cmd:
            self.calls.append(cmd)
            # 进程短暂重启后日志继续更新并正常 PASS
            return ("AGING_PASS_ALL\n" if self.pgrep_n >= 2 else ""), "", 0
        return super().exec_cmd(cmd, timeout=timeout, sudo=sudo,
                                sudo_password=sudo_password)


def test_monitor_does_not_misjudge_short_process_restart(monkeypatch, tmp_path):
    """第一次 pgrep 为空、30s 内进程恢复：不能判 FAIL。"""
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    _fake_clock(monkeypatch)
    archived = {}

    def fake_archive(test_id, task=None, ssh=None, device_ip="", full=False):
        archived.update(test_id=test_id, full=full)
        return {"state": "complete"}

    monkeypatch.setattr(aging_archive, "archive_test", fake_archive)

    svc = ConfigService()
    task = {"test_type": "se13_aging_test", "product_model": "SE13",
            "params": {"aging_time": 60, "device_sn": "SN"}}
    step = next(s for s in svc.build_test_steps("se13_aging_test", "SE13", task)
                if s.name == "monitor_aging")
    ssh = RestartingSSH()
    context = {"ssh_client": ssh, "device_ip": "192.168.1.9",
               "test_id": "t-restart", "params": task["params"]}

    assert step.execute(context) is True
    assert ssh.pgrep_n >= 2
    assert "_step_details" not in context
    assert archived["full"] is False
