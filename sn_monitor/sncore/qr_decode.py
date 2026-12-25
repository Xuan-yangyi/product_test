"""二维码/条码 SN 解码（zxing-cpp 为主）

定位方案（中心 ROI 多尺度，任意一步命中立即返回）：
  1) 快路径（串行）：中心 50%x50% @1x 抓大码 → 中心 25%x25% @2x 抓中心小码；
  2) 兜底（2 线程并行）：50%@2x/3x、25%@3x/4x 及 clahe/inv/灰度预处理。
只扫 QR 格式：zxingcpp 扫全格式比只扫 QR 慢约 11 倍（实测 0.5@2x：0.736s -> 0.063s），
原来慢到 2.2s 预算内走不完兜底步，提速后整个计划才跑得完。
不再使用 OpenCV QRCodeDetector（小码在 1440p 下检不出且耗时长）。
"""
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeoutError

import cv2

try:
    import zxingcpp
except ImportError:
    # 仓库自带 aarch64/cp310 预编译包（sn_monitor/third_party/zxingcpp），
    # 部署时无需再在盒子上 pip 安装
    import os
    import sys
    _tp = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "third_party")
    if _tp not in sys.path:
        sys.path.insert(0, _tp)
    import zxingcpp

_SN_RE = re.compile(r"^[A-Z0-9]{12,20}$")

# 只识别二维码：全格式扫描慢约 11 倍（实测 0.5@2x：0.736s -> 0.063s）
_QR_FORMAT = zxingcpp.BarcodeFormat.QRCode


def normalize_sn(text: str) -> str:
    s = (text or "").strip().upper()
    if not _SN_RE.match(s):
        return ""
    if not any(c.isalpha() for c in s) or not any(c.isdigit() for c in s):
        return ""
    return s


# (中心裁剪比例, 放大倍数, 预处理)；按命中概率/耗时排序，命中即停
# raw: 原图；gray: 仅灰度；clahe: 灰度 CLAHE；inv: 灰度反色
# 快路径串行：成本低、命中率高，避免一上来就抢 CPU
# 顺序按 .68 实测命中频次排（68 次命中统计 + 降相机后的近 20 次统计），
# 命中率高的放前面，命中即停 -> 常见场景更快返回
_FAST_PLAN = (
    (0.50, 1.0, "raw"),    # 大码快速通道：1280x720@1x，全部步骤里最便宜(~0.01s)
    (0.25, 2.0, "clahe"),  # 累计命中最多；轻微失焦/低对比
    (0.25, 3.0, "clahe"),  # 降相机后命中率最高
)
# 兜底 2 线程并行（zxingcpp 释放 GIL；4 线程在 2GB 盒子上会争抢 CPU 反而更慢）
# 后几步针对"码只有 60~90px、处于解码临界"的场景：放大到 3x/4x 让检出器有更多像素可用；
# 注意临界与否不只看尺寸 —— 同为 85px，画面中心（锐度 4772）可解、画面边缘（2613~3509）解不出
_FALLBACK_PLAN = (
    (0.50, 2.0, "clahe"),  # 码靠近中心 25% 边缘 / 低对比
    (0.50, 3.0, "gray"),
    (0.25, 4.0, "clahe"),  # 极小码兜底
    (0.25, 2.0, "raw"),
    (0.25, 3.0, "raw"),
    (0.50, 2.0, "inv"),
    (0.50, 2.0, "raw"),
    (0.25, 1.0, "raw"),
)
_FALLBACK_WORKERS = 2


def _center_crop(img, frac):
    h, w = img.shape[:2]
    cw, ch = int(w * frac), int(h * frac)
    x0, y0 = (w - cw) // 2, (h - ch) // 2
    return img[y0:y0 + ch, x0:x0 + cw], x0, y0


def _bbox_from_position(pos, x0, y0, scale):
    """把 zxingcpp 返回的 ROI 坐标映射回全帧 (x1,y1,x2,y2)。"""
    if pos is None:
        return None
    try:
        pts = [(pos.top_left.x, pos.top_left.y), (pos.top_right.x, pos.top_right.y),
               (pos.bottom_right.x, pos.bottom_right.y), (pos.bottom_left.x, pos.bottom_left.y)]
        xs = [x0 + p[0] / scale for p in pts]
        ys = [y0 + p[1] / scale for p in pts]
        return (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys)))
    except Exception:
        return None


def _decode_step(img, frac, scale, mode, stop=None):
    """执行单个 (裁剪, 放大, 预处理) 步骤；命中返回 (sn, how, bbox)。"""
    if stop is not None and stop.is_set():
        return "", "", None
    roi, x0, y0 = _center_crop(img, frac)
    if mode != "raw":
        roi = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        if mode == "clahe":
            roi = cv2.createCLAHE(3.0, (8, 8)).apply(roi)
        elif mode == "inv":
            roi = cv2.bitwise_not(roi)
    if scale != 1.0:
        roi = cv2.resize(roi, None, fx=scale, fy=scale,
                         interpolation=cv2.INTER_CUBIC)
    try:
        results = zxingcpp.read_barcodes(roi, formats=_QR_FORMAT)
    except Exception:
        results = []
    for r in results:
        sn = normalize_sn(getattr(r, "text", "") or "")
        if not sn:
            continue
        bbox = _bbox_from_position(getattr(r, "position", None), x0, y0, scale)
        return sn, f"zxing:r{frac:g}@{scale:g}x:{mode}", bbox
    return "", "", None


def _decode_fallback(img, t0, budget):
    """兜底步骤 2 线程并行；任一线程命中即停止其余步骤。"""
    remaining = None
    if budget:
        remaining = budget - (time.time() - t0)
        if remaining <= 0:
            return "", "", None
    stop = threading.Event()
    pool = ThreadPoolExecutor(max_workers=_FALLBACK_WORKERS)
    futs = []
    try:
        futs = [pool.submit(_decode_step, img, frac, scale, mode, stop)
                for frac, scale, mode in _FALLBACK_PLAN]
        try:
            for fut in as_completed(futs, timeout=remaining):
                sn, how, bbox = fut.result()
                if sn:
                    stop.set()
                    return sn, how, bbox
        except FuturesTimeoutError:
            pass
        return "", "", None
    finally:
        stop.set()
        for f in futs:
            f.cancel()
        pool.shutdown(wait=False)


def decode_qr_ex(img, budget: float = 1.8):
    """返回 (sn, how, bbox)；bbox=(x1,y1,x2,y2) 为全帧坐标，未解出为 None。"""
    if img is None or getattr(img, "size", 0) == 0:
        return "", "", None
    t0 = time.time()
    for frac, scale, mode in _FAST_PLAN:
        if budget and time.time() - t0 > budget:
            return "", "", None
        sn, how, bbox = _decode_step(img, frac, scale, mode)
        if sn:
            return sn, how, bbox
    return _decode_fallback(img, t0, budget)


def decode_qr(img, budget: float = 1.8):
    """返回 (sn, how)；解不出返回 ("", "")。"""
    sn, how, _ = decode_qr_ex(img, budget=budget)
    return sn, how
