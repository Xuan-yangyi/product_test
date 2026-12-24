"""工单重新拉取时保留设备回读的 SN/MAC。"""
from backend.services import idh_service


def test_save_work_order_preserves_device_readback_identity(tmp_path, mocker):
    import json
    import sqlite3
    from backend.config import Config

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    base = {"test_code": "TEST1234", "wo_no": "WO1", "sn_list": ["DEV1"]}
    idh_service.save_work_order({
        **base,
        "items": [{"sn": "SN-REAL", "device_sn": "DEV1",
                   "mac0": "e0a509030e97", "mac1": "e0a509030e33",
                   "sn_readback": True}],
    })
    # 平台重新拉取只返回待测项，不带回读 SN/MAC
    idh_service.save_work_order({
        **base,
        "items": [{"sn": "", "device_sn": "DEV1", "mac0": "", "mac1": ""}],
    })

    con = sqlite3.connect(tmp_path / "results.db")
    con.row_factory = sqlite3.Row
    try:
        row = con.execute(
            "SELECT payload_json FROM idh_work_orders WHERE test_code=?",
            ("TEST1234",)).fetchone()
        item = json.loads(row["payload_json"])["items"][0]
    finally:
        con.close()
    assert item["sn"] == "SN-REAL"
    assert item["mac0"] == "e0a509030e97"
    assert item["mac1"] == "e0a509030e33"
    assert item["sn_readback"] is True
