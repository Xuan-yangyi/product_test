"""HDMI 屏幕摄像头检测

用一台对准 HDMI 屏幕的摄像头判断屏幕是否亮着（有画面），替代「人工点 HDMI 正常」。

判定思路（现场实测标定）：
  取画面中央 ROI，统计灰度最大值与「亮像素(>200) 占比」。
  有画面时屏幕白字会产生饱和白（max=255、占比 ~8.6%）；
  黑屏时受环境光影响均值仍有 ~70，但 ROI 内不会出现饱和白（max~145、占比 0）。
  所以只看「有没有饱和白」，不看均值 —— 均值会被环境光和自动增益带偏。

取帧用 ffmpeg 输出 PGM（P5 头自带宽高），避免引入 Pillow 依赖。
"""
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional

from ..config import Config

logger = logging.getLogger(__name__)

CONFIG_PATH = Config.CFG_DIR / "camera_config.json"

DEFAULTS: Dict = {
    "screen": {
        "rtsp": "rtsp://192.168.150.10:554/stream1",
        "snapshot": "",                    # HTTP 快照地址（优先于 RTSP），如 http://ip/cgi-bin/snapshot
        "roi": [0.30, 0.25, 0.70, 0.75],   # 左, 上, 右, 下（归一化）
        "max_value_min": 200,              # ROI 内最大灰度需达到该值
        "bright_ratio_min": 0.005,         # 亮像素(>200) 占比下限
        "timeout_seconds": 60,     # 绝对上限（兜底，防止单次抓帧卡死）
        "max_attempts": 10,        # 连续检测次数上限：到这个数还没有画面就判失败
        "poll_seconds": 2,
        # OCR 判定：识别到关键字才算通过（避免黑屏+人影被亮度误判成 PASS）
        "ocr": {
            "enabled": False,
            "keywords": [],
            "min_score": 0.6,
            "min_hits": 1,
            "fallback_brightness": False,
        },
    }
}

# ffmpeg 优先级：PT_FFMPEG/HDMI_FFMPEG > 板端 sophon-ffmpeg-latest
# > 旧版 sophon-ffmpeg_* > /usr/local/bin > /usr/bin > PATH
_FFMPEG_CANDIDATES = [
    "/opt/sophon/sophon-ffmpeg-latest/bin/ffmpeg",
    "/opt/sophon/sophon-ffmpeg_2.2.0/bin/ffmpeg",
    "/usr/local/bin/ffmpeg",
    "/usr/bin/ffmpeg",
]

_last_result: Dict = {}


# --------------------------------------------------------------------- 配置
def load_config() -> Dict:
    cfg = json.loads(json.dumps(DEFAULTS))       # 深拷贝
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
        for k, v in (data.get("screen") or {}).items():
            if k in cfg["screen"]:
                cfg["screen"][k] = v
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.warning(f"读取 camera_config.json 失败，使用默认配置: {e}")
    return cfg


def _validate_screen(patch: Dict) -> Dict:
    out: Dict = {}
    if "rtsp" in patch:
        rtsp = str(patch.get("rtsp") or "").strip()
        if rtsp and not rtsp.lower().startswith("rtsp://"):
            raise ValueError("摄像头地址必须以 rtsp:// 开头")
        out["rtsp"] = rtsp
    if "snapshot" in patch:
        snap = str(patch.get("snapshot") or "").strip()
        if snap and not snap.lower().startswith(("http://", "https://")):
            raise ValueError("快照地址必须以 http:// 或 https:// 开头")
        out["snapshot"] = snap
    if "ocr" in patch:
        o = patch.get("ocr")
        if not isinstance(o, dict):
            raise ValueError("ocr 需为对象")
        out_ocr = {}
        if "enabled" in o:
            out_ocr["enabled"] = bool(o["enabled"])
        if "keywords" in o:
            kws = o.get("keywords") or []
            if not isinstance(kws, (list, tuple)):
                raise ValueError("ocr.keywords 需为数组")
            out_ocr["keywords"] = [str(k).strip() for k in kws if str(k).strip()]
        if "min_score" in o:
            v = float(o["min_score"])
            if not 0 <= v <= 1:
                raise ValueError("ocr.min_score 需在 0~1")
            out_ocr["min_score"] = v
        if "min_hits" in o:
            v = int(o["min_hits"])
            if v < 1:
                raise ValueError("ocr.min_hits 需 >= 1")
            out_ocr["min_hits"] = v
        if "fallback_brightness" in o:
            out_ocr["fallback_brightness"] = bool(o["fallback_brightness"])
        out["ocr"] = out_ocr
    if "roi" in patch:
        roi = patch.get("roi")
        if (not isinstance(roi, (list, tuple)) or len(roi) != 4
                or not all(isinstance(x, (int, float)) and 0 <= x <= 1 for x in roi)):
            raise ValueError("roi 需为 4 个 0~1 之间的数")
        l, t, r, b = [float(x) for x in roi]
        if not (l < r and t < b):
            raise ValueError("roi 需满足 左<右 且 上<下")
        out["roi"] = [l, t, r, b]
    if "max_value_min" in patch:
        v = int(patch["max_value_min"])
        if not 0 <= v <= 255:
            raise ValueError("max_value_min 需在 0~255")
        out["max_value_min"] = v
    if "bright_ratio_min" in patch:
        v = float(patch["bright_ratio_min"])
        if not 0 <= v <= 1:
            raise ValueError("bright_ratio_min 需在 0~1")
        out["bright_ratio_min"] = v
    if "timeout_seconds" in patch:
        v = int(patch["timeout_seconds"])
        if not 1 <= v <= 600:
            raise ValueError("timeout_seconds 需在 1~600")
        out["timeout_seconds"] = v
    if "poll_seconds" in patch:
        v = float(patch["poll_seconds"])
        if not 0.5 <= v <= 30:
            raise ValueError("poll_seconds 需在 0.5~30")
        out["poll_seconds"] = v
    if "max_attempts" in patch:
        v = int(patch["max_attempts"])
        if not 1 <= v <= 200:
            raise ValueError("max_attempts 需在 1~200")
        out["max_attempts"] = v
    return out


