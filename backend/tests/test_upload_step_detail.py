"""upload_test_files 缺失/失败时必须把原因写进步骤详情（P1-5/P1-6）。"""
from backend.config import Config
from backend.services.config_service import ConfigService


def _upload_step():
    cs = ConfigService()
    steps = cs.build_test_steps("se13_interface_test", "SE13", {"params": {}})
    return next(s for s in steps if s.name == "upload_test_files")


def test_upload_no_ssh_reports_detail(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    ctx = {"test_id": "t", "test_type": "se13_interface_test", "params": {}}

    assert _upload_step().execute(ctx) is False
    assert "SSH" in ctx["_step_details"]["upload_test_files"]


def test_upload_missing_local_dir_reports_detail(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)  # 故意不存在 SE13_test_files
    ctx = {
        "test_id": "t",
        "test_type": "se13_interface_test",
        "params": {},
        "ssh_client": object(),
    }

    assert _upload_step().execute(ctx) is False
    detail = ctx["_step_details"]["upload_test_files"]
    assert "本地目录不存在" in detail and "SE13_test_files" in detail
