"""C-08：老化中途人工 stop 必须补 partial 归档（不等 monitor）。"""
import pytest

from backend.services.test_manager import TestManager


@pytest.mark.asyncio
async def test_manual_stop_aging_triggers_partial_archive(mocker):
    tm = object.__new__(TestManager)
    tm.executor = mocker.Mock()
    tm._tests = {
        "t-c08": {
            "test_type": "se13_aging_test",
            "status": "running",
            "serial_port": None,
            "_context": {},
        }
    }
    tm._settle_identity_claim = mocker.Mock()
    tm.result_service = mocker.Mock()
    tm._release_test_lease = mocker.Mock()
    archived = []

    async def fake_archive(task, test_id, ssh_client=None):
        archived.append((test_id, ssh_client))
        task["_context"]["_archive_state"] = "partial"

    tm._archive_aging_if_missing = fake_archive

    await tm.stop_test("t-c08", "aborted")

    assert archived and archived[0][0] == "t-c08"
    assert tm._tests["t-c08"]["status"] == "stopped"
    assert tm._tests["t-c08"]["_context"]["_archive_state"] == "partial"


@pytest.mark.asyncio
async def test_manual_stop_interface_does_not_archive(mocker):
    tm = object.__new__(TestManager)
    tm.executor = mocker.Mock()
    tm._tests = {
        "t-if": {
            "test_type": "se13_interface_test",
            "status": "running",
            "serial_port": None,
            "_context": {},
        }
    }
    tm._settle_identity_claim = mocker.Mock()
    tm.result_service = mocker.Mock()
    tm._release_test_lease = mocker.Mock()
    archived = []

    async def fake_archive(task, test_id, ssh_client=None):
        archived.append(test_id)

    tm._archive_aging_if_missing = fake_archive

    await tm.stop_test("t-if", "aborted")

    assert archived == []
