"""生产 flow 回填 IDH 的终态/异常兜底测试。

PM 决策（2026-12-26, P0-4）：
- stopped 必须保持 stopped 回填，不能再被映射成 failed；
- production flow 的接口测试异常也必须兜底回填一次。
"""
from backend.services import idh_service
from backend.services.production import flow_manager as fm_mod
from backend.services.production.flow_manager import FlowManager


def _fm():
    fm = object.__new__(FlowManager)
    fm._log = lambda *a, **k: None
    return fm


def _flow(**over):
    flow = {
        "_idh_filled": False,
        "test_id": "t1",
        "batch": "IDH-B1",
        "params": {
            "sn0": "SN0-1",
            "wo_no": "WO1",
            "test_code": "AX4C35AZ",
            "product": "SE13",
        },
    }
    flow.update(over)
    return flow


def _patch_idh(monkeypatch):
    monkeypatch.setattr(idh_service, "sync_device_identity",
                        lambda *a, **k: None)
    captured = {}
    monkeypatch.setattr(
        idh_service, "auto_fill_on_complete",
        lambda task: captured.update(task) or {"ok": True})
    return captured


def test_fill_idh_preserves_stopped_status(monkeypatch):
    captured = _patch_idh(monkeypatch)
    final = {"status": "stopped", "steps": [], "error": "接口测试已中止",
             "total_steps": 0, "passed": 0, "failed": 0, "skipped": 0}

    _fm()._fill_idh(_flow(), final, passed=False)

    assert captured["status"] == "stopped"
    assert captured["fail_items"] == ["接口测试已中止"]


def test_fill_idh_completed_status(monkeypatch):
    captured = _patch_idh(monkeypatch)
    final = {"status": "completed", "steps": [], "total_steps": 3,
             "passed": 3, "failed": 0, "skipped": 0}

    _fm()._fill_idh(_flow(), final, passed=True)

    assert captured["status"] == "completed"
    assert captured["fail_items"] == []


def test_interface_test_exception_falls_back_to_idh(monkeypatch):
    """轮询/HTTP 异常时不能只 _fail：已经创建过测试就要回填一次 IDH。"""
    fm = _fm()
    fm._step = lambda *a, **k: None
    fm._fail = lambda flow, err: flow.update(status="failed", error=err)
    filled = []
    fm._fill_idh = lambda flow, final, passed=False: filled.append(
        (final, passed))

    class BoomClient:
        def __init__(self, *a, **k):
            raise RuntimeError("idh boom")

    monkeypatch.setattr(fm_mod.httpx, "Client", BoomClient)

    flow = _flow()
    cfg = {"test": {}}
    ok = fm._testing(flow, cfg)

    assert ok is False
    assert flow["status"] == "failed"
    assert filled and filled[0][1] is False
    assert filled[0][0]["status"] == "failed"
    assert "idh boom" in filled[0][0]["error"]


def test_interface_test_exception_without_test_id_skips_idh(monkeypatch):
    """测试还没创建成功（无 test_id）时不回填，避免往 IDH 写空记录。"""
    fm = _fm()
    fm._step = lambda *a, **k: None
    fm._fail = lambda flow, err: flow.update(status="failed", error=err)
    filled = []
    fm._fill_idh = lambda flow, final, passed=False: filled.append(final)

    class BoomClient:
        def __init__(self, *a, **k):
            raise RuntimeError("no route")

    monkeypatch.setattr(fm_mod.httpx, "Client", BoomClient)

    flow = _flow(test_id="")
    assert fm._testing(flow, {"test": {}}) is False
    assert filled == []


def test_interface_test_exception_after_abort_fills_stopped(monkeypatch):
    """人工中止导致的异常也要以 stopped 回填，不能变成 failed。"""
    import threading

    fm = _fm()
    fm._step = lambda *a, **k: None
    fm._fail = lambda flow, err: flow.update(status="aborted", error=err)
    filled = []
    fm._fill_idh = lambda flow, final, passed=False: filled.append(final)

    class BoomClient:
        def __init__(self, *a, **k):
            raise RuntimeError("stopped while polling")

    monkeypatch.setattr(fm_mod.httpx, "Client", BoomClient)

    flow = _flow()
    flow["abort"] = threading.Event()
    flow["abort"].set()
    assert fm._testing(flow, {"test": {}}) is False
    assert filled and filled[0]["status"] == "stopped"
