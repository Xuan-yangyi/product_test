#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轻量 MJPEG 调机预览中继（无 sail 依赖）。

板子上没有 sophon.sail 时，sn_monitor/preview_service.py 无法启动。
这里用 ffmpeg 拉 RTSP、缩放到 720p、软编码 MJPEG，再用 Flask 提供
产测前端需要的 /stream /status /snapshot /resolution 接口。

接口与 preview_service.py 保持兼容，默认监听 8091。
"""

import json
import os

import camera_config
import re
import subprocess
import threading
import time
import logging

from flask import Flask, Response, request, jsonify

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("preview-relay")

PORT = int(os.environ.get("PREVIEW_PORT", "8091"))
FFMPEG = os.environ.get("PREVIEW_FFMPEG",
                        "/opt/sophon/sophon-ffmpeg-latest/bin/ffmpeg")
CAMERAS = {
    "front": camera_config.rtsp("front"),
    "back": camera_config.rtsp("back"),
}
RES_HEIGHT = {"4k": 1080, "1080p": 1080, "720p": 720, "360p": 360}
DEFAULT_RES = os.environ.get("PREVIEW_RES", "720p")
FPS = int(os.environ.get("PREVIEW_FPS", "8"))
BOUNDARY = "snframe"
# sn_monitor 落盘的正面命中结果（只读，用于调机页回显/弹窗）
RESULTS_DIR = os.environ.get("PREVIEW_RESULTS_DIR",
                             "/data/product_test/sn_monitor/data/sn_results")
# 前置转码/直通模式标记：supervisor 在 ffmpeg 连续失败后写 passthrough，
# 前端据此切到 cam_front_passthrough（WebRTC 直通），并在状态里标 mode。
FRONT_MODE_FILE = os.environ.get(
    "PREVIEW_FRONT_MODE_FILE", "/data/product_test/log/preview_front_mode")


def front_mode() -> str:
    try:
        with open(FRONT_MODE_FILE, "r") as f:
            mode = (f.read() or "").strip().lower()
        if mode in ("passthrough", "transcode"):
            return mode
    except Exception:
        pass
    return "transcode"
_CAP_RE = re.compile(r"^sn_([A-Z0-9]+)_(\d{8}_\d{6})\.jpg$")


def find_latest_capture(results_dir=None):
    """找 sn_results/ 里最新的正面命中图（只读，不写库、不改文件）。"""
    results_dir = results_dir or RESULTS_DIR
    if not results_dir or not os.path.isdir(results_dir):
        return None
    best = None
    try:
        names = os.listdir(results_dir)
    except OSError:
        return None
    for fn in names:
        m = _CAP_RE.match(fn)
        if not m:
            continue
        jpg = os.path.join(results_dir, fn)
        meta = jpg[:-4] + ".json"
        if not os.path.isfile(meta):
            continue
        try:
            mtime = os.path.getmtime(jpg)
        except OSError:
            continue
        if best is None or mtime > best["mtime"]:
            best = {"mtime": mtime, "path": jpg, "meta": meta,
                    "sn": m.group(1), "ts": m.group(2), "name": fn}
    if best is None:
        return None
    info = {"sn": best["sn"], "ts": best["ts"], "name": best["name"],
            "mtime": best["mtime"], "score": None, "side": "front"}
    try:
        with open(best["meta"], "r") as f:
            meta = json.load(f)
        info["score"] = meta.get("score")
        info["side"] = meta.get("side", "front")
    except Exception:
        pass
    info["path"] = best["path"]
    return info


class Camera:
    def __init__(self, name, url):
        self.name = name
        self.url = url
        self.frame = None
        self.frame_at = 0.0
        self.error = ""
        self.proc = None
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.res = DEFAULT_RES
        self.thread = threading.Thread(target=self._run, daemon=True,
                                       name=f"cam-{name}")
        self.thread.start()

    def _cmd(self):
        height = RES_HEIGHT.get(self.res, 720)
        # 不要把小码流放大：height 只作为上限
        scale = f"scale=-2:min({height}\\,ih)" if height else "null"
        return [
            FFMPEG, "-hide_banner", "-loglevel", "error",
            "-rtsp_transport", "tcp", "-i", self.url,
            "-vf", scale, "-r", str(FPS), "-an",
            "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "7", "-",
        ]

    def _run(self):
        while not self.stop.is_set():
            try:
                self.error = ""
                self.proc = subprocess.Popen(
                    self._cmd(), stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, bufsize=0)
                buf = b""
                while not self.stop.is_set():
                    chunk = self.proc.stdout.read(65536)
                    if not chunk:
                        break
                    buf += chunk
                    while True:
                        start = buf.find(b"\xff\xd8")
                        end = buf.find(b"\xff\xd9", start + 2) if start >= 0 else -1
                        if start < 0 or end < 0:
                            if start > 0:
                                buf = buf[start:]
                            break
                        jpg = buf[start:end + 2]
                        buf = buf[end + 2:]
                        with self.lock:
                            self.frame = jpg
                            self.frame_at = time.time()
            except Exception as e:
                self.error = str(e)
            finally:
                if self.proc and self.proc.poll() is None:
                    self.proc.kill()
                self.proc = None
            if not self.stop.is_set():
                self.error = self.error or "RTSP 断流，重连中"
                log.warning("%s: %s, 5s 后重连", self.name, self.error)
                self.stop.wait(5)

    def status(self):
        with self.lock:
            age = time.time() - self.frame_at if self.frame_at else None
            ok = bool(self.frame and age is not None and age < 10)
        mode = "stream"
        if self.name == "front":
            # 转码失败后 supervisor 会置 passthrough：前端改用直通路径
            mode = "transcode" if ok else front_mode()
        elif not ok:
            mode = "offline"
        return {"name": self.name, "source_ok": ok, "mode": mode,
                "err": "" if ok else (self.error or "等待画面"),
                "age": round(age, 1) if age is not None else None}

    def set_res(self, res):
        if res in RES_HEIGHT and res != self.res:
            self.res = res
            if self.proc and self.proc.poll() is None:
                self.proc.kill()

    def latest(self):
        with self.lock:
            return self.frame


cams = {name: Camera(name, url) for name, url in CAMERAS.items()}
app = Flask(__name__)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/status")
def status():
    return {
        "preview_online": True,
        "fps_cap": FPS,
        "cameras": [cams[n].status() for n in ("front", "back")],
    }


@app.get("/snapshot")
def snapshot():
    name = request.args.get("cam", "front")
    cam = cams.get(name)
    if not cam:
        return jsonify({"error": "cam 必须是 front/back"}), 400
    frame = cam.latest()
    if not frame:
        return jsonify({"error": "暂无画面"}), 503
    return Response(frame, mimetype="image/jpeg",
                    headers={"Cache-Control": "no-store"})


@app.get("/resolution")
def resolution():
    res = request.args.get("res", "")
    if res not in RES_HEIGHT:
        return jsonify({"error": "非法分辨率", "valid": list(RES_HEIGHT)}), 400
    for cam in cams.values():
        cam.set_res(res)
    return {"ok": True, "res": res}


@app.get("/latest_capture")
def latest_capture():
    info = find_latest_capture()
    if info is None:
        return jsonify({"ok": True, "has": False, "reason": "板上暂无已配对的抓拍图"})
    return jsonify({
        "ok": True,
        "has": True,
        "sn": info["sn"],
        "ts": info["ts"],
        "score": info["score"],
        "side": info["side"],
        "mtime": info["mtime"],
        "image": "/latest_capture/image",
    })


@app.get("/latest_capture/image")
def latest_capture_image():
    info = find_latest_capture()
    if info is None:
        return jsonify({"error": "no capture yet"}), 404
    try:
        with open(info["path"], "rb") as f:
            data = f.read()
    except OSError as e:
        return jsonify({"error": f"read failed: {e}"}), 500
    resp = Response(data, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-SN"] = info["sn"]
    return resp


@app.get("/stream")
def stream():
    name = request.args.get("cam", "front")
    cam = cams.get(name)
    if not cam:
        return jsonify({"error": "cam 必须是 front/back"}), 400

    def gen():
        last = None
        while True:
            frame = cam.latest()
            if frame and frame is not last:
                last = frame
                yield (b"--" + BOUNDARY.encode() + b"\r\n"
                       b"Content-Type: image/jpeg\r\n"
                       b"Content-Length: " + str(len(frame)).encode() +
                       b"\r\n\r\n" + frame + b"\r\n")
            time.sleep(1.0 / max(1, FPS))

    return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=" + BOUNDARY,
                    headers={"Cache-Control": "no-cache",
                             "X-Accel-Buffering": "no"})


if __name__ == "__main__":
    log.info("preview relay on :%s, front=%s", PORT, CAMERAS["front"])
    app.run(host="0.0.0.0", port=PORT, threaded=True)
