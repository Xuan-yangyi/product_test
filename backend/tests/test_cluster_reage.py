"""重新老化：按原集群参数重建，不重新扫描。"""
import asyncio

import pytest

from backend.services.cluster_manager import ClusterManager


class FakeTM:
    def __init__(self):
        self._tests = {}
        self.created = []

    def sync_running_to_db(self):
        pass

    @property
    def result_service(self):
        class R:
            def clean_stale_running_records(self, ids):
                pass
        return R()

    async def create_test(self, **kw):
        self.created.append(kw)
        tid = f"t{len(self.created)}"
        self._tests[tid] = {"device_ip": kw.get("device_ip"), "status": "pending"}
        return {"test_id": tid}


def _cm(monkeypatch, tmp_path):
    from backend.services import cluster_manager as mod
    monkeypatch.setattr(mod, "RUNTIME_DIR", tmp_path)
    tm = FakeTM()
    cm = object.__new__(ClusterManager)
    cm._test_manager = tm
    cm._clusters = {}
    cm._save_to_disk = lambda: None
    cm._load_from_disk = lambda: None
    return cm, tm, mod


def test_reage_all_nodes(monkeypatch, tmp_path):
    import backend.config as cfg_mod
    monkeypatch.setattr(cfg_mod.Config, "CFG_DIR", tmp_path)
    cm, tm, mod = _cm(monkeypatch, tmp_path)
    cm._clusters["old1"] = {
        "cluster_id": "old1", "test_type": "se13_aging_test",
        "product_model": "SE13", "status": "completed",
        "sub_tests": [
            {"test_id": "a", "device_ip": "10.0.0.5",
             "params": {"aging_time": 3600, "chip_model": "cv84x6"}},
            {"test_id": "b", "device_ip": "10.0.0.6",
             "params": {"aging_time": 7200, "chip_model": "cv84x6"}},
        ],
        "created_at": "2026-12-25T00:00:00",
    }
    out = asyncio.run(cm.reage_cluster("old1"))
    assert out["status"] == "pending"
    assert [d["device_ip"] for d in out["sub_tests"]] == ["10.0.0.5", "10.0.0.6"]
    assert len(tm.created) == 2
    assert tm.created[0]["params"]["aging_time"] == 3600


def test_reage_selected_node(monkeypatch, tmp_path):
    import backend.config as cfg_mod
    monkeypatch.setattr(cfg_mod.Config, "CFG_DIR", tmp_path)
    cm, tm, mod = _cm(monkeypatch, tmp_path)
    cm._clusters["old2"] = {
        "cluster_id": "old2", "test_type": "se9_aging_test",
        "product_model": "SE9", "status": "failed",
        "sub_tests": [
            {"test_id": "a", "device_ip": "10.0.0.5", "params": {"loop": 3}},
            {"test_id": "b", "device_ip": "10.0.0.6", "params": {"loop": 3}},
        ],
        "created_at": "2026-12-25T00:00:00",
    }
    out = asyncio.run(cm.reage_cluster("old2", ["10.0.0.6"]))
    assert [d["device_ip"] for d in out["sub_tests"]] == ["10.0.0.6"]


def test_reage_rejects_running(monkeypatch, tmp_path):
    import backend.config as cfg_mod
    monkeypatch.setattr(cfg_mod.Config, "CFG_DIR", tmp_path)
    cm, tm, mod = _cm(monkeypatch, tmp_path)
    cm._clusters["old3"] = {
        "cluster_id": "old3", "test_type": "se13_aging_test",
        "product_model": "SE13", "status": "running",
        "sub_tests": [{"test_id": "a", "device_ip": "10.0.0.5", "params": {}}],
        "created_at": "2026-12-25T00:00:00",
    }
    with pytest.raises(ValueError, match="正在运行"):
        asyncio.run(cm.reage_cluster("old3"))


def test_reage_rejects_node_with_running_test(monkeypatch, tmp_path):
    import backend.config as cfg_mod
    monkeypatch.setattr(cfg_mod.Config, "CFG_DIR", tmp_path)
    cm, tm, mod = _cm(monkeypatch, tmp_path)
    tm._tests["run1"] = {"device_ip": "10.0.0.5", "status": "running"}
    cm._clusters["old4"] = {
        "cluster_id": "old4", "test_type": "se13_aging_test",
        "product_model": "SE13", "status": "completed",
        "sub_tests": [{"test_id": "a", "device_ip": "10.0.0.5", "params": {}}],
        "created_at": "2026-12-25T00:00:00",
    }
    with pytest.raises(ValueError, match="进行中的测试"):
        asyncio.run(cm.reage_cluster("old4"))
