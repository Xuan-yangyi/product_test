"""固件包管理：扫描、md5 计算（带缓存）、随包清单校验。

固件放在 `data/Firmware/<chip>/`（`.gitignore` 已覆盖 `data/*`，不会进仓库）。
1GB 的包每次全量算 md5 要几秒，按 (name,size,mtime) 缓存到 log/firmware_md5.json。
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
from pathlib import Path
from typing import Optional

from ...config import Config

logger = logging.getLogger(__name__)

CACHE_FILE = Config.LOG_DIR / "firmware_md5.json"


def _cache_load() -> dict:
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _cache_save(data: dict) -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception as e:
        logger.warning(f"写 md5 缓存失败（忽略）: {e}")


def md5_of(path: Path, use_cache: bool = True) -> str:
    stat = path.stat()
    # 键里必须带目录：不同芯片目录下可能有同名同大小同 mtime 的包
    key = f"{path.resolve()}:{stat.st_size}:{int(stat.st_mtime)}"
    if use_cache:
        cached = _cache_load()
        if cached.get(key):
            return cached[key]
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()
    if use_cache:
        cached = _cache_load()
        cached[key] = digest
        # 只保留最近 50 条，避免缓存无限长
        if len(cached) > 50:
            cached = dict(list(cached.items())[-50:])
        _cache_save(cached)
    return digest


def firmware_dir(cfg: dict) -> Path:
    d = Path(cfg.get("firmware", {}).get("dir", "data/Firmware/cv84x6"))
    if not d.is_absolute():
        d = Config.ATHENA2_ROOT / d
    return d


def manifest_expected(dir_path: Path, filename: str, patterns: list[str]) -> Optional[str]:
    """从随包清单里取该文件的期望 md5；清单格式兼容 `md5sum` 输出与 `<md5>  <file>`。"""
    for pat in patterns or ["*.md5", "md5sum.txt"]:
        for manifest in dir_path.glob(pat):
            if not manifest.is_file():
                continue
            try:
                for line in manifest.read_text(encoding="utf-8", errors="ignore").splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].lower() != "md5":
                        digest, name = parts[0], parts[-1].lstrip("*")
                        if Path(name).name == filename:
                            return digest.lower()
                    elif len(parts) == 2 and parts[1] == filename:
                        return parts[0].lower()
            except Exception as e:
                logger.warning(f"读取清单 {manifest} 失败: {e}")
    return None


def list_firmware(cfg: dict, with_md5: bool = False) -> dict:
    """列出芯片目录下的固件包。

    默认只对「配置文件里指定的默认包」算 md5（1GB 包全量算要好几秒，多包会把
    页面请求拖超时）；其余文件 md5 返回 null，需要时用 /firmware?with_md5=1 全量算。
    """
    d = firmware_dir(cfg)
    patterns = cfg.get("verify", {}).get("md5_manifest", ["*.md5", "md5sum.txt"])
    default_file = cfg.get("firmware", {}).get("file", "")
    items = []
    if d.is_dir():
        for p in sorted(d.iterdir()):
            if not p.is_file() or p.suffix in (".md5", ".txt"):
                continue
            expected = manifest_expected(d, p.name, patterns)
            is_default = p.name == default_file
            actual = md5_of(p) if (with_md5 or is_default) else None
            items.append({
                "name": p.name,
                "size": p.stat().st_size,
                "mtime": int(p.stat().st_mtime),
                "md5": actual,
                "expected_md5": expected or "",
                "verified": (actual == expected) if (expected and actual) else None,
                "default": is_default,
            })
    return {"dir": str(d), "exists": d.is_dir(), "items": items}


def verify(path: Path, cfg: dict) -> dict:
    """校验单个固件包：优先比清单，无清单则仅返回实际 md5（由调用方决定是否接受）。"""
    if not path.is_file():
        return {"ok": False, "reason": f"固件不存在: {path}", "md5": ""}
    patterns = cfg.get("verify", {}).get("md5_manifest", ["*.md5", "md5sum.txt"])
    actual = md5_of(path)
    expected = manifest_expected(path.parent, path.name, patterns)
    if expected and actual != expected:
        return {"ok": False, "reason": f"md5 与清单不一致（清单 {expected} / 实际 {actual}）",
                "md5": actual, "expected": expected}
    return {"ok": True, "reason": "清单校验通过" if expected else "无清单，仅记录实际 md5",
            "md5": actual, "expected": expected or ""}
