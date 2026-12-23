"""Camera proxy contract tests.

The Qt console treats /api/v1/camera/status as the health of the two board
cameras only.  A missing local preview service (127.0.0.1:8091) must not turn
into a 503: older consoles then mark the whole page offline and stop the
screen camera's direct RTSP preview as well.

These call the endpoint function directly (no TestClient) so the contract can
be checked even when the host's FastAPI/httpx versions do not match.
"""
from fastapi import HTTPException


class TestCameraStatus:
    def test_degrades_when_preview_service_unreachable(self, mocker):
        from backend.api import camera

        mocker.patch.object(
            camera,
            "_board_get",
            side_effect=HTTPException(status_code=503, detail="unreachable"),
        )

        data = camera.camera_status()

        assert data["preview_online"] is False
        assert data["fps_cap"] == 0
        assert [c["name"] for c in data["cameras"]] == ["front", "back"]
        assert all(c["source_ok"] is False for c in data["cameras"])
        assert all(c.get("err") for c in data["cameras"])

    def test_passes_through_board_payload(self, mocker):
        from backend.api import camera

        class Reply:
            status_code = 200

            def json(self):
                return {
                    "fps_cap": 25,
                    "cameras": [{"name": "front", "source_ok": True}],
                }

        mocker.patch.object(camera, "_board_get", return_value=Reply())

        data = camera.camera_status()

        assert data["fps_cap"] == 25
        assert data["preview_online"] is True
        assert data["cameras"][0]["source_ok"] is True