def save_config(payload: Dict) -> Dict:
    cfg = load_config()
    cfg["screen"].update(_validate_screen(payload or {}))
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    tmp.replace(CONFIG_PATH)
    return cfg


# --------------------------------------------------------------------- 取帧
# --------------------------------------------------------------------- 相机探活
def camera_host(rtsp: str) -> str:
    """从 rtsp 地址里取主机名，取不到返回空串。"""
    try:
        from urllib.parse import urlparse
        return (urlparse(rtsp or "").hostname or "").strip()
    except Exception:
        return ""


def probe_camera(rtsp: str, attempts: int = 5, interval: float = 1.0) -> bool:
    """ping 探活屏幕相机。

    为什么先 ping 而不是直接抓帧：现场绝大多数失败是「相机没接 / 没上电 / 网段不对」，
    这种情况让 ffmpeg 去连 RTSP 只会白等一个完整超时周期（默认 60s），日志刷满取帧失败。
    先用 5 次快速 ping 判定，不通就直接转人工确认，不再抓帧。
    """
    host = camera_host(rtsp)
    if not host:
        return False
    attempts = max(1, int(attempts))
    for i in range(attempts):
        try:
            # -c1 只发 1 个包；-W1 单包最多等 1s
            r = subprocess.run(["ping", "-c", "1", "-W", "1", host],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=3)
            if r.returncode == 0:
                return True
        except Exception:
            pass
        if i < attempts - 1:
            time.sleep(interval)
    return False


def _ffmpeg_bin() -> str:
    """返回 ffmpeg 绝对路径；找不到时抛错并列出搜索过的位置。

    root 服务的 PATH 通常不包含 /opt/sophon/...，不能再回退到裸 `ffmpeg`。
    """
    searched: list[str] = []
    for var in ("PT_FFMPEG", "HDMI_FFMPEG"):
        val = (os.environ.get(var) or "").strip()
        if val:
            searched.append(f"{var}={val}")
            if os.path.isfile(val) and os.access(val, os.X_OK):
                return val
    for p in _FFMPEG_CANDIDATES:
        searched.append(p)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    w = shutil.which("ffmpeg")
    if w:
        return w
    raise RuntimeError(
        "找不到 ffmpeg，已搜索: " + "; ".join(searched)
        + "（可设置 PT_FFMPEG 或安装到 /opt/sophon/sophon-ffmpeg-latest/bin/）")


_PGM_RE = re.compile(rb"P5\s+(\d+)\s+(\d+)\s+255\s")


