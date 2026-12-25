"""二维码/条码 SN 解码（zxing-cpp 为主）

定位方案（中心 ROI 多尺度，任意一步命中立即返回）：
  1) 中心 50%x50% @1x —— 快速抓较大的码；
  2) 中心 25%x25% @1x/2x/3x/4x —— 抓画面中心的小码（1440p 下 ~64px 的 QR 在 3x 可解）；
  3) 中心 50%x50% @2x/3x —— 兜底。
不再使用 OpenCV QRCodeDetector（小码在 1440p 下检不出且耗时长）。
"""
import re
import time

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


def normalize_sn(text: str) -> str:
    s = (text or "").strip().upper()
    if not _SN_RE.match(s):
        return ""
    if not any(c.isalpha() for c in s) or not any(c.isdigit() for c in s):
        return ""
    return s


# (中心裁剪比例, 放大倍数, 预处理)；按命中概率/耗时排序，命中即停
# raw: 原图；clahe: 灰度 CLAHE；inv: 灰度反色（轻微失焦/低对比时更容易解出）
_SCAN_PLAN = (
    (0.50, 1.0, "raw"),    # 大码快速通道
    (0.25, 1.0, "raw"),
    (0.25, 2.0, "raw"),
    (0.25, 2.0, "clahe"),  # 轻微失焦/低对比
    (0.25, 2.0, "inv"),
    (0.50, 2.0, "clahe"),  # 码靠近中心 25% 边缘 / 低对比时
    (0.25, 3.0, "raw"),
    (0.50, 2.0, "raw"),
    (0.25, 3.0, "clahe"),
    (0.25, 4.0, "raw"),
    (0.50, 2.0, "inv"),
)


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


def decode_qr_ex(img, budget: float = 1.8):
    """返回 (sn, how, bbox)；bbox=(x1,y1,x2,y2) 为全帧坐标，未解出为 None。"""
    if img is None or getattr(img, "size", 0) == 0:
        return "", "", None
    t0 = time.time()
    for frac, scale, mode in _SCAN_PLAN:
        if budget and time.time() - t0 > budget:
            break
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
            results = zxingcpp.read_barcodes(roi)
        except Exception:
            results = []
        for r in results:
            sn = normalize_sn(getattr(r, "text", "") or "")
            if not sn:
                continue
            bbox = _bbox_from_position(getattr(r, "position", None), x0, y0, scale)
            return sn, f"zxing:r{frac:g}@{scale:g}x:{mode}", bbox
    return "", "", None


def decode_qr(img, budget: float = 1.8):
    """返回 (sn, how)；解不出返回 ("", "")。"""
    sn, how, _ = decode_qr_ex(img, budget=budget)
    return sn, how
