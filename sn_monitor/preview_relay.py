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
# 拉流看门狗：ffmpeg 进程活着但长时间不出帧时必须重拉。现场实测两种形态：
#   ① 帧龄 2.5 天不动（进程存活、画面永久冻结）；
#   ② 出帧掉到 2fps 却仍占 ~89% CPU（管道阻塞后空转）。
# 原逻辑只在 read() 返回空（进程退出）时重拉，这两种都不会触发 -> 预览一直卡。
STALL_SECONDS = float(os.environ.get("PREVIEW_STALL_SECONDS", "6"))
# 看门狗反复重拉也救不回来时（进程杀掉了、线程却没退出），整个服务退出交给
# systemd Restart=always 重启。现场出现过 relay 卡住 18 分钟、自己永远起不来，
# 而 Qt/网页只能看到一个死画面。
STALL_EXIT_SECONDS = float(os.environ.get("PREVIEW_STALL_EXIT_SECONDS", "40"))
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
        self.seq = 0                      # 帧序号：每产出一帧 +1
        # 推送端用它精确等"有新帧"，避免固定 sleep 与生产节奏互相踩点丢帧
        self.cond = threading.Condition(self.lock)
        self.stop = threading.Event()
        self.res = DEFAULT_RES
        self.thread = threading.Thread(target=self._run, daemon=True,
                                       name=f"cam-{name}")
        self.thread.start()
        threading.Thread(target=self._watchdog, daemon=True,
                         name=f"cam-wd-{name}").start()

    def _cmd(self):
        height = RES_HEIGHT.get(self.res, 720)
        # 不要把小码流放大：height 只作为上限
        scale = f"scale=-2:min({height}\\,ih)" if height else "null"
        return [
            FFMPEG, "-hide_banner", "-loglevel", "error",
            # ★ 强制软件解码：640x480 这种小流用 BM1688 硬解(h264_bm)反而极贵——
            #   实测 124% CPU / 12fps，跟不上 25fps 输入 -> 帧在解码队列里堆积 ->
            #   画面延迟持续增长（实测中继这一跳就 2.2 秒）。软解只要 30% CPU / 10fps。
            "-c:v", "h264",
            # 低延迟：关掉解复用缓冲，避免再攒一段数据才出帧
            "-fflags", "nobuffer", "-flags", "low_delay",
            "-rtsp_transport", "tcp",
            # 输入超时：源不吐数据时让 ffmpeg 自己报错退出，交给外层重拉
            "-timeout", "5000000",
            "-i", self.url,
            "-vf", scale, "-r", str(FPS), "-an",
            "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "7", "-",
        ]

    def _watchdog(self):
        """独立线程盯住"进程活着但不出帧"。命中就 kill，主循环随之重拉。"""
        while not self.stop.is_set():
            self.stop.wait(2.0)
            if STALL_SECONDS <= 0:
                continue
            proc = self.proc
            if proc is None or proc.poll() is not None:
                continue
            with self.lock:
                at = self.frame_at
            base = at if at else getattr(self, "_proc_started", None)
            if base and time.time() - base > STALL_SECONDS:
                stalled = time.time() - base
                self.error = f"拉流停滞 {stalled:.0f}s，重拉"
                log.warning("%s: %s", self.name, self.error)
                try:
                    proc.kill()
                except Exception:
                    pass
                if STALL_EXIT_SECONDS > 0 and stalled > STALL_EXIT_SECONDS:
                    log.error("%s: 停滞 %.0fs 仍未恢复，退出服务交给 systemd 重启",
                              self.name, stalled)
                    os._exit(1)      # 交给 Restart=always，比反复杀 ffmpeg 更可靠

    def _run(self):
        while not self.stop.is_set():
            try:
                self.error = ""
                self.proc = subprocess.Popen(
                    self._cmd(), stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, bufsize=0)
                self._proc_started = time.time()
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
                            self.seq += 1
                            self.cond.notify_all()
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
        # 按帧序号推送：来一帧发一帧，不再用固定 sleep(1/FPS)。
        # 原来生产(ffmpeg 8fps)与消费(每 125ms 轮询)两个同频时钟不同步，
        # 大量帧落在两次轮询之间被跳过 —— 实测 8fps 的流只能出 4~6fps。
        last_seq = -1
        while True:
            with cam.cond:
                cam.cond.wait(timeout=1.0)
                if cam.frame is None or cam.seq == last_seq:
                    continue
                last_seq = cam.seq
                frame = cam.frame
            yield (b"--" + BOUNDARY.encode() + b"\r\n"
                   b"Content-Type: image/jpeg\r\n"
                   b"Content-Length: " + str(len(frame)).encode() +
                   b"\r\n\r\n" + frame + b"\r\n")

    return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=" + BOUNDARY,
                    headers={"Cache-Control": "no-cache",
                             "X-Accel-Buffering": "no"})


if __name__ == "__main__":
    log.info("preview relay on :%s, front=%s", PORT, CAMERAS["front"])
    app.run(host="0.0.0.0", port=PORT, threaded=True)