def grab_gray(rtsp: str, timeout: float = 10.0):
    """抓一帧灰度图，返回 (raw_bytes, width, height)。"""
    if not rtsp:
        raise RuntimeError("未配置屏幕摄像头地址")
    cmd = [
        _ffmpeg_bin(), "-loglevel", "error", "-rtsp_transport", "tcp",
        "-timeout", "5000000", "-i", rtsp,
        "-frames:v", "1", "-pix_fmt", "gray",
        "-f", "image2pipe", "-vcodec", "pgm", "-",
    ]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"抓帧超时（{timeout:.0f}s）")
    if proc.returncode != 0:
        tail = (proc.stderr or b"").decode("utf-8", "ignore").strip()[-200:]
        raise RuntimeError(f"抓帧失败: {tail or 'ffmpeg 返回非 0'}")
    raw = proc.stdout or b""
    m = _PGM_RE.match(raw[:64])
    if not m:
        raise RuntimeError("抓帧失败: 无法解析 PGM 头")
    w, h = int(m.group(1)), int(m.group(2))
    body = raw[m.end():]
    if w <= 0 or h <= 0 or len(body) < w * h:
        raise RuntimeError(f"抓帧失败: 图像数据不完整（{len(body)} < {w * h}）")
    return body[: w * h], w, h


def _parse_pgm(raw: bytes):
    m = _PGM_RE.match(raw[:64])
    if not m:
        raise RuntimeError("抓帧失败: 无法解析 PGM 头")
    w, h = int(m.group(1)), int(m.group(2))
    body = raw[m.end():]
    if w <= 0 or h <= 0 or len(body) < w * h:
        raise RuntimeError(f"抓帧失败: 图像数据不完整（{len(body)} < {w * h}）")
    return body[: w * h], w, h


