"""屏幕抓图/检测的 ffmpeg 路径：不依赖 root 服务 PATH。"""
import json
import subprocess
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.api import camera as camera_api
from backend.services import hdmi_camera_service as hdmi


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("PT_FFMPEG", raising=False)
    monkeypatch.delenv("HDMI_FFMPEG", raising=False)


def _fake_exe(tmp_path, name="ffmpeg"):
    p = tmp_path / name
    p.write_text("#!/bin/sh\n")
    p.chmod(0o755)
    return p


def test_pt_ffmpeg_env_wins(tmp_path, monkeypatch):
    fake = _fake_exe(tmp_path)
    monkeypatch.setenv("PT_FFMPEG", str(fake))
    assert hdmi._ffmpeg_bin() == str(fake)


def test_latest_sophon_candidate_used(tmp_path, monkeypatch):
    fake = _fake_exe(tmp_path)
    monkeypatch.setattr(hdmi, "_FFMPEG_CANDIDATES", [str(fake)])
    monkeypatch.setattr(hdmi.shutil, "which", lambda _n: None)
    assert hdmi._ffmpeg_bin() == str(fake)


def test_missing_ffmpeg_lists_searched_paths(monkeypatch):
    monkeypatch.setattr(hdmi, "_FFMPEG_CANDIDATES", ["/opt/sophon/sophon-ffmpeg-latest/bin/ffmpeg"])
    monkeypatch.setattr(hdmi.shutil, "which", lambda _n: None)
    with pytest.raises(RuntimeError) as ei:
        hdmi._ffmpeg_bin()
    msg = str(ei.value)
    assert "找不到 ffmpeg" in msg
    assert "/opt/sophon/sophon-ffmpeg-latest/bin/ffmpeg" in msg


def test_snapshot_uses_absolute_ffmpeg(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"jpeg-bytes", stderr=b"")

    monkeypatch.setattr(hdmi, "_ffmpeg_bin",
                        lambda: "/opt/sophon/sophon-ffmpeg-latest/bin/ffmpeg")
    monkeypatch.setattr(hdmi.subprocess, "run", fake_run)
    data = hdmi.snapshot_jpeg("rtsp://192.168.150.10:554/stream1")
    assert data == b"jpeg-bytes"
    assert calls and calls[0][0] == "/opt/sophon/sophon-ffmpeg-latest/bin/ffmpeg"


def test_screen_snapshot_503_has_clear_detail(monkeypatch):
    monkeypatch.setattr(hdmi, "load_config",
                        lambda: {"screen": {"rtsp": "rtsp://x"}})
    monkeypatch.setattr(hdmi, "snapshot_jpeg",
                        lambda *_a, **_k: (_ for _ in ()).throw(
                            RuntimeError("找不到 ffmpeg，已搜索: /opt/...")))
    with pytest.raises(HTTPException) as ei:
        camera_api.screen_snapshot()
    assert ei.value.status_code == 503
    assert "找不到 ffmpeg" in ei.value.detail


def test_camera_config_example_has_expected_ips():
    p = Path(__file__).resolve().parents[2] / "cfg" / "camera_config.json.example"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    assert "192.168.150.9" in cfg["front"]["rtsp"]
    assert "192.168.150.10" in cfg["screen"]["rtsp"]
    assert "192.168.150.8" in cfg["back"]["rtsp"]
