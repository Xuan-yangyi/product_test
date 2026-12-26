"""E-12 配置错误健壮性：坏 ini 不能抛异常/500，check_config_files 能报出文件。

现场场景：错误 ini（缺 section 头、重复 section、坏插值、缺 =）不应影响
其他测试用例，平台也不应崩。
"""
import sys
from pathlib import Path

import pytest

web_dir = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(web_dir))

from backend.config import Config  # noqa: E402
from backend.services.config_service import ConfigService  # noqa: E402

BAD_CASES = {
    "no_section.ini": "garbage line\n[ok]\na=1\n",
    "dup_section.ini": "[a]\nx=1\n[a]\ny=2\n",
    "bad_interp.ini": "[a]\nx=100%\n",
    "missing_eq.ini": "[a]\nnokey\nx=1\n",
}


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "CFG_DIR", tmp_path)
    return tmp_path


def test_bad_ini_returns_empty_parser(cfg_dir):
    (cfg_dir / "bad.ini").write_text("garbage line\n[a]\nx=1\n", encoding="utf-8")
    cs = ConfigService()
    parser = cs._read_ini("bad.ini")
    # 不抛异常，返回空配置
    assert parser.sections() == []


def test_good_ini_still_parsed(cfg_dir):
    (cfg_dir / "good.ini").write_text("[a]\nx=1\n", encoding="utf-8")
    cs = ConfigService()
    parser = cs._read_ini("good.ini")
    assert parser.get("a", "x") == "1"


@pytest.mark.parametrize("name,text", sorted(BAD_CASES.items()))
def test_check_config_files_reports_each_bad_case(cfg_dir, name, text):
    (cfg_dir / name).write_text(text, encoding="utf-8")
    cs = ConfigService()
    problems = cs.check_config_files()
    files = [p["file"] for p in problems]
    assert str(cfg_dir / name) in files
    assert problems[0]["error"]


def test_check_config_files_clean_when_valid(cfg_dir):
    (cfg_dir / "ok.ini").write_text("[a]\nx=1\n", encoding="utf-8")
    profiles = cfg_dir / "profiles" / "P1"
    profiles.mkdir(parents=True)
    (profiles / "OEMconfig.ini").write_text("[oem]\nPRODUCT=SE13\n", encoding="utf-8")
    cs = ConfigService()
    assert cs.check_config_files() == []


def test_missing_ini_still_returns_empty(cfg_dir):
    cs = ConfigService()
    parser = cs._read_ini("nope.ini")
    assert parser.sections() == []
