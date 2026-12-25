"""单次生产按 DTS_TYPE 判断产品线并切到对应产品 TFTP 目录。"""
import pytest

from backend.services.production.flow_manager import (
    apply_dts_line_inference, auto_product_tftp_root, line_from_dts,
)
from backend.api.production_api import BatchTasksRequest, LoopRequest


@pytest.mark.parametrize("dts,expected", [
    ("cv84x6_se13v1_32G", "SE13"),
    ("CV84X6_SE13V1_8G", "SE13"),
    ("cv84x6_sm13v1_32G", "SM13"),
    ("cv84x6_sm13v2_64G", "SM13"),
    ("cv84x6_wevb_emmc", ""),
    ("", ""),
])
def test_line_from_dts(dts, expected):
    assert line_from_dts(dts) == expected


def test_dts_switches_line_and_product_defaults():
    params = {
        "line": "SM13", "dts_type": "cv84x6_se13v1_32G",
        "product": "SM13", "product_type": "0x16",
        "module_type": "S64-N3-83-10", "test_type": "sm13_interface_test",
    }
    out = apply_dts_line_inference(params)
    assert out["line"] == "SE13"
    assert out["product"] == "SE13"
    assert out["product_type"] == "0x01"
    assert out["module_type"] == "S64-A0-A3-10"
    assert out["test_type"] == "se13_interface_test"


def test_same_line_keeps_user_fields():
    params = {
        "line": "SM13", "dts_type": "cv84x6_sm13v1_32G",
        "product": "SM13", "product_type": "0x16",
        "module_type": "S64-N3-83-10", "test_type": "sm13_interface_test",
    }
    out = apply_dts_line_inference(params)
    assert out["line"] == "SM13"
    assert out["test_type"] == "sm13_interface_test"


def test_unknown_dts_keeps_line():
    params = {"line": "SM13", "dts_type": "cv84x6_wevb_emmc"}
    out = apply_dts_line_inference(params)
    assert out["line"] == "SM13"
    assert out["dts_type"] == "cv84x6_wevb_emmc"


def test_auto_product_tftp_root_only_for_known_line_and_dir(tmp_path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    f = tmp_path / "fw.bin"
    f.write_bytes(b"x")

    # 目录固件包才启用；目录名来自 product_tftp_dir（被 mock 到 tmp）
    import backend.services.production.flow_manager as fm
    orig = fm.product_tftp_dir
    try:
        fm.product_tftp_dir = lambda line: tmp_path / line
        assert auto_product_tftp_root("SE13", pkg) == tmp_path / "SE13"
        assert auto_product_tftp_root("SM13", pkg) == tmp_path / "SM13"
        assert auto_product_tftp_root("SE13", f) is None
        assert auto_product_tftp_root("SE9", pkg) is None
    finally:
        fm.product_tftp_dir = orig


def test_loop_params_and_batch_infer_line_from_dts(mocker):
    from backend.api import production_api

    # LoopRequest：只传 DTS，不传 line（默认 SM13）
    p = production_api._loop_params(LoopRequest(
        dts_type="cv84x6_se13v1_32G",
        device_ip="10.0.0.5", server_ip="10.0.0.1"))
    assert p["line"] == "SE13"
    assert p["test_type"] == "se13_interface_test"
    assert p["product"] == "SE13"

    # batch 接口：parse（不实际创建任务）也应拿到 SE13
    req = BatchTasksRequest(station_nos=[1], dts_type="cv84x6_se13v1_32G",
                            test_type="sm13_interface_test")
    inferred = production_api.apply_dts_line_inference({
        "line": req.line or "SM13", "dts_type": req.dts_type,
        "product": req.product, "test_type": req.test_type,
    })
    assert inferred["line"] == "SE13"
    assert inferred["test_type"] == "se13_interface_test"


def test_start_flow_api_infers_line(monkeypatch):
    from backend.api import production_api
    from backend.api.production_api import FlowRequest

    captured = {}

    class FakeFM:
        def start(self, params):
            captured.update(params)
            return {"flow_id": "f1"}

    monkeypatch.setattr(production_api, "get_flow_manager", lambda: FakeFM())
    import backend.services.network_service as ns
    monkeypatch.setattr(ns, "get_ip_for_peer", lambda ip: "192.168.150.1")

    out = production_api.start_flow(FlowRequest(
        line="SM13", dts_type="cv84x6_se13v1_32G",
        device_ip="192.168.150.5", uboot_ip="192.168.150.2"))
    assert out["code"] == 0
    assert captured["line"] == "SE13"
    assert captured["product"] == "SE13"
    assert captured["product_type"] == "0x01"
    assert captured["test_type"] == "se13_interface_test"
