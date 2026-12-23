"""Work-order → OEM pool import tests.

SE13 work orders may only carry a Device SN (no SN/MAC).  The pool's SN1
column feeds burn_oem.sh SN1, i.e. the OEM DEVICE_SN field, so it must be
filled from the platform's device_sn rather than from the SN.
"""
from backend.services import idh_service


def test_import_uses_device_sn_for_sn1(tmp_path, mocker):
    from backend.config import Config

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    data = {
        "wo_no": "WO-SE13",
        "test_code": "ABCD1234",
        "items": [
            # 同时下发 SN 和 Device SN：两者不同，OEM 必须写 Device SN
            {"sn": "SN0001", "device_sn": "DEV0001", "mac0": "", "mac1": ""},
            # 只有 Device SN 的 SE13 行：sn 已回填为 device_sn
            {"sn": "DEV0002", "device_sn": "DEV0002", "mac0": "", "mac1": ""},
        ],
        "sn_list": ["SN0001", "DEV0002"],
        "production_qty": 0,
    }
    mocker.patch.object(idh_service, "fetch_work_order", return_value=data)
    mocker.patch.object(idh_service, "_load", return_value={
        "line": "SE13",
        "partition": {"enabled": False},
    })

    res = idh_service.import_work_order_sns("WO-SE13", "ABCD1234", "SE13")

    assert res["inserted"] == 2
    assert res["errors"] == []
    from backend.services.oem_service import get_oem_service

    con = get_oem_service()._db()
    try:
        rows = {r["sn0"]: r["sn1"] for r in con.execute(
            "SELECT sn0, sn1 FROM oem_sn_pool WHERE line='SE13'")}
    finally:
        con.close()
    assert rows == {"SN0001": "DEV0001", "DEV0002": "DEV0002"}


def test_canonical_device_sn_only_item():
    items = idh_service._canonical_items({
        "items": [{"device_sn": "HQDZTE0BFABBC0000"}],
    })
    assert items == [{
        "sn": "HQDZTE0BFABBC0000",
        "device_sn": "HQDZTE0BFABBC0000",
        "mac0": "",
        "mac1": "",
    }]
