"""固件版本管理（M1 骨架）

按产品线维护「是否烧录固件 + 当前版本」，并把固件压缩包池暴露给管理接口。
设计见 `docs/firmware-version-management-design.md`（v0.4）。

本模块只做状态与元数据：解压/应用/清理在后续里程碑实现，这里不碰
`Firmware/<line>/` 里的任何文件，也不改 interface_loop / flow_manager。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from ..config import Config

POOL_DIRNAME = "firmware_pool"
CONFIG_NAME = "firmware_config.json"
APPLIED_NAME = ".applied_version"
APPLY_DISK_FACTOR = 1.2   # 解压预估 × 1.2 才允许 apply
_ALERT_STATE: dict = {}    # line -> 上次 [ALERT] 时间（避免每次 state 刷日志）
ARCHIVE_SUFFIXES = (".tgz", ".tar.gz", ".tar")

# 固件包身份闸门（VO_product2 2026-12-26 20:45 定稿）
IDENTITY_LEVELS = ("ok", "attested", "suspect", "unknown")
PRODUCT_LINES = ("SE13", "SM13")
BOOT_SCRIPTS = ("boot_fip.scr", "boot_emmc.scr")
_HARDLINK_SUFFIXES = (".tgz", ".tar.gz", ".tar", ".gz", ".bin")
_APPLY_LOCK = threading.Lock()

# 版本名 = 压缩包文件名；只允许安全字符，禁止路径穿越
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
LINE_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")

DEFAULT_LINE_CONFIG = {
    "flash_enabled": False,
    "version": "",
    "verify_work_order_fw": True,
    "updated_at": "",
    "updated_by": "",
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def pool_root() -> Path:
    return Config.DATA_DIR / POOL_DIRNAME


def firmware_root(line: str) -> Path:
    return Config.DATA_DIR / "Firmware" / str(line)


def config_path() -> Path:
    return Config.CFG_DIR / CONFIG_NAME


def _db_path() -> Path:
    return Config.DATA_DIR / "results.db"


def valid_line(line: str) -> bool:
    return bool(LINE_RE.fullmatch(str(line or "")))


def valid_version(version: str) -> bool:
    v = str(version or "")
    if not v or ".." in v or v.startswith("."):
        return False
    return bool(VERSION_RE.fullmatch(v))


def _read_raw_config() -> dict:
    p = config_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception:
        return {}


def _write_raw_config(data: dict) -> None:
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def enabled() -> bool:
    """特性开关 firmware.version_management.enabled，默认 false。"""
    raw = _read_raw_config()
    vm = raw.get("version_management") or {}
    return bool(vm.get("enabled", False))


def set_enabled(value: bool) -> dict:
    raw = _read_raw_config()
    vm = dict(raw.get("version_management") or {})
    vm["enabled"] = bool(value)
    vm["updated_at"] = _now()
    raw["version_management"] = vm
    _ensure_defaults(raw)
    _write_raw_config(raw)
    return vm


# ---------------------------------------------------------------------------
# 池扫描
# ---------------------------------------------------------------------------
def _is_temp_name(name: str) -> bool:
    """上传/拼装临时目录或半包：绝不能算池条目（现场 .chunks/.parts 等）。"""
    n = str(name or "")
    low = n.lower()
    if low in (".chunks", ".parts") or low.startswith(".incoming"):
        return True
    return low.endswith((".part", ".tmp", ".partial", ".download"))


def _iter_archives(line: str) -> list[Path]:
    """池内压缩包：支持扁平与「一级版本目录」两种布局。

    点号目录（`.chunks`/`.parts`/`.incoming-*`）与 `*.part/*.tmp` 等临时
    文件一律排除，避免把上传中的半包当成可选版本。
    """
    root = pool_root() / str(line)
    if not root.is_dir():
        return []
    out = []
    try:
        entries = list(root.iterdir())
    except Exception:
        return []
    for p in entries:
        if _is_temp_name(p.name) or p.name.startswith("."):
            continue
        if p.is_file() and p.name.endswith(ARCHIVE_SUFFIXES):
            out.append(p)
            continue
        if not p.is_dir():
            continue
        try:
            for sub in p.iterdir():
                if _is_temp_name(sub.name):
                    continue
                if sub.is_file() and sub.name.endswith(ARCHIVE_SUFFIXES):
                    out.append(sub)
        except Exception:
            continue
    return sorted(out, key=lambda x: x.name)


def _meta_path(archive: Path) -> Path:
    return archive.with_name(archive.name + ".meta.json")


def read_meta(archive: Path) -> dict:
    p = _meta_path(archive)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def read_applied(line: str) -> dict:
    p = firmware_root(line) / APPLIED_NAME
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# 产物身份：包内 line 标识 + 跨池/跨线硬链接
# ---------------------------------------------------------------------------
_LINE_IN_TEXT = re.compile(r"(?<![A-Z0-9])(SE13|SM13)(?![0-9])", re.I)


def _norm_line(value) -> str:
    """把任意文本归一为产品线（SE13/SM13）；取不到返回空串。

    只认已知产品线字样，`chip.txt=cv84x6` 或目录名 `tftp` 不算身份。
    """
    text = str(value or "").strip().upper()
    m = _LINE_IN_TEXT.search(text)
    return m.group(1).upper() if m else ""


def _tar_small_files(archive: Path, names: set[str],
                     limit: int = 65536) -> dict[str, str]:
    """流式读取包内指定 basename 的小文件内容（找到即停，不落盘）。"""
    wanted = {n.lower() for n in names}
    found: dict[str, str] = {}
    try:
        with tarfile.open(archive, "r:*") as tf:
            for m in tf:
                if not m.isfile():
                    continue
                base = m.name.rsplit("/", 1)[-1].lower()
                if base not in wanted or base in {n.rsplit("/", 1)[-1].lower()
                                                  for n in found}:
                    continue
                f = tf.extractfile(m)
                if f is None:
                    continue
                try:
                    found[m.name] = f.read(limit).decode("utf-8", errors="ignore")
                except Exception:
                    continue
                if {n.rsplit("/", 1)[-1].lower() for n in found} >= wanted:
                    break
    except Exception:
        return found
    return found


def read_package_identity(archive: Path,
                          names: Optional[list[str]] = None) -> dict:
    """读包内身份标识；取不到返回 `line=""`（unknown）。

    顺序：`fw_version.json` 的 line → chip.txt/product(.txt) 内容中的
    SE13/SM13 → 顶层目录名（如 `se13/`）。注意 `chip.txt` 只有 `cv84x6`
    这类芯片名时不算身份，必须出现产品线字样。
    """
    texts = _tar_small_files(
        archive, {"fw_version.json", "chip.txt", "product", "product.txt"})
    for name, text in texts.items():
        if name.rsplit("/", 1)[-1].lower() != "fw_version.json":
            continue
        try:
            data = json.loads(text)
        except Exception:
            continue
        if isinstance(data, dict):
            raw = (data.get("line") or data.get("product_line")
                   or data.get("product") or "")
            line = _norm_line(raw)
            if line:
                return {"line": line,
                        "source": f"fw_version.json:{name}",
                        "raw": str(raw)[:200]}
    for name, text in texts.items():
        if name.rsplit("/", 1)[-1].lower() == "fw_version.json":
            continue
        line = _norm_line(text)
        if line:
            return {"line": line, "source": f"text:{name}",
                    "raw": text.strip()[:200]}
    if names:
        top = _top_level_dir(names)
        line = _norm_line(top)
        if line:
            return {"line": line, "source": "top_dir", "raw": top}
    return {"line": "", "source": "", "raw": ""}


def _shared_file_paths(line: str, archive: Path) -> list[str]:
    """与该池条目同 inode 的其它池文件 / `Firmware/*/tftp.tgz`（跨线共用）。"""
    try:
        st = archive.stat()
    except Exception:
        return []
    key = (st.st_dev, st.st_ino)
    out: list[str] = []
    try:
        for d in pool_root().iterdir():
            if not d.is_dir() or d.name == line or not valid_line(d.name):
                continue
            for p in _iter_archives(d.name):
                try:
                    s = p.stat()
                except Exception:
                    continue
                if (s.st_dev, s.st_ino) == key:
                    out.append(str(p))
    except Exception:
        pass
    try:
        for d in (Config.DATA_DIR / "Firmware").iterdir():
            if not d.is_dir() or d.name == line:
                continue   # 本线根目录的 tftp.tgz 是正常副本，不算跨线共用
            if d.name not in PRODUCT_LINES:
                continue   # cv84x6 等全局模板不在「跨产品线」判定范围
            # 兼容两种布局：Firmware/<line>/tftp.tgz 与 Firmware/cv84x6/tftp/tftp.tgz
            for p in (d / "tftp.tgz", d / "tftp" / "tftp.tgz"):
                try:
                    s = p.stat()
                except Exception:
                    continue
                if (s.st_dev, s.st_ino) == key:
                    out.append(str(p))
    except Exception:
        pass
    return sorted(set(out))


def _global_template_paths(line: str, archive: Path) -> list[str]:
    """与全局模板 `Firmware/cv84x6/**` 同 inode 的文件（污染源，warn 不阻断）。"""
    try:
        st = archive.stat()
    except Exception:
        return []
    key = (st.st_dev, st.st_ino)
    base = Config.DATA_DIR / "Firmware" / "cv84x6"
    out: list[str] = []
    if not base.is_dir():
        return out
    try:
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            name = p.name.lower()
            if not (name.endswith(_HARDLINK_SUFFIXES) or name == "fip.bin"):
                continue
            try:
                s = p.stat()
            except Exception:
                continue
            if (s.st_dev, s.st_ino) == key:
                out.append(str(p))
    except Exception:
        pass
    return sorted(set(out))


def _staging_dirs(line: str) -> list[Path]:
    """apply 进行中的临时解压目录（正常结束后会被删除）。"""
    root = firmware_root(line)
    try:
        return sorted(p for p in root.iterdir()
                      if p.is_dir() and p.name.startswith(".staging-"))
    except Exception:
        return []


def tftp_sync_source(line: str, allow_unverified: bool = False) -> tuple[Optional[Path], str]:
    """接口循环同步 TFTP 根时应使用的「本 line 固件包」目录。

    返回 `(目录, 原因)`，**绝不返回全局 cv84x6/SM13 包目录**：
    - `("", "disabled")`：该 line 未开启烧录 → 调用方完全跳过同步；
    - `("", "no_applied")`：已开启烧录但没有 `.applied_version` → 跳过；
    - `("", "version_mismatch")`：配置版本与已 apply 版本不一致 → 跳过；
    - `("", "md5_failed")`：已 apply 版本 md5 校验失败 → 跳过；
    - `("", "suspect")`：已 apply 包身份 suspect → 调用方必须 `[ALERT]`；
    - `("", "attested_unverified")`：attested 但任务未允许 unverified；
    - `("", "unknown_identity")`：身份未知/缺失；
    - `(staging, "staging")`：apply 进行中，用该 line 自己的 staging 目录；
    - `(root, "applied")`：已 apply 完成，版本包就是 `Firmware/<line>/` 根目录。
    """
    if not valid_line(line):
        return None, "invalid_line"
    try:
        cfg = line_config(line, persist=False)
    except Exception:
        return None, "config_error"
    if not cfg.get("flash_enabled"):
        return None, "disabled"
    applied = read_applied(line)
    version = str(applied.get("version") or "")
    cfg_version = str(cfg.get("version") or "")
    if not version:
        return None, "no_applied"
    if cfg_version and version != cfg_version:
        return None, "version_mismatch"
    ident = applied.get("identity") or {}
    level = str(ident.get("level") or "unknown")
    if applied.get("md5_ok") is False:
        return None, "md5_failed"
    if level == "suspect":
        return None, "suspect"
    if level == "attested" and not allow_unverified:
        return None, "attested_unverified"
    if level not in ("ok", "attested"):
        return None, "unknown_identity"
    stages = _staging_dirs(line)
    if stages:
        return stages[-1], "staging"
    root = firmware_root(line)
    return (root, "applied") if root.is_dir() else (None, "no_applied")


def pool_items(line: str, with_identity: bool = True) -> list[dict]:
    """池内条目（只读扫描，不校验内容）。

    `with_identity=False` 用于只需要版本清单的内部调用（避免重复 stat 扫描）。
    """
    applied = read_applied(line)
    items = []
    for archive in _iter_archives(line):
        name = archive.name
        if not valid_version(name):
            continue
        try:
            st = archive.stat()
            size = st.st_size
            mtime = int(st.st_mtime)
        except Exception:
            continue
        meta = read_meta(archive)
        item = {
            "version": name,
            "filename": name,
            "path": str(archive),
            "bytes": size,
            "size_mb": round(size / 1048576, 1),
            "imported_at": meta.get("imported_at") or "",
            "source": meta.get("source") or "",
            "sha256": meta.get("sha256") or "",
            "has_meta": bool(meta),
            "fw_version": meta.get("fw_version") or {},
            "has_md5_txt": meta.get("has_md5_txt"),
            "mtime": mtime,
            "applied": bool(applied and applied.get("version") == name),
        }
        if with_identity:
            ident = _identity_from_static(line, archive)
            item.update({
                "identity": ident.get("level") or "unknown",
                "identity_detail": ident,
                "shared_lines": meta.get("shared_lines") or [],
                "shared_reason": meta.get("shared_reason") or "",
                "shared_by": meta.get("shared_by") or "",
                "shared_at": meta.get("shared_at") or "",
                "identity_line": _norm_line(
                    (meta.get("fw_version") or {}).get("line")
                    if isinstance(meta.get("fw_version"), dict) else ""),
                "nlink": int(st.st_nlink or 0),
                "shared_with": _shared_file_paths(line, archive),
            })
        items.append(item)
    return items


def root_state(line: str) -> dict:
    """TFTP 根现状：文件数/占用/是否含烧录包（只读）。"""
    root = firmware_root(line)
    keep_prefix = "oem_"
    keep_names = _keep_names()
    files = 0
    package_files = 0
    keep_files = 0
    total = 0
    if root.is_dir():
        for p in root.iterdir():
            if p.is_dir():
                continue
            if p.name.startswith("."):
                continue   # .applied_version 等控制文件不计入文件数
            files += 1
            try:
                total += p.stat().st_size
            except Exception:
                pass
            if p.name in keep_names or p.name.startswith(keep_prefix):
                keep_files += 1
            else:
                package_files += 1
    applied = read_applied(line)
    return {
        "path": str(root),
        "exists": root.is_dir(),
        "files": files,
        "package_files": package_files,
        "keep_files": keep_files,
        "bytes": total,
        "size_mb": round(total / 1048576, 1),
        "has_package": package_files > 0,
        "applied": applied,
    }


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def _migrate_sm13(raw: dict) -> None:
    """迁移：SM13 默认开启烧录并绑定池内现有包（没有包则留空等导入）。"""
    lines = raw.setdefault("lines", {})
    if "SM13" in lines:
        return
    archives = _iter_archives("SM13")
    cfg = dict(DEFAULT_LINE_CONFIG)
    cfg["flash_enabled"] = True
    cfg["version"] = archives[0].name if archives else ""
    cfg["updated_at"] = _now()
    cfg["updated_by"] = "migration"
    if not cfg["version"]:
        cfg["migration_note"] = "池内暂无 SM13 压缩包，导入后需绑定版本"
    lines["SM13"] = cfg


def _ensure_defaults(raw: dict) -> None:
    raw.setdefault("version_management", {"enabled": False})
    lines = raw.setdefault("lines", {})
    for line in ("SE13", "SM13"):
        if line not in lines:
            if line == "SM13":
                _migrate_sm13(raw)
            else:
                cfg = dict(DEFAULT_LINE_CONFIG)
                cfg["updated_at"] = _now()
                cfg["updated_by"] = "default"
                lines[line] = cfg


def _load_or_init(persist: bool = True) -> dict:
    """读取配置；首次/缺字段时把默认值与 SM13 迁移结果落盘（幂等）。

    `persist=False` 供接口循环等只读路径使用：缺失时按默认值返回，
    不产生配置文件副作用（测试/只读调用不应改工作区）。
    """
    raw = _read_raw_config()
    before = json.dumps(raw, sort_keys=True, ensure_ascii=False)
    _ensure_defaults(raw)
    after = json.dumps(raw, sort_keys=True, ensure_ascii=False)
    if persist and (after != before or not config_path().exists()):
        try:
            _write_raw_config(raw)
        except Exception:
            pass
    return raw


def line_config(line: str, persist: bool = True) -> dict:
    if not valid_line(line):
        raise ValueError(f"产品线非法: {line!r}")
    raw = _load_or_init(persist=persist)
    cfg = dict(DEFAULT_LINE_CONFIG)
    cfg.update(raw.get("lines", {}).get(line) or {})
    cfg["line"] = line
    return cfg


def save_line_config(line: str, flash_enabled: bool, version: str = "",
                     verify_work_order_fw: bool = True,
                     updated_by: str = "", allow_unverified: bool = False,
                     reason: str = "", operator: str = "") -> dict:
    """保存某产品线配置；开启烧录时必须通过产物身份闸门（四态）。

    - ok：直接允许；
    - attested：必须带 `allow_unverified=true` + 原因，写 attest_override 审计；
    - unknown：先实测（解压 + md5）再判定；允许时按 attested 处理；
    - suspect：一律拒绝。
    """
    if not valid_line(line):
        raise ValueError(f"产品线非法: {line!r}")
    version = str(version or "").strip()
    if version and not valid_version(version):
        raise ValueError(f"版本名非法: {version!r}（仅允许字母数字 . _ -）")
    if flash_enabled:
        if not version:
            raise ValueError("开启烧录时必须选择固件版本")
        item = next((i for i in pool_items(line, with_identity=False)
                     if i["version"] == version), None)
        if not item:
            raise ValueError(f"固件池里没有该版本: {version}")
        archive = Path(item["path"])
        ident = _cached_identity(line, archive)
        if not ident or ident.get("level") == "unknown":
            # 没有实测/第一次绑定：做一次实测（约 1 分钟）；允许 override 时
            # 直接按 attested 记录。
            ident = measure_identity(line, version,
                                     attested=bool(allow_unverified),
                                     attested_by=operator, reason=reason)
        level = ident.get("level") or "unknown"
        if level == "suspect":
            raise ValueError(
                f"版本 {version} 身份不可用（identity=suspect）："
                + "; ".join(ident.get("reasons") or []))
        if level == "ok":
            pass
        elif level == "attested":
            if not allow_unverified or not str(reason or "").strip():
                raise ValueError(
                    "版本 {0} 是 attested（无 manifest/未验证），绑定/开启烧录"
                    "必须显式 allow_unverified=true 并填写原因".format(version))
            ident.update({"level": "attested",
                          "attested_by": str(operator or "")[:64],
                          "attested_at": _now(),
                          "reason": str(reason or "")[:500]})
            _write_identity_meta(archive, line, ident)
            add_log(line, version, "attest_override", "success",
                    operator=operator, source="config", error=reason)
        else:  # unknown
            raise ValueError(
                f"版本 {version} 身份未验证（identity=unknown）："
                + "; ".join(ident.get("reasons") or [])
                + "；如确认现场包可用，请带 allow_unverified=true + 原因")
    raw = _read_raw_config()
    _ensure_defaults(raw)
    cfg = dict(DEFAULT_LINE_CONFIG)
    cfg.update(raw.get("lines", {}).get(line) or {})
    cfg.update({
        "flash_enabled": bool(flash_enabled),
        "version": version,
        "verify_work_order_fw": bool(verify_work_order_fw),
        "updated_at": _now(),
        "updated_by": str(updated_by or "")[:64],
    })
    cfg.pop("migration_note", None)
    raw.setdefault("lines", {})[line] = cfg
    _write_raw_config(raw)
    return {**cfg, "line": line}


def _archive_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _tar_list(archive: Path) -> tuple[list[tuple[str, int]], int]:
    """列出包内普通文件与解压后字节数（流式读 gz，不落盘）。

    返回 ([(name, size)], entries)。entries 为压缩包内所有条目数（含顶层目录），
    与 `tar -tzf | wc -l` 对齐，便于和现场清点结果核对。
    """
    out: list[tuple[str, int]] = []
    entries = 0
    with tarfile.open(archive, "r:*") as tf:
        for m in tf:
            entries += 1
            if not m.isfile():
                continue
            out.append((m.name, int(m.size or 0)))
    return out, entries


def _top_level_dir(names: list[str]) -> str:
    tops = {n.split("/", 1)[0] for n in names if n}
    if len(tops) == 1:
        top = next(iter(tops))
        if all("/" in n for n in names):
            return top
    return ""


def _parse_md5_txt(path: Path) -> list[tuple[str, str]]:
    out = []
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{32}", parts[0]):
                out.append((parts[-1].lstrip("*").lstrip("./"), parts[0].lower()))
    except Exception:
        return []
    return out


def _scan_tar(archive: Path) -> dict:
    """流式扫描压缩包：条目/文件/字节、boot 脚本、包内 fw_version.json。

    一次扫描同时服务 dry-run 统计、身份判定与 apply 预检，避免 1.4G 包被
    反复读多遍。
    """
    info = {"files": [], "entries": 0, "bytes": 0, "boot": [],
            "fw_version_raw": "", "chip_txt": "", "error": ""}
    boot = set()
    try:
        with tarfile.open(archive, "r:*") as tf:
            for m in tf:
                info["entries"] += 1
                if not m.isfile():
                    continue
                info["files"].append((m.name, int(m.size or 0)))
                info["bytes"] += int(m.size or 0)
                base = m.name.rsplit("/", 1)[-1]
                if base in BOOT_SCRIPTS:
                    boot.add(base)
                if base == "fw_version.json" and not info["fw_version_raw"]:
                    f = tf.extractfile(m)
                    if f is not None:
                        info["fw_version_raw"] = f.read(65536).decode(
                            "utf-8", errors="ignore")
                elif base == "chip.txt" and not info["chip_txt"]:
                    f = tf.extractfile(m)
                    if f is not None:
                        info["chip_txt"] = f.read(4096).decode(
                            "utf-8", errors="ignore").strip()
    except Exception as e:  # 损坏/截断包
        info["error"] = f"{type(e).__name__}: {e}"[:300]
    info["boot"] = sorted(boot)
    return info


def _measure_identity(line: str, archive: Path, stage: Path,
                     scanned: Optional[dict] = None,
                     attested: bool = False, attested_by: str = "",
                     reason: str = "") -> dict:
    """解压到 stage 做 md5 全量校验并给出四态 identity。

    `stage` 由调用方创建/删除（dry-run 用 /tmp，apply 用 root/.staging-*）。
    """
    scan = scanned or _scan_tar(archive)
    top = _top_level_dir([n for n, _ in scan["files"]])
    measured = {"entries": scan["entries"], "files": len(scan["files"]),
                "bytes": scan["bytes"], "md5_ok": False,
                "md5_checked": 0, "has_md5_txt": False, "md5_failed": [],
                "top_dir": top}
    extract_error = ""
    if scan["error"]:
        extract_error = scan["error"]
    else:
        try:
            with tarfile.open(archive, "r:*") as tf:
                if hasattr(tarfile, "data_filter"):
                    tf.extractall(stage, filter="data")
                else:  # pragma: no cover - 旧 Python
                    tf.extractall(stage)
            base = stage / top if top else stage
            md5_txt = base / "md5.txt"
            manifest = _parse_md5_txt(md5_txt) if md5_txt.is_file() else []
            measured["has_md5_txt"] = bool(manifest)
            if manifest:
                failed = []
                for rel, expect in manifest:
                    f = base / rel
                    if not f.is_file():
                        failed.append(f"{rel}: 缺失")
                        continue
                    h = hashlib.md5()
                    with open(f, "rb") as fh:
                        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                            h.update(chunk)
                    if h.hexdigest() != expect:
                        failed.append(f"{rel}: md5 {h.hexdigest()[:8]} != {expect[:8]}")
                measured["md5_checked"] = len(manifest)
                measured["md5_failed"] = failed[:50]
                measured["md5_ok"] = not failed
            measured["extracted_files"] = sum(
                1 for _ in base.rglob("*") if _.is_file())
        except Exception as e:
            extract_error = f"{type(e).__name__}: {e}"[:300]
    identity = evaluate_identity(line, archive, scan, measured,
                                 attested=attested, attested_by=attested_by,
                                 reason=reason, error=extract_error)
    return {"scan": scan, "measured": measured, "identity": identity,
            "top_dir": top, "error": extract_error}


def evaluate_identity(line: str, archive: Path, scan: dict, measured: dict,
                      attested: bool = False, attested_by: str = "",
                      reason: str = "", error: str = "") -> dict:
    """四态 identity：ok / attested / suspect / unknown（PM 20:45 定稿）。

    - ok：包内有 fw_version.json 且 line 匹配、md5 全量通过、包含两个 boot 脚本、
      未与其它产线共享 inode；
    - attested：无 manifest（或无线份字段），管理员显式 attest（reason+operator）
      且已有实测（entries/files/bytes/md5_ok）；
    - suspect：manifest line 不匹配 / 跨线共享 inode / md5 失败 / 缺 boot 脚本 /
      缺 md5.txt；
    - unknown：包损坏/解压失败/无实测。
    """
    manifest = {}
    reasons: list[str] = []
    if error:
        # 读不出/解压失败/包损坏 → unknown（不是 suspect，suspect 需要有证据）
        try:
            st = archive.stat()
            size, mtime = int(st.st_size), int(st.st_mtime)
        except Exception:
            size, mtime = 0, 0
        return {"level": "unknown", "reasons": [error][:20],
                "manifest": {}, "measured": measured,
                "attested_by": "", "attested_at": "", "reason": "",
                "archive_size": size, "archive_mtime": mtime}
    raw = str(scan.get("fw_version_raw") or "")
    manifest_line = ""
    if raw:
        try:
            parsed = json.loads(raw)
        except Exception as e:
            reasons.append(f"manifest_parse_error: {e}"[:200])
            parsed = None
        if isinstance(parsed, dict):
            manifest = parsed
            manifest_line = _norm_line(
                parsed.get("line") or parsed.get("product_line")
                or parsed.get("product") or "")
            if not manifest_line:
                reasons.append("manifest_no_line")
        elif parsed is not None:
            reasons.append("manifest_invalid")
    elif not error:
        reasons.append("no_fw_version_json")

    meta_for_share = read_meta(archive)
    declared_lines = {
        str(x).upper() for x in (meta_for_share.get("shared_lines") or [])
        if valid_line(str(x))}
    shared = _shared_file_paths(line, archive)
    shared_declared = bool(shared) and line.upper() in declared_lines
    if shared_declared:
        reasons.append("shared_firmware(declared)")
    else:
        reasons.extend(f"shared_inode_with={p}" for p in shared)
    # 与全局模板共用 inode：污染源，warn 但不阻断（PM 21:11 两级口径）
    global_shared = _global_template_paths(line, archive)
    reasons.extend(f"shared_with_global_template={p}" for p in global_shared)
    if not measured.get("has_md5_txt"):
        reasons.append("no_md5_txt")
    elif not measured.get("md5_ok"):
        reasons.append("md5_failed")
    missing = [b for b in BOOT_SCRIPTS if b not in (scan.get("boot") or [])]
    if missing:
        reasons.append("missing_boot_scripts=" + ",".join(missing))
    if manifest_line and manifest_line.upper() != line.upper():
        reasons.append(f"manifest_line_mismatch={manifest_line}")

    blocking = [r for r in reasons
                if not r.startswith("no_fw_version_json")
                and not r.startswith("manifest_no_line")
                and not r.startswith("shared_with_global_template")
                and not r.startswith("shared_firmware(declared)")]
    warnings = [r for r in reasons
                if r.startswith("shared_with_global_template")]
    level = "suspect" if blocking else ""
    if not level:
        if shared_declared:
            # 声明式共享：meta.shared_lines 含目标线 → 视为 attested，不阻断
            level = "attested"
            if not attested:
                attested_by = attested_by or str(
                    meta_for_share.get("shared_by") or "")
                reason = reason or str(meta_for_share.get("shared_reason") or "")
            if not manifest_line:
                reasons.append("no_manifest")
        elif manifest_line:
            level = "ok"
        elif attested:
            level = "attested"
            reasons.extend(["no_manifest", "attested_by_admin"])
        else:
            level = "unknown"
            reasons.append("no_manifest")
    try:
        st = archive.stat()
        size, mtime = int(st.st_size), int(st.st_mtime)
    except Exception:
        size, mtime = 0, 0
    meta = read_meta(archive)
    return {
        "level": level,
        "reasons": reasons[:20],
        "warnings": warnings[:10],
        "manifest": manifest,
        "measured": measured,
        "declared_line": str(line) if level == "attested" else "",
        # PM 20:50 口径：背书事实以对象形式落 meta
        "attested": (
            {"line": line, "by": str(attested_by or "")[:64],
             "at": _now(), "reason": str(reason or "")[:500]}
            if level == "attested" else {}),
        "chip_txt": str(scan.get("chip_txt") or ""),
        "imported_at": meta.get("imported_at") or (_now() if level == "attested" else ""),
        "tarball_sha256": meta.get("sha256") or "",
        "dry_run": {"md5_ok": bool(measured.get("md5_ok")),
                    "md5_checked": int(measured.get("md5_checked") or 0)},
        "attested_by": str(attested_by or "")[:64],
        "attested_at": _now() if attested else "",
        "operator": str(attested_by or "")[:64],
        "reason": str(reason or "")[:500],
        "archive_size": size,
        "archive_mtime": mtime,
    }


def _write_identity_meta(archive: Path, line: str, identity: dict) -> None:
    meta = read_meta(archive)
    meta["identity"] = identity
    meta["identity_line"] = line
    meta["identity_updated_at"] = _now()
    # PM 20:55：背书事实同时平铺在 meta 顶层，便于审计/外部工具读取
    if identity.get("level") in ("ok", "attested"):
        measured = identity.get("measured") or {}
        meta.update({
            "declared_line": identity.get("declared_line") or "",
            "reason": identity.get("reason") or "",
            "operator": identity.get("operator") or "",
            "imported_at": identity.get("imported_at") or "",
            "entries": int(measured.get("entries") or 0),
            "files": int(measured.get("files") or 0),
            "bytes": int(measured.get("bytes") or 0),
            "tarball_sha256": identity.get("tarball_sha256") or "",
            "chip_txt": identity.get("chip_txt") or "",
            "dry_run": identity.get("dry_run") or {},
        })
    try:
        _meta_path(archive).write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _cached_identity(line: str, archive: Path) -> dict:
    """读 meta 里与当前文件大小/mtime 匹配的 identity；无则返回空。"""
    meta = read_meta(archive)
    ident = meta.get("identity")
    if not isinstance(ident, dict) or not ident.get("level"):
        return {}
    if meta.get("identity_line") not in (None, line):
        return {}
    try:
        st = archive.stat()
        if (int(ident.get("archive_size") or -1) != int(st.st_size)
                or int(ident.get("archive_mtime") or -1) != int(st.st_mtime)):
            return {}
    except Exception:
        return {}
    return ident


def measure_identity(line: str, version: str, attested: bool = False,
                     attested_by: str = "", reason: str = "") -> dict:
    """实测指定池版本的身份（解压到 /tmp，用完即删），并写 meta。"""
    if not valid_line(line):
        raise ValueError(f"产品线非法: {line!r}")
    if not valid_version(version):
        raise ValueError(f"版本名非法: {version!r}")
    item = next((i for i in pool_items(line, with_identity=False)
                 if i["version"] == version), None)
    if not item:
        raise ValueError(f"固件池里没有该版本: {version}")
    archive = Path(item["path"])
    if not archive.is_file():
        raise ValueError(f"池内压缩包不存在（可能被移走或删除）: {archive}")
    cached = _cached_identity(line, archive)
    if cached and not attested:
        # 文件没变，但可能新出现跨线硬链接：先做轻量静态检查，suspect 必须
        # 覆盖缓存，不能因为之前测过 ok 就放过新的污染。
        static = _identity_from_static(line, archive)
        if static.get("level") == "suspect":
            return static
        if static.get("warnings"):
            cached = dict(cached)
            cached["warnings"] = sorted(
                set((cached.get("warnings") or []) + static["warnings"]))
        return cached
    stage = Path(tempfile.mkdtemp(prefix="fw-ident-", dir="/tmp"))
    try:
        res = _measure_identity(line, archive, stage, attested=attested,
                                attested_by=attested_by, reason=reason)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    _write_identity_meta(archive, line, res["identity"])
    return res["identity"]


def _identity_from_static(line: str, archive: Path) -> dict:
    """池列表用的轻量 identity：不读整包，只用 meta 缓存 + 跨线 inode。"""
    cached = _cached_identity(line, archive)
    meta = read_meta(archive)
    declared = {str(x).upper() for x in (meta.get("shared_lines") or [])
                if valid_line(str(x))}
    shared = _shared_file_paths(line, archive)
    global_shared = _global_template_paths(line, archive)
    warn = [f"shared_with_global_template={p}" for p in global_shared]
    shared_declared = bool(shared) and line.upper() in declared
    if shared and not shared_declared:
        reasons = [f"shared_inode_with={p}" for p in shared]
        if cached.get("level") == "suspect":
            reasons = cached.get("reasons") or reasons
        return {"level": "suspect", "reasons": reasons + warn,
                "warnings": warn,
                "shared_lines": sorted(declared),
                "manifest": cached.get("manifest") or {},
                "measured": cached.get("measured") or {}}
    out = dict(cached) if cached else {
        "level": "attested" if shared_declared else "unknown",
        "reasons": [], "manifest": {}, "measured": {}}
    if shared_declared:
        out["level"] = "attested"
        out["reasons"] = sorted(set((out.get("reasons") or [])
                                    + ["shared_firmware(declared)"]))
        out["attested_by"] = (out.get("attested_by")
                              or str(meta.get("shared_by") or ""))
        out["reason"] = (out.get("reason")
                         or str(meta.get("shared_reason") or ""))
    out["warnings"] = sorted(set((out.get("warnings") or []) + warn))
    out["reasons"] = sorted(set((out.get("reasons") or []) + warn))
    out["shared_lines"] = sorted(declared)
    return out


def share_version(version: str, lines: list[str], reason: str = "",
                  operator: str = "") -> dict:
    """声明式共享：把同一份池包声明给多条产品线（幂等，硬链接不复制）。"""
    if not valid_version(version):
        raise ValueError(f"版本名非法: {version!r}")
    targets = sorted({str(x).upper() for x in (lines or [])
                      if valid_line(str(x))})
    if not targets:
        raise ValueError("share 至少需要一个合法产品线")
    found: list[tuple[str, Path]] = []
    for ln in PRODUCT_LINES:
        p = pool_root() / ln / version
        if p.is_file():
            found.append((ln, p))
    if not found:
        raise ValueError(f"固件池里没有该版本: {version}")
    # 优先选已有实测 identity 的路径作为 meta 源（PM 可能先手工建了空链接）
    src_line, src = max(
        found, key=lambda x: 1 if read_meta(x[1]).get("identity") else 0)
    for _, p in found:
        try:
            if not os.path.samefile(src, p):
                raise ValueError(
                    f"同名版本在多条线的池里指向不同文件，拒绝共享: {version}")
        except FileNotFoundError:
            raise ValueError(f"池内压缩包不存在: {p}")
    shared_at = _now()
    src_meta = read_meta(src)
    existing = [str(x).upper() for x in (src_meta.get("shared_lines") or [])
                if valid_line(str(x))]
    all_lines = sorted(set(existing) | set(targets) | {ln for ln, _ in found})
    reason = str(reason or "多条产品线共用同一固件")
    created: list[str] = []
    for ln in all_lines:
        dst = pool_root() / ln / version
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.link(src, dst)          # 只建硬链接，不复制 1.4G
            created.append(str(dst))
        else:
            try:
                if not os.path.samefile(src, dst):
                    raise ValueError(
                        f"{ln} 池里已有同名但不同 inode 的包，拒绝覆盖: {dst}")
            except FileNotFoundError:
                raise ValueError(f"池内压缩包不存在: {dst}")
        meta = read_meta(dst)
        if not meta:
            meta = dict(src_meta)
        meta.update({
            "shared_lines": all_lines,
            "shared_reason": reason,
            "shared_by": str(operator or "")[:64],
            "shared_at": shared_at,
        })
        ident = meta.get("identity")
        if isinstance(ident, dict) and ident:
            ident = dict(ident)
            ident["level"] = "attested"   # 共享声明本身即背书
            ident["reasons"] = sorted(set(
                (ident.get("reasons") or []) + ["shared_firmware(declared)"]))
            ident["attested_by"] = (str(operator or "")
                                    or ident.get("attested_by") or "")
            ident["reason"] = reason
            meta["identity"] = ident
        try:
            _meta_path(dst).write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        add_log(ln, version, "share", "success", operator=operator,
                source="share:" + ",".join(all_lines), error=reason)
    st = src.stat()
    return {"version": version, "shared_lines": all_lines,
            "shared_reason": reason, "shared_by": str(operator or ""),
            "shared_at": shared_at, "source_line": src_line,
            "inode": st.st_ino, "nlink": int(st.st_nlink or 0),
            "created": created}


def apply_version(line: str, version: str, allow_unverified: bool = False,
                  reason: str = "", operator: str = "") -> dict:
    """真实 apply：身份闸门 → 解压 staging → md5 → 原子切换 → 审计。"""
    if not valid_line(line):
        raise ValueError(f"产品线非法: {line!r}")
    if not valid_version(version):
        raise ValueError(f"版本名非法: {version!r}")
    cfg = line_config(line)
    if not cfg.get("flash_enabled"):
        raise ValueError("该产品线未开启烧录，拒绝 apply（请先开启并绑定版本）")
    if cfg.get("version") and cfg.get("version") != version:
        raise ValueError(f"配置绑定的版本是 {cfg.get('version')}，不是 {version}")
    item = next((i for i in pool_items(line, with_identity=False)
                 if i["version"] == version), None)
    if not item:
        raise ValueError(f"固件池里没有该版本: {version}")
    archive = Path(item["path"])
    if not archive.is_file():
        raise ValueError(f"池内压缩包不存在（可能被移走或删除）: {archive}")
    root = firmware_root(line)
    root.mkdir(parents=True, exist_ok=True)
    before = root_state(line)
    with _APPLY_LOCK:
        stage = root / f".staging-{uuid.uuid4().hex[:8]}"
        stage.mkdir(parents=True, exist_ok=True)
        trash = root / f".trash-{int(time.time())}"
        started = _now()
        moved: list[tuple[Path, Path]] = []
        try:
            cached = _cached_identity(line, archive)
            pre_attested = (cached.get("level") == "attested"
                            and bool(cached.get("attested_by")))
            res = _measure_identity(
                line, archive, stage,
                attested=bool(allow_unverified or pre_attested),
                attested_by=(operator or cached.get("attested_by") or ""),
                reason=(reason or cached.get("reason") or ""))
            ident = res["identity"]
            measured = res["measured"]
            if res["error"]:
                raise ValueError(f"解压失败: {res['error']}")
            level = ident["level"]
            shared_declared = any(
                str(r).startswith("shared_firmware(declared)")
                for r in (ident.get("reasons") or []))
            if level == "suspect":
                raise ValueError(
                    "包身份不可用（identity=suspect）：" + "; ".join(ident["reasons"]))
            # 共享声明的 attested 仍要求请求级 allow_unverified（PM 21:41）
            if level in ("unknown", "attested") and not (
                    allow_unverified or (pre_attested and not shared_declared)):
                raise ValueError(
                    "unverified_package: " + "; ".join(ident["reasons"])
                    + "；真实 apply 需先背书（allow_unverified=true + 原因）")
            # 已背书过的包：apply 允许，但审计/日志必须带背书人与原因
            if level != "ok" and not pre_attested:
                ident.update({"level": "attested",
                              "attested_by": str(operator or "")[:64],
                              "attested_at": _now(),
                              "reason": str(reason or "")[:500],
                              "attested": {}})
                ident["attested"] = {
                    "line": line, "by": str(operator or "")[:64],
                    "at": ident["attested_at"],
                    "reason": str(reason or "")[:500]}
                add_log(line, version, "attest_override", "success",
                        files=measured["files"], bytes_=measured["bytes"],
                        md5_ok=bool(measured["md5_ok"]), operator=operator,
                        source="apply", error=reason)
            elif level != "ok" and pre_attested:
                add_log(line, version, "apply_attested", "success",
                        files=measured["files"], bytes_=measured["bytes"],
                        md5_ok=bool(measured["md5_ok"]),
                        operator=cached.get("attested_by") or "",
                        source="apply", error=cached.get("reason") or "")
            # 原子切换：保留根目录里的压缩包，只替换解压文件
            base = stage / res["top_dir"] if res["top_dir"] else stage
            keep_names = _keep_names()
            to_move = []
            for p in root.iterdir():
                if not p.is_file() or p.name in keep_names:
                    continue
                if p.name.startswith("oem_"):
                    continue   # OEM bin 属于现场动态文件，apply 绝不能动
                if p.name.endswith(ARCHIVE_SUFFIXES):
                    continue
                to_move.append(p)
            if to_move:
                trash.mkdir(parents=True, exist_ok=True)
                for p in to_move:
                    dst = trash / p.name
                    os.replace(p, dst)
                    moved.append((dst, root / p.name))
            for src in base.rglob("*"):
                if not src.is_file():
                    continue
                rel = src.relative_to(base)
                dst = root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.exists() and dst.is_dir():
                    raise ValueError(f"目标路径是目录: {dst}")
                os.replace(src, dst)
            applied = {
                "line": line, "version": version, "applied_at": _now(),
                "files": measured["files"], "bytes": measured["bytes"],
                "md5_ok": bool(measured["md5_ok"]),
                "tarball_sha256": item.get("sha256") or "",
                "identity": ident,
            }
            (root / APPLIED_NAME).write_text(
                json.dumps(applied, ensure_ascii=False, indent=2), encoding="utf-8")
            _write_identity_meta(archive, line, ident)
            shutil.rmtree(stage, ignore_errors=True)
            add_log(line, version, "apply", "success",
                    files=measured["files"], bytes_=measured["bytes"],
                    md5_ok=bool(measured["md5_ok"]), operator=operator,
                    source="manual", started_at=started,
                    finished_at=_now())
            after = root_state(line)
            return {"line": line, "version": version, "dry_run": False,
                    "identity": ident, "archive": str(archive),
                    "trash": str(trash), "before": before, "after": after}
        except Exception as e:
            # 尽量回滚：把移进 trash 的旧文件放回，清掉半成品
            for dst, orig in moved:
                try:
                    os.replace(dst, orig)
                except Exception:
                    pass
            shutil.rmtree(stage, ignore_errors=True)
            add_log(line, version, "apply", "failed", operator=operator,
                    source="manual", started_at=started, finished_at=_now(),
                    error=str(e)[:500])
            if isinstance(e, ValueError):
                raise
            raise ValueError(f"apply 失败: {e}") from e


def clean_version(line: str, remove_package: Optional[bool] = None,
                  operator: str = "", source: str = "manual") -> dict:
    """清理 TFTP 根（幂等）。

    - 默认：关烧录的线删除 package 文件（回 keep-list），开烧录的线保留包；
    - 永远不删 oem_*.bin / config.txt* / fw_version.json / .applied_version 之外
      的保留文件；
    - 清 `.staging-*`、`.trash-*` 与 `.applied_version`。
    """
    if not valid_line(line):
        raise ValueError(f"产品线非法: {line!r}")
    cfg = line_config(line)
    if remove_package is None:
        remove_package = not bool(cfg.get("flash_enabled"))
    root = firmware_root(line)
    before = root_state(line)
    if root.is_dir():
        for p in root.iterdir():
            if p.is_dir() and (p.name.startswith(".staging-")
                               or p.name.startswith(".trash-")):
                shutil.rmtree(p, ignore_errors=True)
        applied = root / APPLIED_NAME
        if applied.exists():
            try:
                applied.unlink()
            except Exception:
                pass
        if remove_package:
            keep = _keep_names()
            for p in root.iterdir():
                if not p.is_file() or p.name in keep:
                    continue
                if p.name.startswith("oem_"):
                    continue   # 永不删除 oem_*.bin
                try:
                    p.unlink()
                except Exception:
                    pass
    after = root_state(line)
    add_log(line, cfg.get("version") or "", "clean", "success", operator=operator,
            source=source, files=after.get("files") or 0,
            bytes_=after.get("bytes") or 0, finished_at=_now())
    return {"line": line, "removed_package": bool(remove_package),
            "before": before, "after": after}


def _keep_names() -> set[str]:
    return {"config.txt", "config.txt.example", "fw_version.json", APPLIED_NAME}


def dry_run_apply(line: str, version: str, allow_unverified: bool = False,
                  reason: str = "", operator: str = "") -> dict:
    """M2 第一步：把包解压到 /tmp 并与包内 md5.txt 全量比对，不碰 TFTP 根。

    - 必须显式调用（API）；`feature.enabled=false` 时由 API 层拒绝；
    - 解压目录用后即删；
    - 返回文件数/字节/md5 结果 + 四态 identity，供 PM 验收；
    - 官方/历史包没有 fw_version.json 时，`allow_unverified=true` + reason
      相当于「导入动作背书」：身份记 attested，并把 declared_line/chip_txt/
      measured/sha256 等事实写进 `<pkg>.meta.json`（PM 20:55 口径）。
    """
    if not valid_line(line):
        raise ValueError(f"产品线非法: {line!r}")
    if not valid_version(version):
        raise ValueError(f"版本名非法: {version!r}")
    items = {i["version"]: i for i in pool_items(line, with_identity=False)}
    if version not in items:
        raise ValueError(f"固件池里没有该版本: {version}")
    archive = Path(items[version]["path"])
    # 池条目可能在扫描后被移走/删除（现场有人重排池目录）：给出明确 400，
    # 不能抛 FileNotFoundError 变 500，也不能让调用方以为已开始解压。
    if not archive.is_file():
        raise ValueError(f"池内压缩包不存在（可能被移走或删除）: {archive}")
    started = _now()
    t0 = time.time()
    scan = _scan_tar(archive)
    if scan["error"]:
        raise ValueError(f"压缩包无法读取: {scan['error']}")
    total_bytes = scan["bytes"]
    names = [n for n, _ in scan["files"]]
    top = _top_level_dir(names)
    # 磁盘余量：解压预估 × 1.2
    try:
        free = shutil.disk_usage("/tmp").free
    except Exception:
        free = 0
    need = int(total_bytes * APPLY_DISK_FACTOR)
    if free and free < need:
        raise ValueError(
            f"磁盘余量不足：需要 {need} 字节（解压 {total_bytes}×{APPLY_DISK_FACTOR}），"
            f"可用 {free} 字节")
    stage = Path(tempfile.mkdtemp(prefix="fw-dryrun-", dir="/tmp"))
    try:
        res = _measure_identity(line, archive, stage, scanned=scan,
                                attested=bool(allow_unverified),
                                attested_by=operator, reason=reason)
        measured = res["measured"]
        ident = res["identity"]
        _write_identity_meta(archive, line, ident)
        if allow_unverified and ident.get("level") == "attested":
            add_log(line, version, "attest_override", "success",
                    files=measured["files"], bytes_=measured["bytes"],
                    md5_ok=bool(measured["md5_ok"]), operator=operator,
                    source="dry_run", error=reason)
        return {
            "line": line, "version": version, "dry_run": True,
            "archive": str(archive), "archive_bytes": archive.stat().st_size,
            "files": measured["files"], "entries": measured["entries"],
            "bytes": measured["bytes"],
            "top_dir": top, "stripped": bool(top),
            "identity": ident["level"],
            "identity_detail": ident,
            "identity_source": (ident.get("manifest") or {}).get("line") or "",
            "pool_nlink": int(archive.stat().st_nlink or 0),
            "pool_shared": _shared_file_paths(line, archive),
            "md5_ok": bool(measured["md5_ok"]),
            "md5_checked": measured["md5_checked"],
            "md5_failed": measured["md5_failed"],
            "has_md5_txt": measured["has_md5_txt"],
            "staging": str(stage),
            "started_at": started,
            "finished_at": _now(),
            "duration_s": round(time.time() - t0, 1),
            "error": res["error"],
            "extracted_files": measured.get("extracted_files", 0),
        }
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def alert_if_package_but_disabled(line: str, throttle: bool = True,
                                  cfg: Optional[dict] = None,
                                  root: Optional[dict] = None) -> str:
    """flash_enabled=false 但 TFTP 根存在烧录包 → 返回告警并打 [ALERT]。

    `throttle=True` 用于 `state`（5 分钟节流，避免轮询刷日志）；
    接口循环同步后自检传 `throttle=False`，立即告警。
    """
    if cfg is None:
        cfg = line_config(line)
    if root is None:
        root = root_state(line)
    if cfg.get("flash_enabled") or not root.get("has_package"):
        return ""
    msg = (f"{line} 未开启烧录但 TFTP 根存在 {root.get('package_files')} 个烧录文件"
           f"（{root.get('size_mb')}MB），请检查是否被误解压")
    now = time.time()
    if not throttle or now - float(_ALERT_STATE.get(line) or 0) > 300:
        _ALERT_STATE[line] = now
        import logging
        logging.getLogger(__name__).warning("[ALERT] %s", msg)
    return msg


def _warn_if_package_but_disabled(line: str, cfg: dict, root: dict) -> str:
    """兼容旧调用：state 自检（带节流）。"""
    return alert_if_package_but_disabled(line, throttle=True, cfg=cfg, root=root)


def _warn_identity_not_ok(line: str, cfg: dict, items: list[dict],
                          applied: dict) -> str:
    """绑定的版本 identity != ok / 已 apply 包 suspect → state warning。"""
    warnings = []
    ver = str(cfg.get("version") or "")
    if ver and cfg.get("flash_enabled"):
        item = next((i for i in items if i["version"] == ver), None)
        level = (item or {}).get("identity") or "unknown"
        if level != "ok":
            warnings.append(
                f"{line} 绑定版本 {ver} 的 identity={level}，不可用于烧录")
    old_level = str((applied.get("identity") or {}).get("level") or "")
    if old_level == "suspect":
        warnings.append(
            f"{line} 已 apply 版本 {applied.get('version')} 的 identity=suspect")
    g_warn = [r for r in (applied.get("identity") or {}).get("warnings") or []
              if str(r).startswith("shared_with_global_template")]
    if g_warn:
        warnings.append(f"{line} 已 apply 包与全局模板共用 inode：" + "; ".join(g_warn[:3]))
    return "；".join(warnings)


def state(line: str) -> dict:
    if not valid_line(line):
        raise ValueError(f"产品线非法: {line!r}")
    cfg = line_config(line)
    root = root_state(line)
    items = pool_items(line)
    warn = _warn_if_package_but_disabled(line, cfg, root)
    ident_warn = _warn_identity_not_ok(line, cfg, items, root.get("applied") or {})
    if ident_warn:
        warn = (warn + "；" if warn else "") + ident_warn
    return {
        "line": line,
        "enabled": enabled(),
        "config": cfg,
        "root": root,
        "pool": {i["version"]: i for i in items},
        "pool_count": len(items),
        # 平台自检：关了烧录却还有烧录包 → 前端直接展示红字，不靠人肉发现
        "warning": warn,
    }


# ---------------------------------------------------------------------------
# 审计表 firmware_apply_log
# ---------------------------------------------------------------------------
def ensure_table() -> None:
    con = sqlite3.connect(str(_db_path()), timeout=20)
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS firmware_apply_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                line TEXT,
                version TEXT,
                action TEXT,
                status TEXT,
                files INTEGER DEFAULT 0,
                bytes INTEGER DEFAULT 0,
                md5_ok INTEGER DEFAULT 0,
                operator TEXT,
                source TEXT,
                started_at TEXT,
                finished_at TEXT,
                error TEXT
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_fw_log_line "
                    "ON firmware_apply_log(line, id)")
        con.commit()
    finally:
        con.close()


def add_log(line: str, version: str, action: str, status: str,
            files: int = 0, bytes_: int = 0, md5_ok: bool = False,
            operator: str = "", source: str = "", error: str = "",
            started_at: str = "", finished_at: str = "") -> int:
    ensure_table()
    con = sqlite3.connect(str(_db_path()), timeout=20)
    try:
        cur = con.execute(
            "INSERT INTO firmware_apply_log(line,version,action,status,files,"
            "bytes,md5_ok,operator,source,started_at,finished_at,error) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (line, version, action, status, int(files), int(bytes_),
             1 if md5_ok else 0, operator, source,
             started_at or _now(), finished_at, error))
        con.commit()
        return int(cur.lastrowid or 0)
    finally:
        con.close()


def logs(limit: int = 50) -> list[dict]:
    ensure_table()
    limit = max(1, min(int(limit or 50), 500))
    con = sqlite3.connect(str(_db_path()), timeout=20)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT * FROM firmware_apply_log ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()
