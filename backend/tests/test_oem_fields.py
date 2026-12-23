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
