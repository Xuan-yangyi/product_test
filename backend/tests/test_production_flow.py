"""Exercise the production-to-test handoff without a board or a live server."""
import threading
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from backend.services.production import flow_manager, station_loop


@pytest.fixture
def production(monkeypatch):
    manager = object.__new__(flow_manager.FlowManager)
    manager._log = Mock()
    manager._persist = Mock()
    manager._fill_idh = Mock()
    monkeypatch.setattr(flow_manager.audio_prompt, "play_result", Mock())
    client = Mock()
    monkeypatch.setattr(flow_manager.httpx, "Client", lambda **kw: nullcontext(client))
    client.post.return_value.status_code = 200
    client.post.return_value.json.return_value = {"test_id": "T1"}
    client.get.return_value.json.return_value = {"status": "completed"}
    abort = threading.Event()
    monkeypatch.setattr(abort, "wait", lambda delay: abort.is_set())
    monkeypatch.setattr(flow_manager.time, "sleep", lambda delay: None)
    flow = {"flow_id": "F1", "steps": [], "abort": abort,
            "params": {"test_options": {"usb_check": False}, "profile": "p1"}}
    return manager, flow, client


def test_flow_forwards_task_options(production):
    manager, flow, client = production
    assert manager._testing(flow, {})
    params = client.post.call_args_list[0].kwargs["json"]["params"]
    assert params == {"profile": "p1", "source": "production", "flow_id": "F1",
                      "test_options": flow["params"]["test_options"]}
    assert client.post.call_count == 2
    manager._fill_idh.assert_called_once_with(flow, {"status": "completed"}, passed=True)


@pytest.mark.parametrize("reason", ["abort", "timeout", "start_error", "poll_error", "stopped", "interrupted"])
def test_incomplete_flow_does_not_report_failed_board(production, reason):
    manager, flow, client = production
    if reason == "abort":
        client.post.side_effect = lambda *a, **k: _abort_at_start(client, flow, a[0])
    elif reason == "timeout":
        flow["params"]["test_timeout"] = 0
    elif reason == "start_error":
        client.post.side_effect = [client.post.return_value, TimeoutError(), client.post.return_value]
    elif reason == "poll_error":
        client.get.side_effect = RuntimeError("disconnected")
    else:
        client.get.return_value.json.return_value = {"status": reason}
    assert not manager._testing(flow, {})
    manager._fill_idh.assert_not_called()
    assert flow["status"] == ("aborted" if reason == "abort" else "failed")
    stops = [call for call in client.post.call_args_list if call.args[0].endswith("/T1/stop")]
    assert len(stops) == (0 if reason in ("stopped", "interrupted") else 1)


def _abort_at_start(client, flow, url):
    if url.endswith("/start"):
        flow["abort"].set()
    return client.post.return_value


def test_failed_case_still_reported(production):
    manager, flow, client = production
    result = {"status": "failed", "steps": [{"step_name": "usb", "result": "fail"}]}
    client.get.return_value.json.return_value = result
    assert not manager._testing(flow, {})
    manager._fill_idh.assert_called_once_with(flow, result, passed=False)
    assert client.post.call_count == 2


def test_task_tables_created_on_empty_install(tmp_path, monkeypatch):
    data = tmp_path / "new" / "data"
    monkeypatch.setattr(station_loop.Config, "DATA_DIR", data)
    station_loop.ensure_task_tables()
    assert (data / "results.db").is_file()
