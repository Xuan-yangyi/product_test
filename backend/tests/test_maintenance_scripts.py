"""Exercise packaging and soak control with temporary files and mocked devices/services."""
import json
import shutil
import sys
import tarfile
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import ota_update as ota
from scripts import soak_production as soak


@pytest.fixture
def update(tmp_path: Path, monkeypatch):
    root = tmp_path / "installed"
    new = tmp_path / "new"
    for folder, version in [(root, "1"), (new, "2")]:
        (folder / "backend").mkdir(parents=True)
        (folder / "backend/main.py").write_text(f"VERSION = {version}")
        (folder / "frontend/dist").mkdir(parents=True)
        (folder / "frontend/dist/index.html").write_text(version)
        (folder / "VERSION").write_text(version)
    (root / "data").mkdir()
    (root / "data/results.db").write_bytes(b"production data")
    (new / "docs").mkdir()
    (new / "docs/news").write_text("new docs")
    (new / "install.sh").write_text("new script")
    status = tmp_path / "status.json"

    def download(url, dest, reporter):
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tmp_path / "package.tar.gz", dest)

    monkeypatch.setattr(ota, "download", download)
    monkeypatch.setattr(ota, "service_restart", Mock())
    monkeypatch.setattr(ota, "restart_ui_if_active", Mock())
    monkeypatch.setattr(ota, "health_version", Mock(return_value=""))
    monkeypatch.setattr(ota, "wait_health", Mock(return_value=True))

    def run():
        package = tmp_path / "package.tar.gz"
        with tarfile.open(package, "w:gz") as archive:
            archive.add(new, arcname="pkg")
        monkeypatch.setattr(sys, "argv", ["ota_update.py", "--root", str(root), "--version", "2",
                                          "--url", "offline", "--sha256", ota.sha256_file(package),
                                          "--status", str(status)])
        code = ota.main()
        assert (root / "data/results.db").read_bytes() == b"production data"
        return code, json.loads(status.read_text())

    return root, new, run


def test_success_and_health_check(update):
    root, _, run = update
    code, status = run()
    assert code == 0 and status["state"] == "done"
    assert (root / "frontend/dist/index.html").read_text() == "2"
    assert (root / "docs/news").is_file()
    assert ota.wait_health.call_args.args[1] == "2"


@pytest.mark.parametrize("reason", ["health", "partial", "syntax"])
def test_rollback_restores_original_tree(update, monkeypatch, reason):
    root, new, run = update
    if reason == "health":
        ota.wait_health.side_effect = [False, True]
    elif reason == "syntax":
        (new / "backend/main.py").write_text("if:")
    else:
        install = ota.install_item

        def interrupted(*args):
            result = install(*args)
            if args[2] == "docs":
                raise OSError("copy interrupted")
            return result

        monkeypatch.setattr(ota, "install_item", interrupted)
    code, status = run()
    assert code == 1 and "已回滚" in status["message"]
    assert (root / "VERSION").read_text() == "1"
    assert (root / "backend/main.py").read_text() == "VERSION = 1"
    assert (root / "frontend/dist/index.html").read_text() == "1"
    assert not (root / "docs").exists() and not (root / "install.sh").exists()
    assert ota.wait_health.call_args.args[1] == "1"


def test_missing_version_is_rejected_before_install(update):
    root, new, run = update
    (new / "VERSION").unlink()
    code, status = run()
    assert code == 1 and "VERSION" in status["message"]
    assert (root / "backend/main.py").read_text() == "VERSION = 1"
    ota.service_restart.assert_not_called()


def test_soak_stops_after_three_failed_preparations(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["soak", "--out", str(tmp_path), "--max-cycles", "6"])
    monkeypatch.setattr(soak, "enter_uboot", Mock(return_value=""))
    monkeypatch.setattr(soak.time, "sleep", Mock())
    monkeypatch.setattr(soak, "get_pair", Mock(side_effect=AssertionError("no device")))
    soak.main()
    assert soak.enter_uboot.call_count == 3
    assert len((tmp_path / "results.jsonl").read_text().splitlines()) == 3
    assert "连续 3 轮" in (tmp_path / "runner.log").read_text()
