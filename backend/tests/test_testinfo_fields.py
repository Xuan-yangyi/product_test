"""TestInfo 必须返回 IDH/flow 需要的汇总字段。"""
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from backend.api.dependencies import get_test_manager
from backend.api.test_execution import router
from backend.models.schemas import TestInfo
from backend.services.test_manager import TestManager


class _NoExecStatus:
    def get_status(self, test_id):
        return None


class _RunningExecStatus:
    def get_status(self, test_id):
        return {"status": "running", "current_step": 1, "results": []}


def test_apply_task_stats_completed_counts_and_duration():
    now = datetime.now()
    task = {
        "status": "completed",
        "created_at": now - timedelta(seconds=12.5),
        "finished_at": now,
        "steps": [
            {"step_name": "a", "result": "pass"},
            {"step_name": "b", "result": "pass"},
            {"step_name": "c", "result": "skip"},
        ],
    }

    TestManager._apply_task_stats(task, "completed", task["steps"])

    assert task["passed"] == 2
    assert task["failed"] == 0
    assert task["skipped"] == 1
    assert task["duration_seconds"] == 12.5


def test_apply_task_stats_failed_builds_error_from_steps():
    task = {
        "status": "failed",
        "created_at": datetime.now() - timedelta(seconds=3),
        "steps": [
            {"step_label": "芯片检查", "step_name": "chip_check",
             "result": "fail", "message": "寄存器值不符"},
            {"step_label": "LED", "step_name": "led_check", "result": "pass"},
        ],
    }

    TestManager._apply_task_stats(task, "failed", task["steps"])

    assert task["failed"] == 1
    assert "chip_check" not in task["error"]
    assert "芯片检查" in task["error"]
    assert "寄存器值不符" in task["error"]
    assert task["error"] == task["error_message"]


def test_get_test_exposes_summary_fields():
    now = datetime.now()
    tm = object.__new__(TestManager)
    tm.executor = _NoExecStatus()
    tm._tests = {
        "t1": {
            "test_id": "t1",
            "test_type": "se13_interface_test",
            "product_model": "SE13",
            "serial_port": None,
            "device_ip": "192.168.1.9",
            "status": "completed",
            "created_at": now - timedelta(seconds=5),
            "finished_at": now,
            "total_steps": 1,
            "steps": [{"step_name": "led_check", "result": "pass"}],
        }
    }

    out = tm.get_test("t1")

    assert out["passed"] == 1
    assert out["failed"] == 0
    assert out["duration_seconds"] == 5.0


def test_get_test_keeps_terminal_status_over_late_executor_running():
    """stop 后 executor 还未退出时，不能把 stopped 覆盖回 running。"""
    now = datetime.now()
    tm = object.__new__(TestManager)
    tm.executor = _RunningExecStatus()
    tm._tests = {
        "t1": {
            "test_id": "t1", "test_type": "se13_interface_test",
            "product_model": "SE13", "serial_port": None, "device_ip": "x",
            "status": "stopped", "created_at": now - timedelta(seconds=2),
            "finished_at": now, "total_steps": 1,
            "steps": [{"step_name": "led_check", "result": "pass"}],
        }
    }

    out = tm.get_test("t1")

    assert out["status"] == "stopped"
    assert out["steps"] == [{"step_name": "led_check", "result": "pass"}]
    assert out["passed"] == 1


def test_testinfo_schema_keeps_summary_fields():
    now = datetime.now()
    info = TestInfo(
        test_id="t1", test_type="se13_interface_test", status="failed",
        product_model="SE13", serial_port=None, device_ip="192.168.1.9",
        created_at=now, passed=3, failed=1, skipped=2,
        duration_seconds=42.5, error="失败原因", error_message="失败原因",
    )

    data = info.model_dump()
    assert data["passed"] == 3
    assert data["failed"] == 1
    assert data["skipped"] == 2
    assert data["duration_seconds"] == 42.5
    assert data["error"] == "失败原因"


@pytest.mark.asyncio
async def test_http_testinfo_keeps_summary_fields():
    """回归：response_model=TestInfo 不能再把汇总字段过滤掉。"""
    now = datetime.now()
    tm = object.__new__(TestManager)
    tm.executor = _NoExecStatus()
    tm._tests = {
        "t1": {
            "test_id": "t1", "test_type": "se13_interface_test",
            "product_model": "SE13", "serial_port": None,
            "device_ip": "192.168.1.9", "status": "failed",
            "created_at": now - timedelta(seconds=9), "finished_at": now,
            "total_steps": 2,
            "steps": [
                {"step_index": 0, "step_name": "chip_check",
                 "step_label": "芯片检查", "result": "fail",
                 "duration_ms": 10, "message": "寄存器值不符"},
                {"step_index": 1, "step_name": "led_check",
                 "step_label": "LED", "result": "pass",
                 "duration_ms": 10, "message": ""},
            ],
        }
    }
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_test_manager] = lambda: tm

    async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test") as client:
        resp = await client.get("/api/v1/tests/t1")

    assert resp.status_code == 200
    data = resp.json()
    assert data["passed"] == 1
    assert data["failed"] == 1
    assert data["skipped"] == 0
    assert data["duration_seconds"] == 9.0
    assert data["error"] == "芯片检查: 寄存器值不符"
    assert data["error_message"] == data["error"]
