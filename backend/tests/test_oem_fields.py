"""SE13 OEM burn field contract.

SE13 ships with SN/MAC0/MAC1 already in boot1, so the burn script must only
update DEVICE_SN (burn_oem.sh field SN1) plus the product fields.  Writing
SN0/MAC0/MAC1 would erase the values that came with the device.
"""


def test_se13_writes_device_sn_and_product_fields_only():
    from backend.services.oem_service import build_burn_fields

    fields = build_burn_fields(
        "SE13",
        {"sn0": "SN0-PLACEHOLDER", "sn1": "HQDZTE0BFABBC0000"},
        None,
        {"product": "SE13", "chip": "CV84X6", "hw_version": "V1.0"},
        {"fixed": {"vender": "SOPHGO"}},
        "0x01",
        "S64-A0-A3-10",
        "cv84x6_se13v1_32G",
    )
    values = dict(fields)

    assert values["SN1"] == "HQDZTE0BFABBC0000"
    assert "SN0" not in values
    assert "MAC0" not in values
    assert "MAC1" not in values
    assert values["DTS_TYPE"] == "cv84x6_se13v1_32G"
    assert values["PRODUCT"] == "SE13"
    assert values["PRODUCT_TYPE"] == "0x01"
    assert values["INTERFACE_FLAG"] == "0x00"


def test_other_lines_still_write_sn_and_mac():
    from backend.services.oem_service import build_burn_fields

    fields = build_burn_fields(
        "SM13",
        {"sn0": "SN0", "sn1": "DEV1"},
        {"mac0": "E0A509030001", "mac1": "E0A509030002"},
        {"product": "SM13", "chip": "CV84X2", "hw_version": "V1"},
        {"fixed": {"vender": "SOPHGO"}},
        "0x16",
        "8G",
        "config-cv84x6_sm13f1_8G",
    )
    values = dict(fields)

    assert values["SN0"] == "SN0"
    assert values["SN1"] == "DEV1"
    assert values["MAC0"] == "E0A509030001"
    assert values["MAC1"] == "E0A509030002"


def test_manual_device_sn_creates_and_reuses_pool_row(tmp_path, mocker):
    from backend.config import Config
    from backend.services.oem_service import OemService

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    svc = OemService()
    rid = svc._ensure_manual_sn_row("SE13", "TESTMANUAL001")
    assert rid > 0
    assert svc._ensure_manual_sn_row("SE13", "TESTMANUAL001") == rid

    con = svc._db()
    try:
        row = con.execute("SELECT sn0,sn1,status,batch FROM oem_sn_pool WHERE id=?",
                          (rid,)).fetchone()
    finally:
        con.close()
    assert dict(row) == {"sn0": "TESTMANUAL001", "sn1": "TESTMANUAL001",
                         "status": "unused", "batch": "MANUAL"}


def test_oem_default_hw_version_is_v1_0():
    """规则文件 SM13/SE13 是 V1.0，调用方漏传时不能写回 V1。"""
    from backend.services.production.oem_text import default_fields

    fields = default_fields("SN0", "DEV1", "e0a509030001", "e0a509030002",
                            {"product": "SM13", "chip": "CV84X6"})
    assert fields["HW_VERSION"] == "V1.0"
