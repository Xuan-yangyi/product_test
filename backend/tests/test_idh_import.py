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
            {"sn": "SN0001", "device_sn": "DEV0001", "mac0": "", "mac1": "",
             "sn_from_device": False},
            # 只有 Device SN 的 SE13 行：SN 留空，等设备回读
            {"sn": "", "device_sn": "DEV0002", "mac0": "", "mac1": "",
             "sn_from_device": True},
        ],
        # 测试/回填用 SN 优先；只有 Device SN 的行才用 Device SN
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
        "sn": "",
        "device_sn": "HQDZTE0BFABBC0000",
        "mac0": "",
        "mac1": "",
        "sn_from_device": True,
        "test_key": "HQDZTE0BFABBC0000",
    }]


def test_canonical_drops_sn_that_is_only_a_device_sn_copy():
    # 平台把 SN 回填成 Device SN：SE13 界面不应再显示一遍 SN
    items = idh_service._canonical_items({
        "product_model": "SE13(S64-A0-A3-10)",
        "items": [{"sn": "HQDZTE0BFABBC0000",
                   "device_sn": "HQDZTE0BFABBC0000"}],
    })
    assert items[0]["sn"] == ""
    assert items[0]["device_sn"] == "HQDZTE0BFABBC0000"
    assert items[0]["sn_from_device"] is True


def test_canonical_keeps_sm13_sn_when_equal_to_device_sn():
    # SM13 这类工单 SN 与 Device SN 恰好相同，但不能当成 Device-SN-only 清空
    items = idh_service._canonical_items({
        "product_model": "SM13",
        "items": [{"sn": "HQDZTM0BFABBB0000",
                   "device_sn": "HQDZTM0BFABBB0000"}],
    })
    assert items[0]["sn"] == "HQDZTM0BFABBB0000"
    assert items[0]["sn_from_device"] is False


def test_canonical_keeps_independent_sn():
    items = idh_service._canonical_items({
        "items": [{"sn": "SN0001", "device_sn": "DEV0001",
                   "mac0": "", "mac1": ""}],
    })
    assert items[0]["sn"] == "SN0001"
    assert items[0]["device_sn"] == "DEV0001"
    assert items[0]["sn_from_device"] is False


def test_canonical_legacy_sn_only_row_keeps_sn():
    items = idh_service._canonical_items({"items": [{"sn": "SNLEGACY"}]})
    assert items[0]["sn"] == "SNLEGACY"
    assert items[0]["device_sn"] == "SNLEGACY"
    assert items[0]["sn_from_device"] is False


def test_detail_shows_device_readback(tmp_path, mocker):
    from backend.config import Config

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    from backend.services import idh_service

    data = idh_service._normalize_order_data({
        "wo_no": "WO1",
        "test_code": "ABCD1234",
        "items": [{"device_sn": "DEV1"}],
        "sn_required": False,
        "mac_required": False,
    }, "ABCD1234")
    idh_service.save_work_order(data)

    row = idh_service.get_work_order_detail("ABCD1234")["items"][0]
    assert row["sn"] == ""
    assert row["device_sn"] == "DEV1"
    assert row["sn_from_device"] is True
    assert row["sn_readback"] is False

    idh_service.record_device_identity(
        "DEV1", "SN_REAL", "E0A509030001", "E0A509030002", source="test")

    detail = idh_service.get_work_order_detail("ABCD1234")
    row = detail["items"][0]
    assert row["sn"] == "SN_REAL"
    assert row["mac0"] == "E0A509030001"
    assert row["mac1"] == "E0A509030002"
    assert row["sn_readback"] is True
    assert row["identity_source"] == "test"
    assert row["test_key"] == "DEV1"          # 测试键不能被回读 SN 改掉
    # 回读值也写进工单快照本身，历史/详情页都同步
    order_item = detail["order"]["items"][0]
    assert order_item["sn"] == "SN_REAL"
    assert order_item["mac0"] == "E0A509030001"
    assert order_item["mac1"] == "E0A509030002"
    assert order_item["test_key"] == "DEV1"


def test_detail_hides_legacy_backfilled_sn(tmp_path, mocker):
    from backend.config import Config

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    from backend.services import idh_service

    # 旧快照：没有 sn_from_device，sn 被回填成 Device SN
    data = {
        "wo_no": "WO2",
        "test_code": "EFGH5678",
        "product_model": "SE13(S64-A0-A3-10)",
        "items": [{"sn": "DEV9", "device_sn": "DEV9"}],
        "sn_list": ["DEV9"],
        "sn_count": 1,
    }
    idh_service.save_work_order(data)

    row = idh_service.get_work_order_detail("EFGH5678")["items"][0]
    assert row["sn"] == ""
    assert row["device_sn"] == "DEV9"
    assert row["sn_from_device"] is True


