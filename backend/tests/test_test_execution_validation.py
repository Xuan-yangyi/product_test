"""接口测试创建参数的 SM13/SE13 产品线校验。"""
import asyncio

import pytest
from fastapi import HTTPException

from backend.api.test_execution import create_test
from backend.models.schemas import TestRunRequest as RunRequest


def _create(req: RunRequest):
    # 校验失败会在访问 tm 之前抛 HTTPException，因此不需要真实 TestManager。
    return asyncio.run(create_test(req, tm=object()))


def test_sm13_type_rejects_se13_model():
    req = RunRequest(test_type="sm13_interface_test",
                     product_model="SE13")
    with pytest.raises(HTTPException) as exc:
        _create(req)
    assert exc.value.status_code == 400
    assert "不匹配" in exc.value.detail


def test_sm13_type_rejects_se13_profile():
    req = RunRequest(
        test_type="sm13_interface_test",
        product_model="SM13",
        params={"profile": "SE13 S64-A0-A3-10"},
    )
    with pytest.raises(HTTPException) as exc:
        _create(req)
    assert exc.value.status_code == 400
    assert "SE13 profile" in exc.value.detail


def test_se13_type_rejects_sm13_profile():
    req = RunRequest(
        test_type="se13_interface_test",
        product_model="SE13",
        params={"profile": "SM13 S64-N3-83-10"},
    )
    with pytest.raises(HTTPException) as exc:
        _create(req)
    assert exc.value.status_code == 400
    assert "SM13 profile" in exc.value.detail


@pytest.mark.asyncio
async def test_create_rejects_device_with_active_test():
    """同一 DUT 已有未结束测试时，手动创建第二个测试要 409/ValueError。"""
    from backend.services.test_manager import TestManager

    tm = object.__new__(TestManager)
    tm._tests = {
        "old": {"test_id": "old", "device_ip": "192.168.1.9",
                "status": "running"},
    }
    with pytest.raises(ValueError, match="已有测试"):
        await tm.create_test(
            "se13_interface_test", "SE13", device_ip="192.168.1.9")


@pytest.mark.asyncio
async def test_start_rechecks_device_conflict():
    """启动时也要复查：创建时 device_ip 未定/遗留 pending 不能绕过 409。"""
    from backend.services.test_manager import TestManager

    tm = object.__new__(TestManager)
    tm._tasks = {}
    tm._tests = {
        "old": {"test_id": "old", "device_ip": "192.168.1.9",
                "status": "pending"},
        "new": {"test_id": "new", "device_ip": "192.168.1.9",
                "status": "pending"},
    }
    with pytest.raises(ValueError, match="old"):
        await tm.start_test("new")


@pytest.mark.asyncio
async def test_create_conflict_maps_to_http_409():
    """TestManager 的设备/租约冲突必须映射为 HTTP 409，不能落成 500。"""
    from unittest.mock import AsyncMock

    class _Tm:
        create_test = AsyncMock(side_effect=ValueError("设备 192.168.1.9 已有测试"))

    req = RunRequest(test_type="se13_interface_test", product_model="SE13",
                     device_ip="192.168.1.9")
    with pytest.raises(HTTPException) as exc:
        await create_test(req, tm=_Tm())
    assert exc.value.status_code == 409
    assert "已有测试" in exc.value.detail
