"""返工功能开关（cfg/rework_config.json）单元测试。"""
from __future__ import annotations

import json

from backend.services import rework_config


def _point_to(monkeypatch, tmp_path, raw: str | None):
    path = tmp_path / "rework_config.json"
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
    monkeypatch.setattr(rework_config, "CONFIG_PATH", path)


def test_missing_file_means_disabled(monkeypatch, tmp_path):
    _point_to(monkeypatch, tmp_path, None)
    assert rework_config.rework_enabled() is False


def test_enabled_true(monkeypatch, tmp_path):
    _point_to(monkeypatch, tmp_path, json.dumps({"enabled": True}))
    assert rework_config.rework_enabled() is True


def test_enabled_false(monkeypatch, tmp_path):
    _point_to(monkeypatch, tmp_path, json.dumps({"enabled": False}))
    assert rework_config.rework_enabled() is False


def test_non_bool_truthy_not_accepted(monkeypatch, tmp_path):
    """只认 JSON true；"yes"/1 这类误配置按关闭处理。"""
    for raw in ('{"enabled": "yes"}', '{"enabled": 1}', "[]", "null"):
        _point_to(monkeypatch, tmp_path, raw)
        assert rework_config.rework_enabled() is False


def test_invalid_json_falls_back_to_disabled(monkeypatch, tmp_path):
    _point_to(monkeypatch, tmp_path, "{not json")
    assert rework_config.rework_enabled() is False
