"""测试实时日志：内存缓冲 + 落盘历史补拉。"""
import asyncio

from backend.services.test_manager import TestManager


def _bare_manager():
    tm = object.__new__(TestManager)
    tm._log_buffers = {}
    return tm


def test_log_persisted_and_reloaded_after_restart(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "LOG_DIR", tmp_path)

    tm = _bare_manager()
    asyncio.run(tm._on_log("T1", "INFO", "step", "one"))
    asyncio.run(tm._on_log("T1", "ERROR", "step", "two"))

    path = tmp_path / "run_T1.jsonl"
    assert path.is_file()
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2

    # 模拟服务重启：内存缓冲丢失，仍能从文件补拉
    tm._log_buffers.clear()
    entries, latest = tm.get_logs("T1", 0, 100)
    assert [e["message"] for e in entries] == ["one", "two"]
    assert [e["seq"] for e in entries] == [1, 2]
    assert latest == 2

    entries, _ = tm.get_logs("T1", 1, 100)
    assert [e["message"] for e in entries] == ["two"]


def test_log_incremental_from_memory(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "LOG_DIR", tmp_path)

    tm = _bare_manager()
    asyncio.run(tm._on_log("T2", "INFO", "step", "a"))
    asyncio.run(tm._on_log("T2", "INFO", "step", "b"))
    asyncio.run(tm._on_log("T2", "INFO", "step", "c"))

    entries, latest = tm.get_logs("T2", 2, 100)
    assert [e["message"] for e in entries] == ["c"]
    assert latest == 3


def test_log_test_id_is_sanitized(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "LOG_DIR", tmp_path)

    tm = _bare_manager()
    asyncio.run(tm._on_log("../../evil", "INFO", "step", "x"))

    assert not (tmp_path.parent / "evil").exists()
    assert (tmp_path / "run_.._.._evil.jsonl").is_file()
