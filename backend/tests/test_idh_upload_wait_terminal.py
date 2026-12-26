"""IDH 老化上传必须等测试终态，避免 status=running/空 module_summary。"""
import sqlite3
import threading
import time

from backend.config import Config
from backend.services import idh_service


def _db(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = sqlite3.connect(str(tmp_path / "results.db"))
    con.execute("CREATE TABLE web_test_records (test_id TEXT, status TEXT)")
    con.commit()
    return con


def test_waits_until_completed(tmp_path, mocker):
    con = _db(tmp_path, mocker)
    con.execute("INSERT INTO web_test_records VALUES('t1','running')")
    con.commit()

    def _finish():
        time.sleep(0.2)
        c = sqlite3.connect(str(tmp_path / "results.db"))
        c.execute("UPDATE web_test_records SET status='completed' WHERE test_id='t1'")
        c.commit()
        c.close()

    threading.Thread(target=_finish, daemon=True).start()
    assert idh_service._wait_terminal_status("t1", timeout=3, interval=0.05) == "completed"
    con.close()


def test_returns_running_on_timeout(tmp_path, mocker):
    con = _db(tmp_path, mocker)
    con.execute("INSERT INTO web_test_records VALUES('t2','running')")
    con.commit()
    assert idh_service._wait_terminal_status("t2", timeout=0.2, interval=0.05) == "running"
    con.close()


def test_terminal_immediate(tmp_path, mocker):
    con = _db(tmp_path, mocker)
    con.execute("INSERT INTO web_test_records VALUES('t3','failed')")
    con.commit()
    assert idh_service._wait_terminal_status("t3", timeout=3, interval=0.05) == "failed"
    con.close()
