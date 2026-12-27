"""IDH 软删：HTTP 410 映射为工单已取消，不重试、不建任务。"""
import io
import urllib.error
import urllib.request

import pytest

from backend.services import idh_service


def _gone(*_a, **_k):
    raise idh_service.IdhHttpError(
        idh_service.ORDER_CANCELLED_MESSAGE, status_code=410)


def test_request_maps_410_without_retry(monkeypatch):
    calls = {"n": 0}

    def _urlopen(req, timeout=0):
        calls["n"] += 1
        raise urllib.error.HTTPError(
            req.full_url, 410, "Gone", {}, io.BytesIO(b'{"message":"cancelled"}'))

    monkeypatch.setattr(urllib.request, "urlopen", _urlopen)
    with pytest.raises(idh_service.IdhHttpError) as e:
        idh_service._request({"enabled": True,
                              "base_url": "http://idh.test",
                              "timeout": 2},
                             "GET", "/public/test/X")
    assert e.value.status_code == 410
    assert "工单已取消" in str(e.value)
    assert calls["n"] == 1


def test_fetch_and_create_410(client, monkeypatch):
    monkeypatch.setattr(idh_service, "fetch_work_order", _gone)
    r = client.post("/api/v1/idh/work-order", json={"test_code": "X"})
    assert r.status_code == 410, r.text
    assert r.json()["detail"]["code"] == "order_cancelled"
    assert "工单已取消" in r.json()["detail"]["message"]

    monkeypatch.setattr(idh_service, "create_test_task", _gone)
    r = client.post("/api/v1/idh/task", json={"test_code": "X"})
    assert r.status_code == 410, r.text
    assert r.json()["detail"]["code"] == "order_cancelled"


def test_fetch_404_still_not_found(client, monkeypatch):
    def _not_found(*_a, **_k):
        raise idh_service.IdhHttpError(
            idh_service.ORDER_NOT_FOUND_MESSAGE, status_code=404)
    monkeypatch.setattr(idh_service, "fetch_work_order", _not_found)
    r = client.post("/api/v1/idh/work-order", json={"test_code": "X"})
    assert r.status_code == 404, r.text
    assert r.json()["detail"]["code"] == "order_not_found"


def test_interface_loop_create_blocked_410(client, monkeypatch):
    monkeypatch.setattr(idh_service, "fetch_work_order", _gone)
    r = client.post("/api/v1/interface/loop/tasks/batch", json={
        "station_nos": [1], "test_code": "X",
        "test_type": "se13_interface_test"})
    assert r.status_code == 410, r.text
    assert "工单已取消" in str(r.json()["detail"])


def test_production_loop_create_blocked_410(client, monkeypatch):
    monkeypatch.setattr(idh_service, "fetch_work_order", _gone)
    r = client.post("/api/v1/production/loop/tasks/batch", json={
        "station_nos": [1], "test_code": "X", "line": "SM13",
        "dry_run": True})
    assert r.status_code == 410, r.text
    assert "工单已取消" in str(r.json()["detail"])
