"""生产流程创建接口测试时必须透传工单测试项和工单上下文。"""
from backend.services.production.flow_manager import FlowManager


class _Resp:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _Client:
    def __init__(self, recorder):
        self.recorder = recorder

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, json=None, **kwargs):
        if url.endswith("/tests"):
            self.recorder.append(json)
            return _Resp({"test_id": "t1"})
        return _Resp({"status": "running"})

    def get(self, url, **kwargs):
        return _Resp({"test_id": "t1", "status": "completed",
                      "steps": [], "total_steps": 0,
                      "passed": 0, "failed": 0})


def test_testing_forwards_test_options_and_work_order(monkeypatch):
    recorded = []
    import backend.services.production.flow_manager as fm

    monkeypatch.setattr(fm.httpx, "Client", lambda **kw: _Client(recorded))
    monkeypatch.setattr(fm.time, "sleep", lambda *_: None)
    f = object.__new__(FlowManager)
    f._step = lambda *a, **k: None
    f._step_done = lambda *a, **k: None
    f._fail = lambda *a, **k: None
    f._log = lambda *a, **k: None
    f._should_stop = lambda *a, **k: False
    f._touch_claims = lambda *a, **k: None
    f._fill_idh = lambda *a, **k: None

    flow = {
        "flow_id": "f1",
        "params": {
            "test_type": "sm13_interface_test",
            "product": "SM13",
            "device_ip": "10.0.0.5",
            "profile": "SM13 S64-N3-83-10",
            "test_options": {"audio_check": False, "pcie_loopback_check": True},
            "wo_no": "WO1",
            "test_code": "AX4C35AZ",
            "sn0": "SN0",
            "sn1": "DEV1",
        },
        "firmware": {},
    }
    assert f._testing(flow, {}) is True
    assert recorded and recorded[0]["params"]["test_options"] == {
        "audio_check": False, "pcie_loopback_check": True}
    assert recorded[0]["params"]["wo_no"] == "WO1"
    assert recorded[0]["params"]["test_code"] == "AX4C35AZ"
    assert recorded[0]["params"]["serial_number"] == "DEV1"
