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


def _decode_datamatrix(gray):
    """可选的 Data Matrix 解码（标签上的方块码，不是 QR Code）。

    现场 ABB 标签常用 Data Matrix；OpenCV QRCodeDetector 解不了。
    优先 zxing-cpp，其次 pylibdmtx（需要系统 libdmtx）。
    未安装时静默跳过，不影响原 QR 流程。
    """
    variants = [gray]
    try:
        variants.append(cv2.createCLAHE(3.0, (8, 8)).apply(gray))
    except Exception:
        pass
    texts = []
    try:
        import zxingcpp
        fmt = getattr(getattr(zxingcpp, "BarcodeFormat", None), "DataMatrix", None)
        for im in variants:
            for sc in (1, 2, 3):
                src = im if sc == 1 else cv2.resize(
                    im, None, fx=sc, fy=sc, interpolation=cv2.INTER_CUBIC)
                try:
                    results = (zxingcpp.read_barcodes(src, formats=fmt)
                               if fmt is not None else zxingcpp.read_barcodes(src))
                except Exception:
                    continue
                for r in results:
                    texts.append(str(getattr(r, "text", "") or ""))
    except Exception:
        pass
    if not texts:
        try:
            from pylibdmtx.pylibdmtx import decode as _dmdecode
            for im in variants:
                for sc in (1, 2, 3, 4):
                    src = im if sc == 1 else cv2.resize(
                        im, None, fx=sc, fy=sc, interpolation=cv2.INTER_CUBIC)
                    try:
                        for r in _dmdecode(src, timeout=800):
                            texts.append(r.data.decode("utf-8", "ignore"))
                    except Exception:
                        continue
        except Exception:
            pass
    for text in texts:
        sn = normalize_sn(text)
        if sn:
            return sn, "datamatrix"
    return "", ""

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

    # 1.5) Data Matrix（ABB 等标签上的方块码）兜底
    if time.time() - t0 < budget:
        dm_sn, dm_how = _decode_datamatrix(gray)
        if dm_sn:
            return dm_sn, dm_how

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
