"""Test configuration and fixtures"""
import shutil
import tempfile
from pathlib import Path

import pytest


def pytest_configure(config):
    # The production managers open SQLite and recover sessions at import time.
    # Isolate them before test modules import backend.main, even on a test box.
    source = Path(__file__).resolve().parents[2]
    temp = tempfile.TemporaryDirectory(prefix="product-test-")
    config.add_cleanup(temp.cleanup)
    root = Path(temp.name)
    (root / "data").mkdir()
    (root / "cfg").mkdir()
    shutil.copy2(source / "VERSION", root)
    for ini in (source / "cfg").glob("*.ini"):
        shutil.copy2(ini, root / "cfg")
    for directory in (source / "cfg").glob("*_cfg"):
        shutil.copytree(directory, root / "cfg" / directory.name)
    env = pytest.MonkeyPatch()
    env.setenv("ATHENA2_ROOT", str(root))
    config.add_cleanup(env.undo)


@pytest.fixture(scope="session")
def app():
    """FastAPI app fixture"""
    from backend.main import app
    return app


@pytest.fixture
def client(app):
    """HTTP test client"""
    from fastapi.testclient import TestClient
    return TestClient(app)


@pytest.fixture
def capture_root(tmp_path, monkeypatch):
    from backend.config import Config
    from backend.services import storage_service

    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(storage_service, "LEGACY_DATA", tmp_path)
    monkeypatch.setattr(storage_service, "CONFIG_PATH", tmp_path / "storage.json")
    return tmp_path


@pytest.fixture
def mock_serial(mocker):
    """Mock SerialClient"""
    try:
        from backend.engine.serial_client import SerialClient
        mocker.patch.object(SerialClient, 'open', return_value=True)
        mocker.patch.object(SerialClient, 'close')
        mocker.patch.object(SerialClient, 'send_cmd', return_value="PASS: test")
        return SerialClient
    except ImportError:
        pytest.skip("SerialClient not available")


@pytest.fixture
def mock_ssh(mocker):
    """Mock SSHClient"""
    try:
        from backend.engine.ssh_client import SSHClient
        mocker.patch.object(SSHClient, 'connect', return_value=True)
        mocker.patch.object(SSHClient, 'exec_cmd', return_value=("PASS: test", "", 0))
        return SSHClient
    except ImportError:
        pytest.skip("SSHClient not available")


@pytest.fixture
def test_steps():
    """Create test steps for testing"""
    from backend.models.test_case import TestStep

    def make_step(name, should_pass=True):
        def execute(ctx):
            return should_pass
        return TestStep(
            name=name,
            label=name.replace("_", " ").title(),
            execute=execute,
            timeout=5,
            required=True,
        )

    return [make_step(f"step_{i}") for i in range(5)]
