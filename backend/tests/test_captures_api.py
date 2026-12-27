"""captures 上传/查询 API 单测 — 用 FastAPI TestClient + 临时 DATA_DIR"""
import io
import sqlite3
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from backend.api import captures
from backend.main import app


def _png_bytes() -> bytes:
    # 1x1 最小 PNG，避免依赖真实图片
    import base64
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def test_post_capture_writes_file_and_row(capture_root):
    client = TestClient(app)

    resp = client.post("/api/v1/captures",
                       data={"sn": "BCCC8F25062000014", "score": "0.978",
                             "ts": "20260911_093841"},
                       files={"image": ("hit.png", io.BytesIO(_png_bytes()), "image/png")})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["id"] > 0
    assert body["sn"] == "BCCC8F25062000014"
    # 文件真的落盘
    saved = capture_root / body["image_path"]
    assert saved.exists() and saved.stat().st_size > 0


def test_post_capture_rejects_empty_sn(capture_root):
    client = TestClient(app)
    resp = client.post("/api/v1/captures",
                       data={"sn": ""},
                       files={"image": ("x.png", io.BytesIO(_png_bytes()), "image/png")})
    assert resp.status_code == 400


def test_same_second_captures_keep_distinct_files(capture_root, client):
    def upload(index):
        content = _png_bytes() + bytes([index])
        row = client.post("/api/v1/captures", data={"sn": "REPEAT", "ts": "20260911_093841"},
                          files={"image": ("x.png", content, "image/png")}).json()
        return row, content

    with ThreadPoolExecutor(max_workers=4) as workers:
        outputs = list(workers.map(upload, range(6)))
    assert len({row["image_path"] for row, _ in outputs}) == len(outputs)
    for row, content in outputs:
        assert client.get(f"/api/v1/captures/{row['id']}/image").content == content


def test_insert_failure_removes_new_file_only(capture_root, client, monkeypatch):
    original = capture_root / "sn_captures/SN/20260911_093841_front.png"
    original.parent.mkdir(parents=True)
    original.write_bytes(b"old image")

    def fail(*args, **kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(captures.SnCaptureService, "add", fail)
    with pytest.raises(RuntimeError, match="database unavailable"):
        client.post("/api/v1/captures", data={"sn": "SN", "ts": "20260911_093841"},
                    files={"image": ("x.png", _png_bytes(), "image/png")})
    assert original.read_bytes() == b"old image"
    assert list(original.parent.iterdir()) == [original]


def test_pre_side_database_migrates_without_losing_front_images(capture_root, client):
    with closing(sqlite3.connect(capture_root / "results.db")) as con, con:
        con.execute("""CREATE TABLE sn_captures (
            id INTEGER PRIMARY KEY, sn TEXT, image_path TEXT, score FLOAT,
            captured_at DATETIME, uploaded_at DATETIME, source TEXT)""")
        con.execute("INSERT INTO sn_captures(id,sn,image_path) VALUES (1,'SN','legacy.png')")
    (capture_root / "legacy.png").write_bytes(_png_bytes())
    assert client.get("/api/v1/captures").json()["items"][0]["side"] == "front"
    assert client.get("/api/v1/captures/1/image").content == _png_bytes()
    assert client.post("/api/v1/captures", data={"sn": "SN", "side": "back"},
                       files={"image": ("x.png", _png_bytes(), "image/png")}).status_code == 200
    rows = captures.SnCaptureService().list("SN")["items"]
    assert [r["side"] for r in rows] == ["back", "front"]
