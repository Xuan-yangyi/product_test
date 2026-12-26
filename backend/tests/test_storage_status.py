"""P1-8：磁盘/日志/DB/备份 上限与告警。"""
import json

from backend.config import Config
from backend.services import storage_service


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


def test_storage_status_shape(tmp_path, mocker):
    cfg, data, log = _dirs(tmp_path, mocker)
    (data / "results.db").write_bytes(b"x" * (2 * 1024 * 1024))
    (log / "a.log").write_text("x" * (2 * 1024 * 1024))
    out = storage_service.storage_status(force=True)
    assert out["level"] == "ok"
    assert out["warnings"] == []
    assert out["results_db_mb"] > 0
    assert out["log_mb"] > 0
    assert "disk" in out and "limits" in out


def test_storage_warns_on_log_limit(tmp_path, mocker):
    cfg, data, log = _dirs(tmp_path, mocker)
    (cfg / "storage_config.json").write_text(
        json.dumps({"log_dir_max_mb": 0.000001}), encoding="utf-8")
    (log / "a.log").write_text("x" * (2 * 1024 * 1024))
    out = storage_service.storage_status(force=True)
    assert out["level"] == "warn"
    assert any("日志目录" in w for w in out["warnings"])


def test_storage_warns_on_disk_threshold(tmp_path, mocker):
    cfg, data, log = _dirs(tmp_path, mocker)
    (cfg / "storage_config.json").write_text(
        json.dumps({"disk_warn_percent": 0.1}), encoding="utf-8")
    out = storage_service.storage_status(force=True)
    assert out["level"] in ("warn", "critical")
    assert any("磁盘使用" in w for w in out["warnings"])
