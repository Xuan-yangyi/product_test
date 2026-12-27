import csv
import io
import sqlite3
from contextlib import closing
from datetime import datetime

import pytest

from backend.api import results
from backend.config import Config
from backend.services.result_service import ResultService


@pytest.fixture
def records(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    service = ResultService()
    monkeypatch.setattr(results, "_result_service", service)
    for name, ts, state in [
        ("start", "2026-02-28 00:00:00", "failed"),
        ("end", "2026-02-28 23:59:59.999999", "completed"),
        ("next", "2026-03-01 00:00:00", "completed"),
    ]:
        assert service.save_test_result({"test_id": name, "test_type": "sample",
                                         "created_at": datetime.fromisoformat(ts), "status": state})
    return service


def test_date_range_consistent_across_views(records, client):
    params = {"start_date": "2026-02-28", "end_date": "2026-02-28"}
    result = client.get("/api/v1/results", params=params).json()
    stats = client.get("/api/v1/results/statistics", params=params).json()
    export = client.get("/api/v1/results/export/csv", params=params)
    rows = list(csv.DictReader(io.StringIO(export.content.decode("utf-8-sig"))))
    assert result["total"] == stats["total"] == len(rows) == 2
    assert stats["failed"] == 1
    assert [r["test_id"] for r in rows] == ["end", "start"]


def test_missing_oem_table_and_stable_paging(records):
    assert records.query_results({"batch": "missing"})["total"] == 0
    assert records.save_test_result({"test_id": "new", "test_type": "sample",
                                     "created_at": datetime(2026, 3, 1)})
    first, second = (records.query_results({"page": n, "page_size": 1})["items"][0] for n in (1, 2))
    assert first["batch"] == second["batch"] == ""
    assert [first["test_id"], second["test_id"]] == ["new", "next"]


def test_batch_matches_in_list_statistics_and_export(records, client):
    with closing(sqlite3.connect(Config.DATA_DIR / "results.db")) as con, con:
        con.execute("CREATE TABLE oem_bindings (test_id TEXT, batch TEXT)")
        con.execute("INSERT INTO oem_bindings VALUES ('end', 'A')")
    filters = {"batch": "A"}
    assert records.query_results(filters)["items"][0]["batch"] == "A"
    assert client.get("/api/v1/results/statistics", params=filters).json()["total"] == 1
    assert len(records.export_csv(filters).splitlines()) == 2


def test_exact_timestamp_and_export_limit(records, client, monkeypatch):
    assert records.get_statistics({"end_date": "2026-02-28T15:45:00"})["total"] == 1
    monkeypatch.setattr(results, "_MAX_EXPORT_ROWS", 1)
    data = client.get("/api/v1/results/export/csv").content.decode("utf-8-sig")
    assert [r["test_id"] for r in csv.DictReader(io.StringIO(data))] == ["next"]


@pytest.mark.parametrize("endpoint", ["", "/statistics", "/export/csv"])
def test_reject_invalid_dates(records, client, endpoint):
    response = client.get("/api/v1/results" + endpoint, params={"end_date": "2026-02-30"})
    assert response.status_code == 422
