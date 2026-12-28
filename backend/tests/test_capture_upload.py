"""The OCR sidecar and the real FastAPI multipart endpoint, without a camera or network."""
import io
import json
from pathlib import Path

import pytest

from sn_monitor.tools import sn_uploader as uploader


@pytest.mark.parametrize("ack", [None, {}, {"error": "storage full"}, {"id": 0}])
def test_no_upload_marker_without_an_id(tmp_path, monkeypatch, ack):
    jpg, meta = tmp_path / "sn_1.jpg", tmp_path / "sn_1.json"
    jpg.write_bytes(b"test")
    meta.write_text('{"sn":"1"}')
    monkeypatch.setattr(uploader.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(ack).encode()))
    with pytest.raises(ValueError, match="id"):
        uploader.upload_one("http://testserver/api/v1/captures", jpg, meta, 1)


def test_uploader_only_sees_complete_images_and_preserves_both_sides(client, capture_root, monkeypatch):
    from sn_monitor.sncore.evidence import save_image

    folder = capture_root / "local"
    folder.mkdir()
    url = "http://testserver/api/v1/captures"
    timestamp = "2026-01-02T03:04:05.123456"

    def local_post(req, timeout):
        response = client.post("/api/v1/captures", content=req.data, headers=dict(req.header_items()))
        assert response.status_code == 200, response.text
        return io.BytesIO(response.content)

    monkeypatch.setattr(uploader.urllib.request, "urlopen", local_post)
    for side in ("front", "back"):
        jpg = folder / ("sn_1" + ("_back" if side == "back" else "") + ".jpg")
        jpg.with_suffix(".json").write_text(json.dumps({"sn": "1", "side": side, "ts": timestamp}))

        def encode(filename, content):
            Path(filename).write_bytes(content)
            assert not list(uploader.iter_pending(folder))
            return True

        save_image(jpg, side.encode(), encode)
        [(image, meta, base)] = uploader.iter_pending(folder)
        ack = uploader.upload_one(url, image, meta, 1)
        saved = client.get("/api/v1/captures", params={"sn": "1"}).json()["items"][0]
        assert saved["id"] == ack["id"]
        assert saved["side"] == side and saved["captured_at"] == timestamp
        assert client.get(f'/api/v1/captures/{ack["id"]}/image').content == side.encode()
        Path(base + ".uploaded").touch()
    assert not list(uploader.iter_pending(folder))


def test_failed_image_write_does_not_publish_a_partial_jpeg(tmp_path):
    from sn_monitor.sncore.evidence import save_image

    def failed(filename, content):
        Path(filename).write_bytes(content)
        return False

    with pytest.raises(OSError):
        save_image(tmp_path / "sn_1.jpg", b"partial", failed)
    assert list(tmp_path.iterdir()) == []
