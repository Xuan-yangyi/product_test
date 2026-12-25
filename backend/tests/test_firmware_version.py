"""固件版本 manifest 解析/精确比对测试。"""
import json

import pytest

from backend.services import firmware_version as fwv

BM_VERSION = """SophonSDK(CV84X6) 2.4
sophon-soc-libsophon : 0.4.16
sophon-soc-libsophon-dev : 0.4.16
sophon-media-soc-sophon-ffmpeg : 2.4.0
sophon-media-soc-sophon-opencv : 2.4.0
BL2 cv84x6:lts-v2.14.2-51-g9a4f880f3-dirty Built : 13:15:1
BL31 cv84x6:lts-v2.14.2-51-g9a4f880f3-dirty Built : 13:15:1
U-Boot 2021.10-00202-gfdef2aaa21 (Dec 24 2026 - 13:15:09 +0800) cvitek_sophgo
KernelVersion : Linux sophon 5.10.4-f731ca791-sophon-custom-00646-gf731ca791732 #1 SMP Mon Dec 21 07:36:12 CST 2026 aarch64 aarch64 aarch64 GNU/Linux
"""


def _manifest(tmp_path, **over):
    data = {
        "line": "SE13",
        "sdk": "2.4",
        "libsophon": "0.4.16",
        "uboot": "2021.10-00202-gfdef2aaa21",
        "kernel": "5.10.4-f731ca791-sophon-custom-00646-gf731ca791732",
    }
    data.update(over)
    p = tmp_path / "fw_version.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_parse_bm_version_fields():
    actual = fwv.parse_bm_version(BM_VERSION)
    assert actual["sdk"] == "2.4"
    assert actual["libsophon"] == "0.4.16"
    assert actual["uboot"] == "2021.10-00202-gfdef2aaa21"
    assert actual["kernel"] == "5.10.4-f731ca791-sophon-custom-00646-gf731ca791732"


def test_compare_exact_commit_pass_ignores_bl2_bl31(tmp_path):
    ok, detail = fwv.check_text(BM_VERSION, _manifest(tmp_path))
    assert ok, detail
    # BL2/BL31 的 -dirty 不参与判断
    assert "BL2" not in detail
    assert "BL31" not in detail


def test_compare_uboot_commit_mismatch_fails(tmp_path):
    p = _manifest(tmp_path, uboot="2021.10-00202-gabcdef123")
    ok, detail = fwv.check_text(BM_VERSION, p)
    assert not ok
    assert "uboot" in detail
    assert "2021.10-00202-gabcdef123" in detail


def test_compare_kernel_commit_mismatch_fails(tmp_path):
    p = _manifest(tmp_path, kernel="5.10.4-f731ca791-sophon-custom-00646-g000000000000")
    ok, detail = fwv.check_text(BM_VERSION, p)
    assert not ok
    assert "kernel" in detail


def test_manifest_missing_required_field(tmp_path):
    p = _manifest(tmp_path)
    data = json.loads(p.read_text(encoding="utf-8"))
    data.pop("kernel")
    p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(fwv.FirmwareVersionError):
        fwv.load_manifest(p)


def test_find_manifest_prefers_explicit_param(tmp_path):
    p = _manifest(tmp_path)
    found = fwv.find_manifest("SE13", {"fw_manifest": str(p)})
    assert found == p