def _fetch_snapshot(url: str, timeout: float = 3.0) -> bytes:
    """HTTP 取一张 JPEG 快照（带时间戳防缓存）。"""
    sep = "&" if "?" in url else "?"
    full = f"{url}{sep}t={int(time.time() * 1000)}"
    req = urllib.request.Request(full, headers={"User-Agent": "product-test/hdmi"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    if not data or data[:2] != b"\xff\xd8":
        raise RuntimeError(f"快照不是 JPEG（{len(data)}B）")
    return data


def _jpeg_to_gray(jpeg: bytes, timeout: float = 10.0):
    """用 ffmpeg 把 JPEG 解成 PGM 灰度，保持不依赖 Pillow。"""
    cmd = [
        _ffmpeg_bin(), "-loglevel", "error", "-f", "image2pipe", "-i", "-",
        "-frames:v", "1", "-pix_fmt", "gray",
        "-f", "image2pipe", "-vcodec", "pgm", "-",
    ]
    try:
        proc = subprocess.run(cmd, input=jpeg, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError("快照解码超时")
    if proc.returncode != 0:
        tail = (proc.stderr or b"").decode("utf-8", "ignore").strip()[-200:]
        raise RuntimeError(f"快照解码失败: {tail or 'ffmpeg 返回非 0'}")
    return _parse_pgm(proc.stdout or b"")


def grab_frame(screen_cfg: Dict):
    """取一帧：优先 HTTP 快照，失败回退 RTSP。返回 (gray, w, h, source)。

    快照约 0.1s；RTSP 新建会话要等 I 帧（GOP 大时要数秒），所以默认优先快照。
    """
    snap = str(screen_cfg.get("snapshot") or "").strip()
    if snap:
        try:
            jpeg = _fetch_snapshot(snap)
            g, w, h = _jpeg_to_gray(jpeg)
            return g, w, h, "snapshot"
        except Exception as e:
            logger.warning(f"快照取帧失败，回退 RTSP: {e}")
    g, w, h = grab_gray(str(screen_cfg.get("rtsp") or ""))
    return g, w, h, "rtsp"


def analyze(gray: bytes, w: int, h: int, roi: List[float],
            bright_threshold: int = 200) -> Dict:
    """按 ROI 统计灰度分布（直方图法，一次遍历）。"""
    l, t, r, b = roi
    x0, x1 = int(w * l), int(w * r)
    y0, y1 = int(h * t), int(h * b)
    x0, x1 = max(0, min(x0, w)), max(0, min(x1, w))
    y0, y1 = max(0, min(y0, h)), max(0, min(y1, h))
    if x1 <= x0 or y1 <= y0:
        raise RuntimeError(f"ROI 无效: {roi}")

    hist = [0] * 256
    total = 0
    mx = 0
    for y in range(y0, y1):
        base = y * w
        row = gray[base + x0: base + x1]
        for v in row:
            hist[v] += 1
            if v > mx:
                mx = v
            total += 1
    if not total:
        raise RuntimeError("ROI 内无像素")

    acc = 0
    p90 = 0
    bright = 0
    for v in range(256):
        acc += hist[v]
        if v > bright_threshold:
            bright += hist[v]
        if p90 == 0 and acc >= total * 0.9:
            p90 = v
    mean = sum(v * hist[v] for v in range(256)) / total
    return {
        "width": w, "height": h, "roi": [x0, y0, x1, y1],
        "pixels": total,
        "mean": round(mean, 1),
        "p90": p90,
        "max": mx,
        "bright_ratio": round(bright / total, 5),
    }


def judge(stats: Dict, screen_cfg: Dict) -> bool:
    return (stats.get("max", 0) >= int(screen_cfg.get("max_value_min", 200))
            and stats.get("bright_ratio", 0) >= float(screen_cfg.get("bright_ratio_min", 0.005)))


def snapshot_jpeg(rtsp: str, timeout: float = 10.0) -> bytes:
    """抓一帧 JPEG（调焦预览用）。"""
    if not rtsp:
        raise RuntimeError("未配置屏幕摄像头地址")
    cmd = [
        _ffmpeg_bin(), "-loglevel", "error", "-rtsp_transport", "tcp",
        "-timeout", "5000000", "-i", rtsp,
        "-frames:v", "1", "-f", "image2", "-vcodec", "mjpeg", "-",
    ]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"抓图超时（{timeout:.0f}s）")
    if proc.returncode != 0 or not proc.stdout:
        tail = (proc.stderr or b"").decode("utf-8", "ignore").strip()[-200:]
        raise RuntimeError(f"抓图失败: {tail or 'ffmpeg 返回空'}")
    return proc.stdout


# ---------------------------------------------------------------- OCR 判定
# 复用 SN 识别的 PP-OCR（BM1688 TPU 模型）；与 sn_monitor 同时加载实测可行
def _resolve_ppocr_dir() -> str:
    for p in (os.environ.get("HDMI_PPOCR_DIR"),
              "/data/product_test/deploy/ocr_runtime/python",
              "/data/soph_SN/sophon-demo/sample/PP-OCR/python"):
        if p and os.path.isdir(p):
            return p
    return "/data/product_test/deploy/ocr_runtime/python"

_PP_OCR_DIR = _resolve_ppocr_dir()
_PP_DET = os.environ.get("HDMI_PPOCR_DET", "../models/BM1688/ch_PP-OCRv4_det_int8_2core.bmodel")
_PP_REC = os.environ.get("HDMI_PPOCR_REC", "../models/BM1688/ch_PP-OCRv4_rec_int8_2core.bmodel")
_PP_DICT = os.environ.get("HDMI_PPOCR_DICT", "../datasets/ppocr_keys_v1.txt")
_ocr_lock = threading.RLock()
_ocr_engine = None


class _OcrEngine:
    def __init__(self):
        self.d = self.r = self.crop = None

    def load(self):
        if self.d:
            return
        import sys as _sys
        _sys.path.insert(0, _PP_OCR_DIR)
        # 模型路径按 PP-OCR 目录解析成绝对路径，避免依赖当前工作目录
        _det = _PP_DET if os.path.isabs(_PP_DET) else os.path.normpath(os.path.join(_PP_OCR_DIR, _PP_DET))
        _rec = _PP_REC if os.path.isabs(_PP_REC) else os.path.normpath(os.path.join(_PP_OCR_DIR, _PP_REC))
        _dic = _PP_DICT if os.path.isabs(_PP_DICT) else os.path.normpath(os.path.join(_PP_OCR_DIR, _PP_DICT))
        import ppocr_det_opencv as _pd
        import ppocr_rec_opencv as _pr
        from ppocr_system_opencv import get_rotate_crop_image as _crop

        class _Opt:
            dev_id = 0
            bmodel_det = _det
            bmodel_rec = _rec
            img_size = [[640, 48], [320, 48]]
            char_dict_path = _dic
            use_space_char = True
            use_beam_search = False
            beam_size = 5
            rec_thresh = 0.3
            use_angle_cls = False
            det_limit_side_len = [4000]
            det_thresh = 0.2
            det_box_thresh = 0.2

        self.crop = _crop
        self.d = _pd.PPOCRv2Det(_Opt())
        self.r = _pr.PPOCRv2Rec(_Opt())

    def recognize(self, bgr):
        boxes_all = self.d([bgr])
        crops = []
        for boxes in boxes_all:
            for b in range(len(boxes)):
                crops.append(self.crop(bgr, boxes[b].copy()))
        out = []
        if crops:
            res = self.r(crops)
            for i in range(len(res.get("ids") or [])):
                out.append((str(res["res"][i][0]), float(res["res"][i][1])))
        return out


def _get_ocr_engine() -> "_OcrEngine":
    global _ocr_engine
    with _ocr_lock:
        if _ocr_engine is None:
            eng = _OcrEngine()
            eng.load()
            _ocr_engine = eng
        return _ocr_engine


def ocr_judge(gray: bytes, w: int, h: int, screen_cfg: Dict) -> Dict:
    """OCR 判定：识别到任一关键字即通过。"""
    import numpy as _np
    import cv2 as _cv2

    o = screen_cfg.get("ocr") or {}
    keywords = [str(k).strip() for k in (o.get("keywords") or []) if str(k).strip()]
    if not keywords:
        raise RuntimeError("启用了 OCR 但未配置 keywords")
    min_score = float(o.get("min_score", 0.6))
    min_hits = int(o.get("min_hits", 1))

    arr = _np.frombuffer(gray, _np.uint8).reshape(h, w)
    bgr = _cv2.cvtColor(arr, _cv2.COLOR_GRAY2BGR)
    with _ocr_lock:
        eng = _get_ocr_engine()
        items = eng.recognize(bgr)

    texts = [(t, s) for t, s in items if t and s >= min_score]
    norm = lambda x: x.upper().replace(" ", "")
    hits = []
    for k in keywords:
        if any(norm(k) in norm(t) for t, _ in texts):
            hits.append(k)
    return {
        "ocr_texts": [t for t, _ in texts][:12],
        "ocr_hits": hits,
        "pass": len(hits) >= min_hits,
    }


def check_once(screen_cfg: Optional[Dict] = None) -> Dict:
    """立即检测一次，返回统计与判定结果。"""
    cfg = (screen_cfg or load_config())["screen"]
    gray, w, h, src = grab_frame(cfg)
    stats = analyze(gray, w, h, cfg["roi"])
    ocr_cfg = cfg.get("ocr") or {}
    if ocr_cfg.get("enabled"):
        try:
            o = ocr_judge(gray, w, h, cfg)
            stats.update(o)
            stats["judge"] = "ocr"
        except Exception as e:
            logger.warning(f"OCR 判定失败: {e}")
            if ocr_cfg.get("fallback_brightness"):
                stats["pass"] = judge(stats, cfg)
                stats["judge"] = "brightness"
                stats["ocr_error"] = str(e)
            else:
                raise
    else:
        stats["pass"] = judge(stats, cfg)
        stats["judge"] = "brightness"
    stats["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
    stats["rtsp"] = cfg.get("rtsp", "")
    stats["source"] = src
    global _last_result
    _last_result = stats
    return stats


def last_result() -> Dict:
    return dict(_last_result)


def wait_for_screen(timeout_s: Optional[float] = None, poll_s: Optional[float] = None,
                    log: Optional[Callable[[str], None]] = None,
                    max_attempts: Optional[int] = None) -> Dict:
    """轮询直到屏幕出现画面，或判定失败。

    判定失败有两条路，先到先算：
      · 连续检测次数达到 max_attempts（默认 10 次，约 30 秒）—— 现场主要走这条；
      · 累计耗时到 timeout_seconds（默认 60s）—— 兜底，防止单次抓帧卡死。
    HDMI 没接/没画面时，按次数判比死等固定时长更符合现场节奏：
    实测每次检测约 3 秒（2s 轮询 + ~1s OCR），原来等满 60 秒要跑 21 次才收尾。

    返回最后一次统计（含 pass）。每轮通过 log 输出 max/ratio，便于现场排障。
    """
    cfg_all = load_config()
    cfg = cfg_all["screen"]
    timeout_s = float(timeout_s if timeout_s is not None else cfg.get("timeout_seconds", 60))
    poll_s = float(poll_s if poll_s is not None else cfg.get("poll_seconds", 2))
    max_attempts = int(max_attempts if max_attempts is not None
                       else cfg.get("max_attempts", 10))
    max_attempts = max(1, max_attempts)
    deadline = time.time() + timeout_s
    last: Dict = {}
    attempt = 0
    while True:
        attempt += 1
        try:
            last = check_once(cfg_all)
            msg = (f"HDMI检测[{attempt}]: max={last['max']} "
                   f"ratio={last['bright_ratio'] * 100:.2f}% "
                   f"mean={last['mean']} -> {'PASS' if last['pass'] else '继续等待'}")
            if last.get("judge") == "ocr":
                msg += f" | OCR命中={','.join(last.get('ocr_hits') or []) or '无'}"
        except Exception as e:
            last = {"pass": False, "error": str(e)}
            msg = f"HDMI检测[{attempt}]: 取帧失败 {e}"
        if log:
            log(msg)
        if last.get("pass"):
            return last
        last["attempts"] = attempt
        if attempt >= max_attempts:
            last["timeout"] = True
            last["reason"] = "max_attempts"
            return last
        now = time.time()
        if now >= deadline:
            last["timeout"] = True
            last["reason"] = "deadline"
            return last
        time.sleep(min(poll_s, max(0.1, deadline - now)))
