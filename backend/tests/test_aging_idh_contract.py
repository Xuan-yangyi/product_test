"""老化→IDH 契约小项：AI 摘要、归档状态、outbox 字段。"""
import json

from backend.config import Config
from backend.services import idh_service
from backend.services import aging_analysis


def test_ai_summary_uses_first_three_hints_and_caps(monkeypatch):
    monkeypatch.setattr(
        aging_analysis, "analyze_aging",
        lambda _tid: {"hints": ["h1", "h2", "h3", "h4"]})
    assert idh_service._aging_ai_summary("t1") == "h1；h2；h3"

    monkeypatch.setattr(
        aging_analysis, "analyze_aging",
        lambda _tid: {"hints": ["x" * 600]})
    assert len(idh_service._aging_ai_summary("t1")) == 500


def test_archive_state_normalized():
    assert idh_service._normalize_archive_state("partial") == "partial"
    assert idh_service._normalize_archive_state("complete") == "complete"
    assert idh_service._normalize_archive_state("disabled") == "disabled"
    assert idh_service._normalize_archive_state("") == "none"
    assert idh_service._normalize_archive_state("weird") == "none"


def test_fallback_zip_contains_only_meta_and_logs(tmp_path):
    src = tmp_path / "archive"; src.mkdir()
    (src / "meta.json").write_text("{}", encoding="utf-8")
    (src / "aging_log.log.gz").write_bytes(b"a")
    (src / "syslog.log.gz").write_bytes(b"s")
    (src / "device_results.tar.gz").write_bytes(b"big")
    out = idh_service._zip_aging_fallback(str(src), "t1")
    try:
        import zipfile
        with zipfile.ZipFile(out) as zf:
            assert sorted(zf.namelist()) == [
                "aging_log.log.gz", "meta.json", "syslog.log.gz"]
    finally:
        out.unlink(missing_ok=True)


def test_outbox_aging_result_keeps_ai_and_archive(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)

    class _RS:
        def get_test_detail(self, _tid):
            return {"ai_level": "PASS_WITH_RISK", "archive_state": "partial"}

    monkeypatch.setattr("backend.services.result_service.ResultService", _RS)
    idh_service._enqueue(
        test_id="t1", sn="SN1", passed=False,
        detail={"test_id": "t1", "status": "failed"},
        wo_no="WO1", test_code="AX4C35AZ", test_type="aging")
    import sqlite3
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        row = con.execute(
            "SELECT payload_json FROM idh_outbox WHERE test_id='t1'").fetchone()
    finally:
        con.close()
    assert row
    result = json.loads(row[0])["result"]
    assert result.get("ai_level") == "PASS_WITH_RISK"
    assert result.get("archive_state") == "partial"
