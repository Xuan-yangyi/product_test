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
    # 键里必须带目录，且用纳秒 mtime：秒级 mtime 下「同秒内改写同大小文件」会命中旧缓存
    key = f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}"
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


def package_dir(cfg: dict) -> Path:
    """tftp 包目录（如 data/Firmware/cv84x6/tftp）：里面是 boot.scr + 分片固件 + md5.txt。"""
    name = str(cfg.get("firmware", {}).get("file", "") or "")
    return firmware_dir(cfg) / name


def _read_md5_manifest(pkg: Path) -> list[tuple[str, str]]:
    """读包内 md5.txt（`<md5>  <file>` 格式），返回 [(文件名, md5)]。"""
    manifest = pkg / "md5.txt"
    if not manifest.is_file():
        return []
    out = []
    for line in manifest.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 32:
            out.append((parts[-1].lstrip("*"), parts[0].lower()))
    return out


def verify_package(pkg: Path, cfg: dict) -> dict:
    """逐文件校验 tftp 包（以包内 md5.txt 为准）。

    1GB 包全部算一遍要十几秒，`md5_of` 按 (路径,大小,mtime) 缓存，重复启动流程很快。
    返回的 md5 用清单文件本身的 md5 作为「包指纹」，不拿 1GB 数据当指纹。
    """
    if not pkg.is_dir():
        return {"ok": False, "reason": f"固件包目录不存在: {pkg}", "md5": "", "checked": 0}
    entries = _read_md5_manifest(pkg)
    if not entries:
        return {"ok": False, "reason": f"包内缺少 md5.txt: {pkg}", "md5": "", "checked": 0}

    failed, missing = [], []
    for name, expected in entries:
        f = pkg / name
        if not f.is_file():
            missing.append(name)
            continue
        if md5_of(f) != expected:
            failed.append(name)
    fingerprint = md5_of(pkg / "md5.txt")
    if missing or failed:
        detail = []
        if missing:
            detail.append(f"缺文件 {len(missing)} 个: {', '.join(missing[:5])}")
        if failed:
            detail.append(f"md5 不一致 {len(failed)} 个: {', '.join(failed[:5])}")
        return {"ok": False, "reason": "；".join(detail), "md5": fingerprint,
                "checked": len(entries), "missing": missing, "failed": failed}
    return {"ok": True, "reason": f"包内 {len(entries)} 个文件 md5 全部一致",
            "md5": fingerprint, "checked": len(entries)}


def package_size(pkg: Path) -> int:
    total = 0
    for p in pkg.rglob("*"):
        if p.is_file():
            total += p.stat().st_size
    return total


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
            is_default = p.name == default_file
            if p.is_dir():
                # tftp 包目录：只有默认包（或显式 with_md5）才逐文件算，避免 1GB 拖慢页面
                info = verify_package(p, cfg) if with_md5 else None  # 默认不算，1.4GB 全量校验会拖慢页面；流程 prepare 会强制校验
                items.append({
                    "name": p.name,
                    "kind": "package",
                    "size": package_size(p),
                    "mtime": int(p.stat().st_mtime),
                    "md5": info["md5"] if info else None,
                    "expected_md5": "",
                    "verified": info["ok"] if info else None,
                    "reason": info["reason"] if info else "",
                    "default": is_default,
                })
                continue
            if not p.is_file() or p.suffix in (".md5", ".txt"):
                continue
            expected = manifest_expected(d, p.name, patterns)
            actual = md5_of(p) if (with_md5 or is_default) else None
            items.append({
                "name": p.name,
                "kind": "file",
                "size": p.stat().st_size,
                "mtime": int(p.stat().st_mtime),
                "md5": actual,
                "expected_md5": expected or "",
                "verified": (actual == expected) if (expected and actual) else None,
                "default": is_default,
            })
    return {"dir": str(d), "exists": d.is_dir(), "items": items}


def verify(path: Path, cfg: dict) -> dict:
    """校验固件：目录按包内 md5.txt 逐文件校验，单文件优先比清单。"""
    if path.is_dir():
        return verify_package(path, cfg)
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
