"""E-05：归档前磁盘空间检查 + 写失败清理半包。"""
import shutil
from collections import namedtuple

from backend.config import Config
from backend.services import aging_archive

_Usage = namedtuple("usage", "total used free")


def _dirs(tmp_path, mocker):
    cfg = tmp_path / "cfg"
    data = tmp_path / "data"
    log = tmp_path / "log"
    for d in (cfg, data, log):
        d.mkdir(parents=True, exist_ok=True)
    mocker.patch.object(Config, "ATHENA2_ROOT", tmp_path)
    mocker.patch.object(Config, "CFG_DIR", cfg)
    mocker.patch.object(Config, "DATA_DIR", data)
    mocker.patch.object(Config, "LOG_DIR", log)
    return cfg, data, log


def test_archive_rejects_low_disk(tmp_path, mocker):
    _cfg, _data, _log = _dirs(tmp_path, mocker)
    root = tmp_path / "archive"
    mocker.patch.object(aging_archive, "_root", lambda: root)
    mocker.patch.object(aging_archive.shutil, "disk_usage",
                        lambda p: _Usage(100 * 2**30, 99 * 2**30, 10 * 2**20))
    res = aging_archive.archive_test("t1", task={"status": "completed"},
                                     full=False, upload_idh=False)
    assert res["state"] == "failed"
    assert "磁盘空间不足" in res["error"]
    assert not (root / "NO_WO").exists()


def test_archive_cleans_half_package_on_enospc(tmp_path, mocker):
    _cfg, _data, log = _dirs(tmp_path, mocker)
    (log / "aging_t2.log").write_text("x" * 1024)
    root = tmp_path / "archive"
    mocker.patch.object(aging_archive, "_root", lambda: root)
    mocker.patch.object(aging_archive.shutil, "disk_usage",
                        lambda p: _Usage(100 * 2**30, 1 * 2**30, 99 * 2**30))

    def _boom(src, dst):
        raise OSError("No space left on device")

    mocker.patch.object(aging_archive, "_gzip_copy", _boom)
    res = aging_archive.archive_test("t2", task={"status": "completed"},
                                     full=False, upload_idh=False)
    assert res["state"] == "failed"
    assert "已清理半包" in res["error"]
    # 目标目录不应残留
    assert not list(root.rglob("meta.json"))
    assert not (root / "NO_WO").exists()