def test_display_order_keeps_legacy_sm13_sn(tmp_path, mocker):
    from backend.config import Config

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    from backend.services import idh_service

    out = idh_service._display_order({
        "product_model": "SM13",
        "items": [{"sn": "SNLEGACY", "device_sn": "SNLEGACY"}],
    })
    assert out["items"][0]["sn"] == "SNLEGACY"
    assert out["items"][0]["sn_from_device"] is False


def test_interface_claims_follow_work_order_order(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    from backend.services import idh_service

    data = idh_service._normalize_order_data({
        "wo_no": "WO1", "test_code": "ABCD1234",
        "items": [{"device_sn": "DEV-A"}, {"device_sn": "DEV-B"},
                  {"device_sn": "DEV-C"}],
    }, "ABCD1234")
    idh_service.save_work_order(data)

    a1 = idh_service.claim_next_work_order_sn("ABCD1234", "WO1", "taskA")
    b1 = idh_service.claim_next_work_order_sn("ABCD1234", "WO1", "taskB")
    assert [a1["device_sn"], b1["device_sn"]] == ["DEV-A", "DEV-B"]

    # 同一任务再次领取，未完成/失败的 claim 会复用原 SN
    assert idh_service.claim_next_work_order_sn(
        "ABCD1234", "WO1", "taskA")["device_sn"] == "DEV-A"

    idh_service.set_work_order_sn_claim("ABCD1234", "DEV-A", "taskA", "passed")
    a2 = idh_service.claim_next_work_order_sn("ABCD1234", "WO1", "taskA")
    assert a2["device_sn"] == "DEV-C"

    idh_service.set_work_order_sn_claim("ABCD1234", "DEV-C", "taskA", "passed")
    assert idh_service.claim_next_work_order_sn(
        "ABCD1234", "WO1", "taskA") is None

    # 取消未通过的任务会释放 claim 给其它任务
    idh_service.set_work_order_sn_claim("ABCD1234", "DEV-B", "taskB", "failed")
    assert idh_service.claim_next_work_order_sn(
        "ABCD1234", "WO1", "taskB")["device_sn"] == "DEV-B"
    idh_service.release_work_order_sn_claim("ABCD1234", "DEV-B", "taskB")
    assert idh_service.claim_next_work_order_sn(
        "ABCD1234", "WO1", "taskC")["device_sn"] == "DEV-B"


def test_upload_device_identity_keeps_item_on_platform_reject(mocker):
    item = {"device_sn": "DEV1", "sn": "SN-REAL",
            "mac0": "e0a509030e97", "mac1": "e0a509030e33"}
    mocker.patch.object(idh_service, "_load", return_value={
        "enabled": True, "base_url": "http://idh", "test_code": "", "wo_no": ""})
    mocker.patch.object(idh_service, "read_device_identity", return_value=item)
    mocker.patch.object(idh_service, "record_device_identity")
    mocker.patch.object(idh_service, "upload_identity",
                        side_effect=RuntimeError("IDH 返回错误：SN 已存在"))
    enq = mocker.patch.object(idh_service, "_enqueue_identity")

    res = idh_service.upload_device_identity("1.2.3.4", "WO1", "TEST1234", "SE13")

    assert res["ok"] is False
    assert res["conflict"] is True
    assert res["item"] == item
    assert "SN 已存在" in res["error"]
    enq.assert_called_once()
    assert enq.call_args[0][0] == [item]
    assert enq.call_args.kwargs["blocked"] is True


def test_auto_fill_accepts_interface_claim_and_reports_identity(mocker):
    ident = {"device_sn": "DEV1", "sn": "SN-REAL",
             "mac0": "e0a509030e97", "mac1": "e0a509030e33"}
    mocker.patch.object(idh_service, "_load", return_value={
        "enabled": True, "base_url": "http://idh", "auto_fill": True,
        "test_code": "", "wo_no": ""})
    mocker.patch.object(idh_service, "upload_device_identity",
                        return_value={"ok": True, "item": ident, "updated": 1})
    mocker.patch.object(idh_service, "_sn_in_work_order", return_value=False)
    claims = mocker.patch.object(idh_service, "_sn_in_interface_claims",
                                 return_value=True)
    filled = {}

    def fake_fill(results, wo, code, test_type=""):
        filled["results"] = results
        return {"updated": 1, "wo_no": wo, "test_code": code}

    mocker.patch.object(idh_service, "fill_results", side_effect=fake_fill)
    mocker.patch.object(idh_service, "supersede_pending")
    mocker.patch.object(idh_service, "maybe_auto_release")
    up_log = mocker.patch.object(idh_service, "upload_test_log",
                                 return_value="/uploads/logs/t1.txt")

    task = {
        "test_id": "t1", "status": "failed", "serial_number": "DEV1",
        "product_model": "SE13", "test_type": "se13_interface_test",
        "total_steps": 3, "passed": 1, "failed": 2,
        "params": {"test_code": "TEST1234", "wo_no": "WO1",
                   "source": "interface_loop", "device_ip": "1.2.3.4"},
    }
    res = idh_service.auto_fill_on_complete(task)

    assert res["updated"] == 1
    claims.assert_called_once()
    item = filled["results"][0]
    assert item["sn"] == "DEV1"
    assert item["passed"] is False
    detail = item["result"]
    assert detail["sn"] == "SN-REAL"
    assert detail["device_sn"] == "DEV1"
    assert detail["mac0"] == "e0a509030e97"
    assert detail["mac1"] == "e0a509030e33"
    assert detail["log_url"] == "/uploads/logs/t1.txt"
    up_log.assert_called_once()
    assert up_log.call_args[0][1] == "interface"


def test_sn_in_work_order_accepts_device_only_item(tmp_path, mocker):
    import json
    import sqlite3
    from backend.config import Config

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = sqlite3.connect(tmp_path / "results.db")
    con.execute("CREATE TABLE oem_bindings(batch TEXT, sn0 TEXT, result TEXT)")
    con.execute("CREATE TABLE idh_work_orders("
                "wo_no TEXT, test_code TEXT, payload_json TEXT)")
    con.execute("INSERT INTO idh_work_orders VALUES(?,?,?)", (
        "WO1", "TEST1234",
        json.dumps({"sn_required": False, "mac_required": False,
                    "items": [{"sn": "", "device_sn": "DEV1",
                               "mac0": "", "mac1": ""}]})))
    con.commit()
    con.close()

    assert idh_service._sn_in_work_order("DEV1", {}, "WO1") is True
    assert idh_service._sn_in_work_order("DEV9", {}, "WO1") is False


def test_identity_conflict_detection():
    assert idh_service._is_identity_conflict("IDH 返回错误：SN 已存在: X")
    assert idh_service._is_identity_conflict(
        "IDH 返回错误：MAC 地址已存在: E0:A5:09:03:0E:97")
    assert not idh_service._is_identity_conflict("无法连接 IDH 平台：timed out")
    assert not idh_service._is_identity_conflict("IDH 返回错误：参数错误")


def test_identity_transient_error_stays_pending(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    item = {"device_sn": "DEV1", "sn": "SN1"}
    mocker.patch.object(idh_service, "_load", return_value={
        "enabled": True, "base_url": "http://idh", "test_code": "", "wo_no": ""})
    mocker.patch.object(idh_service, "read_device_identity", return_value=item)
    mocker.patch.object(idh_service, "record_device_identity")
    mocker.patch.object(idh_service, "upload_identity",
                        side_effect=RuntimeError("无法连接 IDH 平台：timed out"))
    enq = mocker.patch.object(idh_service, "_enqueue_identity")

    res = idh_service.upload_device_identity("1.2.3.4", "WO1", "TEST1234", "SE13")
    assert res["ok"] is False
    assert res["conflict"] is False
    assert enq.call_args.kwargs["blocked"] is False


def test_identity_conflict_is_blocked_not_pending(tmp_path, mocker):
    from backend.config import Config
    import sqlite3
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    item = {"device_sn": "DEV1", "sn": "SN1", "mac0": "e0a509030e97"}
    oid = idh_service._enqueue_identity(
        [item], "WO1", "TEST1234",
        "IDH 返回错误：SN 已存在: SN1（Device SN OLDDEV）", blocked=True)
    assert oid
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        row = con.execute("SELECT status,last_error FROM idh_outbox WHERE id=?",
                          (oid,)).fetchone()
    finally:
        con.close()
    assert row[0] == "blocked"
    assert "SN 已存在" in row[1]
    stats = idh_service.list_outbox()
    assert stats["blocked"] == 1
    assert stats["pending"] == 0


def test_force_retry_processes_blocked_after_unbind(tmp_path, mocker):
    from backend.config import Config
    import sqlite3
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    mocker.patch.object(idh_service, "_load", return_value={
        "enabled": True, "base_url": "http://idh", "test_code": "", "wo_no": ""})
    item = {"device_sn": "DEV1", "sn": "SN1"}
    oid = idh_service._enqueue_identity(
        [item], "WO1", "TEST1234", "MAC 地址已存在", blocked=True)
    up = mocker.patch.object(idh_service, "upload_identity", return_value={"updated": 1})

    # 自动重试不处理 blocked
    assert idh_service.flush_outbox(force=False)["sent"] == 0
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        assert con.execute("SELECT status FROM idh_outbox WHERE id=?", (oid,)).fetchone()[0] == "blocked"
    finally:
        con.close()

    # 管理员解绑后手动“立即补传”会重新处理 blocked
    assert idh_service.flush_outbox(force=True)["sent"] == 1
    up.assert_called_once()
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        assert con.execute("SELECT status FROM idh_outbox WHERE id=?", (oid,)).fetchone()[0] == "sent"
    finally:
        con.close()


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
