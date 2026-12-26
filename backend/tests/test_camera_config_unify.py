"""相机地址统一读 cfg/camera_config.json（front=.9/screen=.10/back=.8）。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sn_monitor"))
sys.path.insert(0, str(ROOT / "sn_monitor" / "deploy"))

import camera_config  # noqa: E402
import apply_camera_config as acc  # noqa: E402


@pytest.fixture(autouse=True)
def _cfg(tmp_path, monkeypatch):
    p = tmp_path / "camera_config.json"
    p.write_text(json.dumps({
        "front": {"rtsp": "rtsp://admin:123456@192.168.150.9:554/stream2"},
        "screen": {"rtsp": "rtsp://192.168.150.10:554/stream1"},
        "back": {"rtsp": "rtsp://admin:123456@192.168.150.8:554/stream1"},
    }), encoding="utf-8")
    monkeypatch.setenv("PT_CAMERA_CONFIG", str(p))
    for var in ("PREVIEW_RTSP_FRONT", "PREVIEW_RTSP_BACK",
                "PT_CAMERA_FRONT_RTSP", "PT_CAMERA_SCREEN_RTSP"):
        monkeypatch.delenv(var, raising=False)
    yield


def test_rtsp_reads_config():
    assert camera_config.rtsp("front").endswith("192.168.150.9:554/stream2")
    assert camera_config.rtsp("screen").endswith("192.168.150.10:554/stream1")
    assert camera_config.rtsp("back").endswith("192.168.150.8:554/stream1")


def test_env_override_wins(monkeypatch):
    monkeypatch.setenv("PREVIEW_RTSP_FRONT", "rtsp://x/front")
    assert camera_config.rtsp("front") == "rtsp://x/front"


def test_rewrite_mediamtx_sources(tmp_path):
    yml = tmp_path / "mediamtx.yml"
    yml.write_text("""paths:
  cam_front:
    source: publisher
  cam_screen_raw:
    source: rtsp://192.168.150.9:554/stream1
    rtspTransport: tcp
  cam_front_passthrough:
    source: rtsp://admin:123456@192.168.150.9:554/stream2
    rtspTransport: tcp
""", encoding="utf-8")
    cfg = camera_config.load()
    changed = acc.rewrite_mediamtx(yml, cfg)
    text = yml.read_text(encoding="utf-8")
    assert changed == [str(yml)]
    assert "source: rtsp://192.168.150.10:554/stream1" in text
    assert "source: rtsp://admin:123456@192.168.150.9:554/stream2" in text


def test_apply_systemd_writes_dropins(tmp_path):
    root = tmp_path / "systemd"
    root.mkdir()
    (root / "pt-preview-relay.service").write_text("", encoding="utf-8")
    (root / "pt-preview-supervisor.service").write_text("", encoding="utf-8")
    written = acc.apply_systemd(camera_config.load(), root)
    assert len(written) == 2
    relay = (root / "pt-preview-relay.service.d" / "override.conf").read_text()
    sup = (root / "pt-preview-supervisor.service.d" / "override.conf").read_text()
    assert "192.168.150.9:554/stream2" in relay
    assert "192.168.150.8:554/stream1" in sup
