"""老化包上传结构化进度：on_progress/on_phase → task.progress.upload。"""
import asyncio
import sys
from pathlib import Path

web_dir = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(web_dir))

from backend.services.config_service import (  # noqa: E402
    AGING_UPLOAD_MAX_ATTEMPTS,
    _file_md5,
    upload_aging_package,
)
from backend.services.test_manager import TestManager  # noqa: E402


class FakeSSH:
    """pipe 时回调 on_progress；md5sum 按序返回预置值。"""

    def __init__(self, remote_md5s, total_bytes=1000):
        self.remote_md5s = list(remote_md5s)
        self.total_bytes = total_bytes
        self.pipe_calls = 0
        self.events = []

    def pipe_file_to_cmd(self, local_file, remote_cmd, timeout=600, on_progress=None):
        self.pipe_calls += 1
        self.events.append(f"PIPE:{remote_cmd}")
        if on_progress:
            on_progress(self.total_bytes // 2, self.total_bytes)
            on_progress(self.total_bytes, self.total_bytes)
        return "", "", 0

    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        self.events.append(cmd)
        if cmd.startswith("md5sum "):
            return f"{self.remote_md5s.pop(0)}  /data/pkg.tgz\n", "", 0
        return "", "", 0


def _local_package(tmp_path):
    pkg = tmp_path / "cv84x6_soc_aging.tgz"
    pkg.write_bytes(b"fake-aging-package" * 100)
    return str(pkg), _file_md5(str(pkg))


def test_progress_and_phase_reported_per_attempt(tmp_path):
    local_tgz, local_md5 = _local_package(tmp_path)
    ssh = FakeSSH(["0" * 32, local_md5])  # 第 1 次 MD5 不一致 → 第 2 次成功
    progress = []
    phases = []

    ok = upload_aging_package(
        ssh, local_tgz, local_md5, "cv84x6_soc_aging",
        "/data/cv84x6_soc_aging.tgz", lambda _m: None,
        on_progress=lambda sent, total, attempt: progress.append(
            (sent, total, attempt)),
        on_phase=lambda phase, attempt: phases.append((phase, attempt)),
    )

    assert ok is True
    assert ssh.pipe_calls == 2  # 第 1 次 MD5 不一致，第 2 次成功

    # 第 1 次传输：attempt=1，含 50% 与 100% 两个采样点
    assert [p[2] for p in progress[:2]] == [1, 1]
    # 重传：进度重新从本次传输计算，attempt 递增为 2
    assert [p[2] for p in progress[2:]] == [2, 2]
    assert progress[2][0] == ssh.total_bytes // 2
    assert progress[-1][:2] == (ssh.total_bytes, ssh.total_bytes)

    # 阶段顺序：传输 → 校验 →（不一致）重传 → 校验 → 解压 → 完成
    assert phases == [
        ("transfer", 1), ("verify", 1),
        ("transfer", 2), ("verify", 2),
        ("extract", 2), ("done", 2),
    ]


def test_progress_not_required_when_all_attempts_fail(tmp_path):
    local_tgz, local_md5 = _local_package(tmp_path)
    ssh = FakeSSH(["bad1", "bad2", "bad3", "bad4", "bad5"])
    progress = []
    phases = []

    ok = upload_aging_package(
        ssh, local_tgz, local_md5, "soc_aging",
        "/data/athena2_soc_aging_v1_2_5.tgz", lambda _m: None,
        on_progress=lambda sent, total, attempt: progress.append(attempt),
        on_phase=lambda phase, attempt: phases.append(phase),
    )

    assert ok is False
    assert progress == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5]
    # 失败流程不会进入解压/完成阶段
    assert "extract" not in phases
    assert "done" not in phases


class _StubResultService:
    def save_step_result(self, *args, **kwargs):
        pass


class _StubExecutor:
    def get_status(self, test_id):
        return None


def _bare_manager():
    tm = object.__new__(TestManager)
    tm._tests = {}
    tm.result_service = _StubResultService()
    tm.executor = _StubExecutor()
    tm._log_buffers = {}
    return tm


def test_set_progress_merges_sections_and_keeps_tasks_isolated():
    tm = _bare_manager()
    tm._tests["A"] = {"test_id": "A", "status": "running", "progress": {}}
    tm._tests["B"] = {"test_id": "B", "status": "running", "progress": {}}

    tm._set_progress("A", {"upload": {
        "percent": 10, "sent": 100, "total": 1000,
        "attempt": 1, "phase": "transfer"}})
    # 只更新 percent，不应清掉 attempt/phase/total
    tm._set_progress("A", {"upload": {"percent": 60}})

    upload_a = tm._tests["A"]["progress"]["upload"]
    assert upload_a == {"percent": 60, "sent": 100, "total": 1000,
                        "attempt": 1, "phase": "transfer"}
    # 另一台设备独立进度
    assert tm._tests["B"]["progress"] == {}

    tm._set_progress("missing", {"upload": {"percent": 1}})  # 不应抛异常


def test_step_start_resets_and_complete_marks_upload_done(mocker):
    import backend.api.ws as ws_mod

    async def _noop(*args, **kwargs):
        return None

    mocker.patch.object(ws_mod, "broadcast_to_test", _noop)

    tm = _bare_manager()
    tm._tests["T"] = {"test_id": "T", "status": "running",
                      "progress": {"upload": {"percent": 80, "phase": "transfer"}}}

    asyncio.run(tm._on_step_start("T", 2, "upload_aging_files"))
    assert tm._tests["T"]["progress"]["upload"] == {
        "percent": 0, "sent": 0, "total": 0, "attempt": 1, "phase": "transfer"}

    tm._tests["T"]["_step_names"] = {2: "upload_aging_files"}
    asyncio.run(tm._on_step_complete("T", 2, "pass", "步骤 上传老化包 通过", 1000))
    upload = tm._tests["T"]["progress"]["upload"]
    assert upload["percent"] == 100
    assert upload["phase"] == "done"
