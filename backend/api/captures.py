"""SN 抓拍 API — 接收 SE9 上传的 SN+图片，入库并提供查询。"""
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Optional
from fastapi import APIRouter, UploadFile, File, Form, Query, HTTPException
from ..config import Config
from ..services import storage_service
from ..services.sn_capture_service import SnCaptureService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["captures"])

_ALLOWED_CT = {"image/jpeg", "image/png"}
_MAX_BYTES = 20 * 1024 * 1024  # 20MB 上限
_READ_CHUNK = 1024 * 1024      # 分块读取，避免把超大文件全量读进内存
# SN 只允许字母/数字/下划线/连字符，长度 1-64；防止拼路径时穿越
_SN_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _ensure_within(base: Path, target: Path) -> Path:
    """target 必须位于 base 之内，否则 400。"""
    try:
        target.relative_to(base)
    except ValueError:
        raise HTTPException(status_code=400, detail="非法路径")
    return target


async def _read_limited(image: UploadFile, max_bytes: int) -> bytes:
    """分块读取上传内容，累计超过上限立即抛 413，不先全量入内存。"""
    chunks = []
    total = 0
    while True:
        chunk = await image.read(_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="图片过大")
        chunks.append(chunk)
    return b"".join(chunks)


def _image_complete(data: bytes, content_type: str) -> bool:
    """上传的图片是否完整。

    _read_limited 只以"读到空为止"判断结束，分不清"正常传完"和"客户端中途断开"。
    连接一断，缺了尾巴的文件会被当成功入库（实测 85 条里有 5 条这样坏掉：
    源文件完整 1.4MB，落库只剩 0.5MB）。这里用文件尾标记挡一道，让 uploader 重传。
    """
    if not data:
        return False
    if content_type == "image/png":
        return b"IEND" in data[-64:]
    # JPEG 必须以 EOI(0xFFD9) 结尾；容忍尾部少量 0 填充
    return data.rstrip(b'\x00')[-2:] == b'\xff\xd9'


def get_service() -> SnCaptureService:
    return SnCaptureService()


def parse_ts(ts: str) -> Optional[datetime]:
    """接受 ISO 或 YYYYmmdd_HHMMSS；解析失败返回 None。"""
    if not ts:
        return None
    for fmt in ("%Y%m%d_%H%M%S",):
        try:
            return datetime.strptime(ts, fmt)
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return None


@router.post("/captures")
async def upload_capture(
    sn: str = Form(""),
    score: float = Form(0.0),
    ts: str = Form(""),
    side: str = Form("front"),                       # v2.1 正/反面; SE9 uploader 带上, 旧客户端不带默认 front
    image: UploadFile = File(...),
):
    """接收 SE9 上传的 SN + 命中图，落盘 + 入库。"""
    sn = (sn or "").strip()
    if not sn:
        raise HTTPException(status_code=400, detail="sn 不能为空")
    if not _SN_RE.match(sn):
        raise HTTPException(status_code=400, detail="sn 仅允许字母/数字/下划线/连字符，长度 1-64")
    side = (side or "front").strip().lower()
    if side not in ("front", "back"):
        side = "front"                               # 未知值兜底为 front, 不 400(容错优先)
    if image.content_type not in _ALLOWED_CT:
        raise HTTPException(status_code=400, detail=f"仅支持图片: {_ALLOWED_CT}")

    data = await _read_limited(image, _MAX_BYTES)
    if len(data) == 0:
        raise HTTPException(status_code=400, detail="空图片")
    if not _image_complete(data, image.content_type):
        # 不写盘、不入库：uploader 收到非 2xx 会保留未传状态，下一轮重传
        raise HTTPException(
            status_code=400,
            detail=f"图片不完整(收到 {len(data)} 字节)，上传被中断，请重传")

    captured_at = parse_ts(ts)
    stamp = (captured_at or datetime.now()).strftime("%Y%m%d_%H%M%S")
    ext = ".png" if image.content_type == "image/png" else ".jpg"
    rel = Path("sn_captures") / sn / f"{stamp}_{side}{ext}"   # v2.1 带 side, 正反同秒不覆盖
    data_dir = storage_service.data_root().resolve()
    abs_path = _ensure_within(data_dir, (data_dir / rel).resolve())
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(data)

    svc = get_service()
    saved = svc.add(sn=sn, image_path=str(rel), score=score,
                    captured_at=captured_at, source="SE9", side=side)   # v2.1 落 side
    _announce_stored(sn, side)          # 入库成功 → 语音提示换下一台
    return saved


# ── 缩略图 ────────────────────────────────────────────────────────────────
# 外观检测页一屏要显示上百张抓拍，原来每张都返回原图（实测 0.9~1.1MB/张）。
# 85 条记录 = 最多 170 张 ≈ 170MB，浏览器同类连接只有 6 条要排队，页面卡住、
# 后面的图请求超时（表现为"图像不完整"）；同时把盒子 load 顶到 11.86（4 核）。
# 缩略图缓存后单张约 30KB，同样的页面只需几 MB。
_THUMB_QUALITY = 80
_THUMB_MIN_W, _THUMB_MAX_W = 64, 1280
_THUMB_DEFAULT_W = 360


