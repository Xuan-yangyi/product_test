"""设备别名匹配与身份验证规则测试。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import main as ptm  # noqa: E402


def _payload(sn="", dsn="", mac0="", mac1=""):
    return {"identity": {"sn": sn, "device_sn": dsn, "mac0": mac0, "mac1": mac1}}


def test_alias_matches_when_all_nonempty_fields_match():
    alias = {"sn": "", "device_sn": "HQDZW55BFJAAG0178", "mac0": "", "mac1": ""}
    assert ptm._alias_matches_agent(alias, "A", _payload(dsn="HQDZW55BFJAAG0178"))
    assert not ptm._alias_matches_agent(alias, "A", _payload(dsn="OTHER"))


def test_alias_all_declared_fields_must_match():
    alias = {"sn": "SN1", "device_sn": "DEV1", "mac0": "", "mac1": ""}
    assert ptm._alias_matches_agent(alias, "A", _payload(sn="SN1", dsn="DEV1"))
    assert not ptm._alias_matches_agent(alias, "A", _payload(sn="SN1", dsn="DEV2"))


def test_alias_mac_normalizes_separators_and_case():
    alias = {"sn": "", "device_sn": "", "mac0": "E0:A5:09:02:F5:5E", "mac1": ""}
    assert ptm._alias_matches_agent(alias, "A", _payload(mac0="e0a50902f55e"))
    assert ptm._alias_matches_agent(alias, "A", _payload(mac0="e0-a5-09-02-f5-5e"))


def test_alias_agent_id_restricts_match():
    alias = {"agent_id": "A", "sn": "SN1", "device_sn": "", "mac0": "", "mac1": ""}
    assert ptm._alias_matches_agent(alias, "A", _payload(sn="SN1"))
    assert not ptm._alias_matches_agent(alias, "B", _payload(sn="SN1"))


def test_alias_identity_status():
    agent = {"sn": "SN1", "device_sn": "DEV1", "mac0": "e0a50902f55e",
             "payload": _payload(sn="SN1", dsn="DEV1", mac0="e0a50902f55e")}
    assert ptm._alias_identity_status(
        {"sn": "SN1", "device_sn": "DEV1", "mac0": "", "mac1": ""}, agent) == "ok"
    assert ptm._alias_identity_status(
        {"sn": "SN1", "device_sn": "DEV2", "mac0": "", "mac1": ""}, agent) == "mismatch"
    assert ptm._alias_identity_status(
        {"sn": "", "device_sn": "DEV1", "mac0": "", "mac1": "aa:bb:cc:dd:ee:ff"}, agent) == "unverified"
    agent2 = {**agent, "payload": _payload(sn="SN1", dsn="DEV1", mac0="e0a50902f55e",
                                            mac1="e0a50902f55b")}
    assert ptm._alias_identity_status(
        {"sn": "", "device_sn": "DEV1", "mac0": "", "mac1": "aa:bb:cc:dd:ee:ff"},
        agent2) == "mismatch"
    assert ptm._alias_identity_status(
        {"sn": "", "device_sn": "", "mac0": "", "mac1": ""}, agent) == "unverified"
