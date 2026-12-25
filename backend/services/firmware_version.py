"""固件版本 manifest 解析与比对。

固件包目录里放 ``fw_version.json``，由固件构建流程生成；平台在接口测试
``firmware_version_check`` 步骤读取 ``bm_version`` 后按字段精确比对。

只比对与发布固件身份相关的字段：
- SDK / libsophon：版本号精确相等
- U-Boot / Kernel：版本串精确到 commit，忽略构建日期
BL2/BL31 不参与判断（现场版本带 -dirty，且不属于本检查范围）。
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Optional

from ..config import Config

logger = logging.getLogger(__name__)

# 必须由 manifest 提供并精确匹配的字段
REQUIRED_FIELDS = ("uboot", "kernel")
# 可选字段：manifest 里有才比对
OPTIONAL_FIELDS = ("sdk", "libsophon")

_RE_SDK = re.compile(r"^SophonSDK\([^)]*\)\s+(\S+)\s*$", re.M)
_RE_LIBSOPHON = re.compile(r"^sophon-soc-libsophon\s*:\s*(\S+)", re.M)
_RE_UBOOT = re.compile(r"^U-Boot\s+(\S+)", re.M)
_RE_KERNEL = re.compile(r"^KernelVersion\s*:\s*Linux\s+\S+\s+(\S+)", re.M)


class FirmwareVersionError(RuntimeError):
    """manifest 缺失/内容非法，或实际固件版本无法解析。"""


def parse_bm_version(text: str) -> dict:
    """把 ``bm_version`` 输出解析为 {sdk, libsophon, uboot, kernel}。"""
    text = str(text or "")
    out: dict[str, str] = {}
    for key, regex in (("sdk", _RE_SDK), ("libsophon", _RE_LIBSOPHON),
                       ("uboot", _RE_UBOOT), ("kernel", _RE_KERNEL)):
        m = regex.search(text)
        if m:
            out[key] = m.group(1).strip()
    return out


def _clean(value) -> str:
    return str(value or "").strip().strip("'\"")


def load_manifest(path: Path) -> dict:
    """读取并校验 fw_version.json，返回 {uboot, kernel, sdk?, libsophon?}。"""
    p = Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise FirmwareVersionError(f"固件 manifest 不存在: {p}")
    except Exception as e:
        raise FirmwareVersionError(f"固件 manifest 读取失败 {p}: {e}")
    if not isinstance(data, dict):
        raise FirmwareVersionError(f"固件 manifest 格式非法（应为 JSON 对象）: {p}")

    # 兼容 {"version": {...}} / {"versions": {...}} 两种嵌套写法
    for key in ("version", "versions"):
        if isinstance(data.get(key), dict):
            data = data[key]
            break

    out = {}
    for key in REQUIRED_FIELDS + OPTIONAL_FIELDS:
        val = _clean(data.get(key))
        if val:
            out[key] = val
    missing = [k for k in REQUIRED_FIELDS if not out.get(k)]
    if missing:
        raise FirmwareVersionError(
            f"固件 manifest 缺少必填字段 {', '.join(missing)}: {p}")
    return out


def _candidate_paths(line: str, params: Optional[dict]) -> list[Path]:
    params = params or {}
    out: list[Path] = []

    def add(raw):
        raw = str(raw or "").strip()
        if not raw:
            return
        p = Path(raw)
        if not p.is_absolute():
            p = Config.ATHENA2_ROOT / p
        out.append(p)

    add(params.get("fw_manifest"))
    add(params.get("fw_version_manifest"))
    add(params.get("manifest"))

    line = str(line or "").strip().upper()
    if line:
        out.append(Config.DATA_DIR / "Firmware" / line / "fw_version.json")
        out.append(Config.CFG_DIR / f"{line}_cfg" / "fw_version.json")
    # 兼容全局固件包目录（生产 flow 通常会显式传 fw_manifest，这里只做兜底）
    try:
        from .production import firmware_service
        from .production.flow_manager import load_config
        cfg = load_config()
        out.append(firmware_service.firmware_dir(cfg) / "fw_version.json")
        out.append(firmware_service.package_dir(cfg) / "fw_version.json")
    except Exception:
        pass
    return out


def find_manifest(line: str, params: Optional[dict] = None) -> Path:
    """按优先级查找 manifest：显式参数 → 产品 TFTP 目录 → 产品 cfg → 全局固件包。"""
    candidates = _candidate_paths(line, params)
    for p in candidates:
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    shown = ", ".join(str(p) for p in candidates[:6])
    raise FirmwareVersionError(
        f"未找到固件版本 manifest（fw_version.json，line={line or '-'}）；已查找: {shown}")


def compare_versions(actual: dict, expected: dict) -> tuple[bool, list[str]]:
    """逐字段精确比对，返回 (ok, detail_lines)。BL2/BL31 不参与。"""
    details: list[str] = []
    ok = True
    for key in REQUIRED_FIELDS + OPTIONAL_FIELDS:
        exp = _clean(expected.get(key))
        if not exp:
            if key in REQUIRED_FIELDS:
                details.append(f"{key}: manifest 缺少期望值")
                ok = False
            continue
        act = _clean(actual.get(key))
        if not act:
            details.append(f"{key}: 设备 bm_version 未解析到（期望 {exp}）")
            ok = False
        elif act != exp:
            details.append(f"{key}: 期望 {exp}，实际 {act}")
            ok = False
        else:
            details.append(f"{key}: {act}（通过）")
    return ok, details


def check_text(text: str, manifest_path: Path) -> tuple[bool, str]:
    """解析 bm_version 文本并与 manifest 比对，返回 (ok, 可读详情)。"""
    expected = load_manifest(manifest_path)
    actual = parse_bm_version(text)
    ok, details = compare_versions(actual, expected)
    header = f"固件 manifest: {manifest_path}"
    return ok, header + "\n" + "\n".join(details)
