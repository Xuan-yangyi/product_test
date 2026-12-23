"""二维码 SN 解码（优先于 OCR）

两步法：
  1) 定位：QRCodeDetector(Aruco) / QRCodeDetector 的 detect() 在全帧找二维码角点（快）；
  2) 裁剪放大：按角点外扩裁剪，放大 2x/3x 后 detectAndDecode。
兜底：中心裁剪 → 自适应阈值轮廓候选（限 2 个，4x），带时间预算。

实测（1080p、二维码约 40px）：持续流下逐帧成功 ~95%，单帧耗时 ~300ms。
"""
import re
import time

import cv2
import numpy as np

_SN_RE = re.compile(r"^[A-Z0-9]{12,20}$")


def normalize_sn(text: str) -> str:
    s = (text or "").strip().upper()
    if not _SN_RE.match(s):
        return ""
    if not any(c.isalpha() for c in s) or not any(c.isdigit() for c in s):
        return ""
    return s


def _decode_roi(roi, scales=(2.0, 3.0)) -> str:
    if roi is None or getattr(roi, "size", 0) == 0:
        return ""
    for sc in scales:
        im = cv2.resize(roi, None, fx=sc, fy=sc, interpolation=cv2.INTER_CUBIC)
        for d in (cv2.QRCodeDetectorAruco(), cv2.QRCodeDetector()):
            try:
                data, _, _ = d.detectAndDecode(im)
            except Exception:
                data = ""
            sn = normalize_sn(data)
            if sn:
                return sn
    return ""


def decode_qr(img, budget: float = 1.8):
    """返回 (sn, how)；解不出返回 ("", "")。"""
    if img is None or getattr(img, "size", 0) == 0:
        return "", ""
    t0 = time.time()
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    # 1) detect() 定位 → 裁剪放大
    for d in (cv2.QRCodeDetectorAruco(), cv2.QRCodeDetector()):
        if time.time() - t0 > budget:
            break
        try:
            ok, pts = d.detect(gray)
        except Exception:
            ok = False
        if ok and pts is not None and len(pts):
            p = np.array(pts).reshape(-1, 2)
            x0, y0 = p.min(axis=0).astype(int)
            x1, y1 = p.max(axis=0).astype(int)
            m = int(max(x1 - x0, y1 - y0) * 0.5) + 10
            roi = img[max(0, y0 - m):min(h, y1 + m), max(0, x0 - m):min(w, x1 + m)]
            sn = _decode_roi(roi)
            if sn:
                return sn, "detect"

    # 2) 中心裁剪（QR 常在画面中部）
    if time.time() - t0 < budget:
        c = gray[int(h * 0.2):int(h * 0.8), int(w * 0.3):int(w * 0.7)]
        for src in (c, cv2.createCLAHE(2.0, (8, 8)).apply(c)):
            if time.time() - t0 > budget:
                break
            sn = _decode_roi(src, (2.0, 3.0))
            if sn:
                return sn, "center"

    # 3) 轮廓候选（限 2 个，4x）
    if time.time() - t0 < budget:
        th = cv2.adaptiveThreshold(cv2.GaussianBlur(gray, (3, 3), 0), 255,
                                   cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                   cv2.THRESH_BINARY_INV, 31, 5)
        cnts, _ = cv2.findContours(th, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        cands = []
        for c in cnts:
            x, y, cw, ch = cv2.boundingRect(c)
            if 15 <= cw <= 300 and 15 <= ch <= 300 and 0.65 <= cw / float(ch) <= 1.55:
                if cv2.contourArea(c) >= 120:
                    cands.append((cv2.contourArea(c), x, y, cw, ch))
        cands.sort(key=lambda t: -t[0])
        for _a, x, y, cw, ch in cands[:2]:
            if time.time() - t0 > budget:
                break
            m = int(max(cw, ch) * 0.8) + 10
            roi = img[max(0, y - m):min(h, y + ch + m), max(0, x - m):min(w, x + cw + m)]
            sn = _decode_roi(roi, (4.0,))
            if sn:
                return sn, "contour"

    return "", ""