# ── 入库语音提示 ──────────────────────────────────────────────────────────
# 相机识别到设备（SN）并入库后，播报「该设备已入库，请换下一个设备」。
# 同一台设备会成对上传正/背面两张，还可能被连续识别，所以：
#   1) 只在正面图入库时播（背面是配套留证图）；
#   2) 同一 SN 冷却 5 分钟，避免语音连播刷屏。
_STORED_ANNOUNCE_COOLDOWN = 300.0
_stored_seen: Dict[str, float] = {}
_stored_lock = threading.Lock()


def _announce_stored(sn: str, side: str) -> None:
    if side != "front":
        return
    now = time.time()
    with _stored_lock:
        last = _stored_seen.get(sn, 0.0)
        if now - last < _STORED_ANNOUNCE_COOLDOWN:
            return
        _stored_seen[sn] = now
        if len(_stored_seen) > 512:
            for key in [k for k, v in _stored_seen.items()
                        if now - v > _STORED_ANNOUNCE_COOLDOWN]:
                _stored_seen.pop(key, None)
    try:
        from ..services.production import audio_prompt
        audio_prompt.play_named("stored")     # data/audio/stored.wav
    except Exception as e:
        logger.warning("入库语音提示失败（忽略）: %s", e)


def _thumb_dir() -> Path:
    d = storage_service.data_root() / "thumb_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _make_thumb(src: Path, cap_id: int, width: int) -> Path:
    """生成（或复用）缩略图。抓拍图写入后不再变动，用 mtime 当版本号即可。"""
    dst = _thumb_dir() / f"{cap_id}_{width}_{int(src.stat().st_mtime)}.jpg"
    if dst.exists():
        return dst
    from PIL import Image, ImageFile
    # 少数上传被中断，落盘的 JPEG 是截断的（实测 85 条里有 5 条）。
    # 默认 PIL 会直接抛 OSError，导致列表退回 1MB 原图；这里容忍截断，
    # 缺的部分渲染成灰块，总比整页卡住好。
    ImageFile.LOAD_TRUNCATED_IMAGES = True
    tmp = dst.with_name(dst.name + f".{os.getpid()}.tmp")
    with Image.open(src) as im:
        # draft() 让 JPEG 解码器直接按目标尺寸的整数倍解，省掉全尺寸解码：
        # 实测单张生成 161~217ms -> 111ms（盒子 4 核还被 sn_monitor/console 占满）
        im.draft("RGB", (width * 2, width * 2))
        im = im.convert("RGB")
        im.thumbnail((width, width * 2))      # 等比缩到宽度上限
        im.save(tmp, "JPEG", quality=_THUMB_QUALITY, optimize=True)
    os.replace(tmp, dst)                      # 原子替换：并发请求不会读到半个文件
    return dst


@router.get("/captures")
async def list_captures(
    sn: Optional[str] = Query(None),
    start: Optional[str] = Query(None, description="入库时间起(含)，YYYY-MM-DD"),
    end: Optional[str] = Query(None, description="入库时间止(含当天)，YYYY-MM-DD"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """按 SN（可选）+ 入库时间范围（可选）分页查询抓拍列表。"""
    start_dt = parse_ts(start) if start else None
    end_dt = parse_ts(end) if end else None
    if end_dt:
        end_dt = end_dt + timedelta(days=1)  # 含当天：转成次日 0 点作为开区间上界
    svc = get_service()
    ret = svc.list(sn=sn, limit=limit, offset=offset, start=start_dt, end=end_dt)
    for it in ret["items"]:
        it["image_url"] = f"/api/v1/captures/{it['id']}/image"
        # 列表用缩略图，点开大图时前端仍走 image_url 取原图
        it["thumb_url"] = f"/api/v1/captures/{it['id']}/image?w={_THUMB_DEFAULT_W}"
    return ret


@router.get("/captures/{cap_id}/image")
async def get_capture_image(
    cap_id: int,
    w: Optional[int] = Query(None, ge=_THUMB_MIN_W, le=_THUMB_MAX_W,
                             description="缩略图宽度(px)；不传返回原图"),
):
    """返回某条抓拍的图片文件；带 w 参数时返回等比缩略图。"""
    from fastapi.responses import FileResponse
    svc = get_service()
    row = svc.get(cap_id)
    if not row:
        raise HTTPException(status_code=404, detail="抓拍不存在")
    abs_path = storage_service.data_root() / row["image_path"]
    if not abs_path.exists():
        # 切换保存位置后，旧图仍在历史目录
        abs_path = storage_service.LEGACY_DATA / row["image_path"]
    if not abs_path.exists():
        raise HTTPException(status_code=404, detail="图片文件缺失")
    if w:
        try:
            return FileResponse(str(_make_thumb(abs_path, cap_id, w)),
                                headers={"Cache-Control": "public, max-age=86400"})
        except Exception:
            pass      # 缩略图生成失败就退回原图，不影响功能
    return FileResponse(str(abs_path))
