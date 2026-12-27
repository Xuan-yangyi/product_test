"""P1-1 firmware_prepare：拉工单 → 解析 firmware → 准备 TFTP 根。

设计：`docs/firmware-auto-provision-design-20261227.md` §8.2/§9（P1-1）。

本模块只做“准备”，不创建测试任务；调用方在拿到 `prepared_*` 后再建任务。
- no_flash：只删上次 apply 写入的 `.applied_version.files_list`；
- flash：resolve 选包 → 磁盘/身份校验 → 复用 `apply_version` 原子切换；
- 同线 lease：同 mode/target 可共享，不同策略 409；
- 审计：`firmware_apply_log` action=`firmware_prepare` + 本模块 prepare 表。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from ..config import Config
from . import firmware_manager as fm
from . import idh_service

PREPARE_TTL = 600
DEFAULT_TFTP_IDLE_SECONDS = 30
_SHA_RE = re.compile(r"^[0-9a-fA-F]{64}$")

def _target_items(line: str, target: dict) -> list[dict]:
    sha = str(target.get("package_sha256") or "").lower()
    rel = str(target.get("release_version") or "")
    out = []
    try:
        for item in fm.pool_items(line):
            if sha and str(item.get("sha256") or "").lower() == sha:
                out.append(item)
            elif rel and str(item.get("release_version") or "") == rel:
                out.append(item)
    except Exception:
        return []
    return out


def _attestation(item: dict) -> dict:
    detail = item.get("identity_detail") or {}
    att = detail.get("attested")
    if not isinstance(att, dict) or not att:
        try:
            meta = fm.read_meta(Path(str(item.get("path") or "")))
            ident = meta.get("identity") or {}
            att = ident.get("attested") if isinstance(ident, dict) else {}
        except Exception:
            att = {}
    if not isinstance(att, dict):
        return {}
    by = str(att.get("by") or "").strip()
    at = str(att.get("at") or "").strip()
    reason = str(att.get("reason") or "").strip()
    if by and at and reason:
        return {"by": by, "at": at, "reason": reason}
    return {}


def _notify(progress, stage: str, bytes_done: int = 0,
            bytes_total: int = 0) -> None:
    if not progress:
        return
    try:
        progress(stage, int(bytes_done or 0), int(bytes_total or 0))
    except PrepareError:
        raise
    except Exception:
        pass


class PrepareError(Exception):
    """带机器码的 prepare 失败，API 层据此映射 400/404/409/502。"""

    def __init__(self, code: str, message: str,
                 status_code: int = 409, **detail):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.detail = detail


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=20)
    con.row_factory = sqlite3.Row
    return con


def _ensure_tables(con: sqlite3.Connection) -> None:
    con.execute(
        "CREATE TABLE IF NOT EXISTS firmware_prepare ("
        "prepare_id TEXT PRIMARY KEY, test_code TEXT, wo_no TEXT, line TEXT, "
        "mode TEXT, policy_source TEXT, target_json TEXT, policy_key TEXT, "
        "status TEXT, package_version TEXT, package_sha256 TEXT, root TEXT, "
        "lease_owner TEXT, operator TEXT, error TEXT, detail_json TEXT, "
        "created_at TEXT, updated_at TEXT)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS firmware_policy_leases ("
        "line TEXT NOT NULL, owner_id TEXT NOT NULL, policy_key TEXT NOT NULL, "
        "mode TEXT, test_code TEXT, wo_no TEXT, prepare_id TEXT, "
        "target_json TEXT, acquired_at TEXT, heartbeat_at TEXT, expires_at TEXT, "
        "ttl_seconds INTEGER, PRIMARY KEY(line, owner_id))")
    con.execute(
        "CREATE TABLE IF NOT EXISTS firmware_prepare_jobs ("
        "job_id TEXT PRIMARY KEY, line TEXT, mode TEXT, target_json TEXT, "
        "policy_key TEXT, stage TEXT, status TEXT, percent INTEGER, "
        "bytes_done INTEGER, bytes_total INTEGER, error_code TEXT, "
        "error_message TEXT, test_code TEXT, wo_no TEXT, prepare_id TEXT, "
        "files INTEGER DEFAULT 0, lease_owner TEXT DEFAULT '', "
        "created_at TEXT, updated_at TEXT, heartbeat_at TEXT)")
    job_cols = {r[1] for r in con.execute(
        "PRAGMA table_info(firmware_prepare_jobs)")}
    if "files" not in job_cols:
        con.execute("ALTER TABLE firmware_prepare_jobs ADD COLUMN files INTEGER DEFAULT 0")
    if "lease_owner" not in job_cols:
        con.execute("ALTER TABLE firmware_prepare_jobs ADD COLUMN lease_owner TEXT DEFAULT ''")


def _row_dict(row: sqlite3.Row) -> dict:
    data = dict(row)
    for key in ("target_json", "detail_json"):
        if key in data:
            try:
                data[key[:-5]] = json.loads(data.get(key) or "{}")
            except Exception:
                data[key[:-5]] = {}
    return data


def _active_tasks(line: str) -> list[str]:
    con = _db()
    try:
        _ensure_tables(con)
        rows = con.execute(
            "SELECT test_id,test_type,product_model,status FROM web_test_records "
            "WHERE status IN ('running','pending','pausing','paused')"
        ).fetchall()
    except Exception:
        rows = []
    finally:
        con.close()
    found: list[str] = []
    target = str(line or "").upper()
    for row in rows:
        tt = str(row["test_type"] or "").lower()
        model = str(row["product_model"] or "").upper()
        if target in model or tt.startswith(target.lower() + "_"):
            found.append(f"{row['test_id']}({row['status']})")
    # 接口循环任务可能只在内存 manager 里，仍按线拒绝。
    try:
        from .interface_loop import get_interface_loop_manager
        for task in get_interface_loop_manager().list():
            if str(task.get("status")) not in ("running", "pausing", "paused"):
                continue
            if target.lower() in str(task.get("test_type") or "").lower():
                found.append(f"interface_loop:{task.get('id')}"
                             f"({task.get('status')})")
    except Exception:
        pass
    # 生产循环任务在 station_task_runs，按 line 字段拒绝。
    try:
        from .production.station_loop import get_station_task_manager
        for task in get_station_task_manager().list():
            if str(task.get("status")) not in (
                    "running", "pausing", "paused", "interrupted"):
                continue
            if str(task.get("line") or "").upper() == target:
                found.append(f"production_loop:{task.get('id')}"
                             f"({task.get('status')})")
    except Exception:
        pass
    return found


def tftp_idle_seconds() -> int:
    """TFTP 空闲判定阈值：env > firmware_config.auto_provision > 30s。"""
    raw_value = os.environ.get("FW_TFTP_IDLE_SECONDS", "").strip()
    if not raw_value:
        try:
            raw = json.loads(fm.config_path().read_text(encoding="utf-8"))
            raw_value = str(
                ((raw.get("auto_provision") or {}).get("tftp_idle_seconds"))
                or "").strip()
        except Exception:
            raw_value = ""
    try:
        return max(1, int(raw_value or DEFAULT_TFTP_IDLE_SECONDS))
    except (TypeError, ValueError):
        return DEFAULT_TFTP_IDLE_SECONDS


def _tftp_busy_reason(line: str = "") -> str:
    """TFTP/接口循环是否忙；无法判断时返回原因（调用方 fail-closed）。

    - TFTP 正在传输，或最近 N 秒刚完成传输；
    - 接口循环/生产循环处于 waiting_flash；
    - 读取任一方状态失败也视为忙。
    """
    idle = tftp_idle_seconds()
    now = time.time()
    try:
        from .production.tftp_server import get_tftp_server
        status = get_tftp_server().status() or {}
    except Exception as e:
        return f"无法读取 TFTP 状态（{e}）"
    transfers = status.get("transfers") or []
    if transfers:
        names = ", ".join(str(t.get("file") or "") for t in transfers[:3])
        return f"TFTP 正在传输：{names}".strip("：")
    last = status.get("transfer") or {}
    if isinstance(last, dict) and last:
        if last.get("active"):
            return f"TFTP 正在传输：{last.get('file') or ''}".strip("：")
        stamp = last.get("finished") or last.get("started")
        try:
            age = now - float(stamp)
        except (TypeError, ValueError):
            age = None
        if age is not None and age <= idle:
            return f"最近 {int(age)} 秒有 TFTP 传输（阈值 {idle}s）"
        if age is None and last.get("file"):
            return "TFTP 状态缺少时间戳，无法确认空闲"

    try:
        from .interface_loop import get_interface_loop_manager
        for task in get_interface_loop_manager().list():
            if str(task.get("status")) not in (
                    "running", "pausing", "paused"):
                continue
            if str(task.get("current_step") or "") == "waiting_flash":
                return f"接口循环 {task.get('id')} 正在等待刷机"
    except Exception as e:
        return f"无法读取接口循环状态（{e}）"

    try:
        from .production.station_loop import get_station_task_manager
        for task in get_station_task_manager().list():
            if str(task.get("status")) not in (
                    "running", "pausing", "paused", "interrupted"):
                continue
            if str(task.get("current_step") or "") == "waiting_flash":
                return f"生产循环 {task.get('id')} 正在等待刷机"
    except Exception as e:
        return f"无法读取生产循环状态（{e}）"
    return ""


def _infer_line(value) -> str:
    text = str(value or "").upper()
    if "SM13" in text:
        return "SM13"
    if "SE13" in text or "X2" in text:
        return "SE13"
    return ""


def _parse_order_line(order: dict, firmware: dict, target: dict) -> str:
    candidates = [
        order.get("line"), order.get("product_line"),
        order.get("product_model"), order.get("product"),
        (order.get("test_options") or {}).get("product_model")
        if isinstance(order.get("test_options"), dict) else "",
        firmware.get("line"), target.get("line"),
    ]
    line = ""
    for value in candidates:
        line = _infer_line(value)
        if line:
            break
    if not line:
        raise PrepareError("fw_line_unknown",
                           "工单无法确定产品线（需要 product_model 或 target.line）",
                           status_code=400)
    target_line = _infer_line(target.get("line")) if target.get("line") else ""
    if target_line and target_line != line:
        raise PrepareError(
            "fw_line_mismatch",
            f"target.line={target_line} 与工单产品线 {line} 不一致",
            status_code=400)
    return line


def _normalize_target(target: dict, line: str) -> tuple[dict, str]:
    if not isinstance(target, dict):
        raise PrepareError("fw_target_invalid", "target 必须是对象",
                           status_code=400)
    sha = str(target.get("package_sha256")
              or target.get("sha256") or "").strip().lower()
    if sha and not _SHA_RE.fullmatch(sha):
        raise PrepareError("fw_sha_invalid",
                           "package_sha256 必须是 64 位十六进制",
                           status_code=400)
    release = str(target.get("release_version") or "").strip()
    keys = ("sdk", "libsophon", "uboot", "kernel")
    manifest = {k: str(target.get(k) or "").strip() for k in keys}
    present = [k for k in keys if manifest[k]]
    if present and len(present) != len(keys):
        raise PrepareError(
            "fw_manifest_incomplete",
            "manifest 匹配必须同时提供 sdk+libsophon+uboot+kernel",
            status_code=400)
    if not sha and not release and not present:
        raise PrepareError(
            "fw_target_incomplete",
            "target 需要 package_sha256 / release_version / 完整 manifest 之一",
            status_code=400)
    normalized = {"line": line}
    if sha:
        normalized["package_sha256"] = sha
    if release:
        normalized["release_version"] = release
    if present:
        normalized.update(manifest)
    return normalized, json.dumps(normalized, sort_keys=True, ensure_ascii=False)


def _policy_key(mode: str, target_json: str) -> str:
    blob = f"{mode}|{target_json}".encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _acquire_lease(con: sqlite3.Connection, line: str, mode: str,
                   policy_key: str, target_json: str, owner_id: str,
                   prepare_id: str, test_code: str, wo_no: str) -> None:
    now_dt = datetime.now()
    now = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    expires = (now_dt + timedelta(seconds=PREPARE_TTL)).strftime(
        "%Y-%m-%d %H:%M:%S")
    con.commit()
    con.isolation_level = None
    con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            "DELETE FROM firmware_policy_leases WHERE line=? AND expires_at<=?",
            (line, now))
        rows = con.execute(
            "SELECT * FROM firmware_policy_leases WHERE line=?", (line,)
        ).fetchall()
        conflict = next(
            (r for r in rows if str(r["policy_key"]) != policy_key), None)
        if conflict:
            con.rollback()
            raise PrepareError(
                "fw_policy_conflict",
                f"{line} 已有固件策略 {conflict['mode']} 正在使用（"
                f"{conflict['test_code'] or conflict['owner_id']}），请等其结束",
                status_code=409,
                owner_id=conflict["owner_id"],
                mode=conflict["mode"],
                test_code=conflict["test_code"])
        con.execute(
            "INSERT INTO firmware_policy_leases(line,owner_id,policy_key,mode,"
            "test_code,wo_no,prepare_id,target_json,acquired_at,heartbeat_at,"
            "expires_at,ttl_seconds) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(line,owner_id) DO UPDATE SET policy_key=excluded.policy_key,"
            "mode=excluded.mode,test_code=excluded.test_code,wo_no=excluded.wo_no,"
            "prepare_id=excluded.prepare_id,target_json=excluded.target_json,"
            "heartbeat_at=excluded.heartbeat_at,expires_at=excluded.expires_at,"
            "ttl_seconds=excluded.ttl_seconds",
            (line, owner_id, policy_key, mode, test_code, wo_no, prepare_id,
             target_json, now, now, expires, PREPARE_TTL))
        con.commit()
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        raise


def _release_lease(line: str, owner_id: str) -> int:
    con = _db()
    try:
        _ensure_tables(con)
        cur = con.execute(
            "DELETE FROM firmware_policy_leases WHERE line=? AND owner_id=?",
            (line, owner_id))
        con.commit()
        return max(0, int(cur.rowcount or 0))
    finally:
        con.close()


def _insert_prepare(con: sqlite3.Connection, **fields) -> None:
    con.execute(
        "INSERT INTO firmware_prepare(prepare_id,test_code,wo_no,line,mode,"
        "policy_source,target_json,policy_key,status,package_version,"
        "package_sha256,root,lease_owner,operator,error,detail_json,created_at,"
        "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (fields["prepare_id"], fields.get("test_code", ""),
         fields.get("wo_no", ""), fields["line"], fields["mode"],
         fields.get("policy_source", ""), fields.get("target_json", "{}"),
         fields.get("policy_key", ""), "running", "", "", "",
         fields.get("lease_owner", ""), fields.get("operator", ""), "", "{}",
         _now(), _now()))
    con.commit()


def _finish_prepare(prepare_id: str, status: str, *, package_version="",
                    package_sha256="", root="", error="", detail=None) -> None:
    con = _db()
    try:
        _ensure_tables(con)
        con.execute(
            "UPDATE firmware_prepare SET status=?,package_version=?,"
            "package_sha256=?,root=?,error=?,detail_json=?,updated_at=? "
            "WHERE prepare_id=?",
            (status, package_version, package_sha256, root, error,
             json.dumps(detail or {}, ensure_ascii=False), _now(), prepare_id))
        con.commit()
    finally:
        con.close()


def _prepare_record(prepare_id: str) -> dict:
    con = _db()
    try:
        _ensure_tables(con)
        row = con.execute(
            "SELECT * FROM firmware_prepare WHERE prepare_id=?",
            (prepare_id,)).fetchone()
    finally:
        con.close()
    if not row:
        raise PrepareError("fw_prepare_not_found", "prepare 记录不存在",
                           status_code=404)
    data = _row_dict(row)
    data.pop("target_json", None)
    data.pop("detail_json", None)
    data["package"] = {
        "version": data.get("package_version") or "",
        "sha256": data.get("package_sha256") or "",
    }
    return data


def _order_of(test_code: str, wo_no: str, order: Optional[dict]) -> dict:
    if isinstance(order, dict):
        return order
    try:
        data = idh_service.fetch_work_order(wo_no, test_code)
    except ValueError as e:
        raise PrepareError("fw_order_not_found", str(e) or "产测码/工单不存在",
                           status_code=404)
    except RuntimeError as e:
        msg = str(e) or "拉取工单失败"
        not_found = any(k in msg for k in
                        ("不存在", "未找到", "not found", "NOT_FOUND"))
        raise PrepareError("fw_order_not_found" if not_found
                           else "fw_order_fetch_failed", msg,
                           status_code=404 if not_found else 502)
    except Exception as e:
        raise PrepareError("fw_order_fetch_failed",
                           f"拉取工单失败: {e}", status_code=502)
    if not isinstance(data, dict) or not data:
        raise PrepareError("fw_order_not_found", "工单为空", status_code=404)
    return data


def _default_flash_target(line: str) -> tuple[dict, str, dict]:
    cfg = fm.line_config(line)
    version = str(cfg.get("version") or "").strip()
    if not version:
        raise PrepareError(
            "fw_default_target_missing",
            f"{line} 默认 flash 但没有绑定版本", status_code=400)
    item = next((i for i in fm.pool_items(line) if i.get("version") == version),
                None)
    if not item:
        raise PrepareError("fw_package_not_found",
                           f"固件池里没有默认版本 {version}", status_code=404)
    if item.get("identity") != "ok" or not item.get("eligible_auto"):
        safe = {k: v for k, v in item.items() if k != "path"}
        raise PrepareError(
            "fw_package_not_ready",
            f"默认版本 {version} 未通过自动匹配校验", status_code=409,
            candidates=[safe])
    target = {"line": line, "package_sha256": item.get("sha256") or "",
              "release_version": item.get("release_version") or ""}
    return target, json.dumps(target, sort_keys=True, ensure_ascii=False), item


def _resolve_flash(line: str, target: dict, allow_attested: bool,
                   operator: str, reason: str) -> dict:
    try:
        res = fm.resolve_pool_package(
            line,
            package_sha256=str(target.get("package_sha256") or ""),
            release_version=str(target.get("release_version") or ""),
            manifest={k: target[k] for k in
                      ("sdk", "libsophon", "uboot", "kernel") if k in target}
            or None,
            allow_attested=allow_attested, operator=operator, reason=reason)
    except ValueError as e:
        raise PrepareError("fw_resolve_invalid", str(e), status_code=400)
    status = res.get("status")
    if status == "not_found":
        raise PrepareError("fw_package_not_found", "没有匹配的固件包",
                           status_code=404,
                           candidates=res.get("candidates") or [])
    if status == "not_ready":
        raise PrepareError("fw_package_not_ready",
                           res.get("reason") or "固件包尚未就绪",
                           status_code=409,
                           candidates=res.get("candidates") or [])
    if status == "ambiguous":
        raise PrepareError("fw_package_ambiguous",
                           "匹配到多个固件包，请用 sha256/release_version 指定",
                           status_code=409,
                           candidates=res.get("candidates") or [])
    return res


def _rollback_applied(line: str, applied_result: dict) -> None:
    root = fm.firmware_root(line)
    applied = fm.read_applied(line)
    files = applied.get("files_list") or []
    for rel in files:
        p = (root / str(rel)).resolve()
        try:
            p.relative_to(root.resolve())
        except ValueError:
            continue
        try:
            if p.is_file():
                p.unlink()
        except OSError:
            pass
    trash = Path(str(applied_result.get("trash") or ""))
    if trash.is_dir():
        for p in trash.iterdir():
            try:
                if p.is_file():
                    shutil.move(str(p), str(root / p.name))
            except Exception:
                pass
    try:
        applied_path = root / fm.APPLIED_NAME
        if applied_path.exists():
            applied_path.unlink()
    except OSError:
        pass


def prepare(test_code: str = "", wo_no: str = "", operator: str = "",
            allow_attested: bool = False, reason: str = "",
            order: Optional[dict] = None, progress=None,
            enforce_auto_gate: bool = False,
            owner_id: str = "") -> dict:
    """同步准备一条产线的 TFTP 根；成功返回 prepared_*，失败抛 PrepareError。"""
    _notify(progress, "checking")
    code = str(test_code or "").strip().upper()
    wo = str(wo_no or "").strip()
    if not code and not wo and order is None:
        raise PrepareError("fw_test_code_required", "test_code/wo_no 至少给一个",
                           status_code=400)
    order = _order_of(code, wo, order)
    code = code or str(order.get("test_code") or "").strip().upper()
    wo = wo or str(order.get("wo_no") or "").strip()
    firmware = order.get("firmware") or {}
    if not isinstance(firmware, dict):
        raise PrepareError("fw_invalid", "工单 firmware 块必须是对象",
                           status_code=400)
    target = firmware.get("target") or {}
    if target and not isinstance(target, dict):
        raise PrepareError("fw_target_invalid", "firmware.target 必须是对象",
                           status_code=400)
    mode = str(firmware.get("mode") or "").strip().lower()
    if mode and mode not in ("flash", "no_flash"):
        raise PrepareError("fw_mode_invalid",
                           "firmware.mode 只能是 flash / no_flash",
                           status_code=400)
    if not mode and target:
        raise PrepareError("fw_mode_required",
                           "firmware.mode 为空时不能带 target", status_code=400)
    if mode == "no_flash" and target:
        raise PrepareError("fw_target_not_allowed",
                           "mode=no_flash 不能带 target", status_code=400)
    line = _parse_order_line(order, firmware, target)
    if enforce_auto_gate and not fm.auto_provision_enabled(line):
        raise PrepareError(
            "fw_auto_provision_disabled",
            f"{line} 未启用固件自动准备", status_code=409)
    policy_source = "order"
    default_item = None
    if not mode:
        cfg = fm.line_config(line)
        mode = "flash" if cfg.get("flash_enabled") else "no_flash"
        policy_source = "line_default"
        if mode == "flash":
            target, target_json, default_item = _default_flash_target(line)
        else:
            target_json = "{}"
    elif mode == "flash":
        if not target:
            raise PrepareError("fw_target_required",
                               "mode=flash 必须提供 target", status_code=400)
        target, target_json = _normalize_target(target, line)
    else:
        target_json = "{}"

    if mode == "flash" and default_item is None:
        if not target.get("package_sha256") and not target.get("release_version") \
                and not all(k in target for k in
                            ("sdk", "libsophon", "uboot", "kernel")):
            raise PrepareError("fw_target_incomplete",
                               "target 解析结果为空", status_code=400)

    busy = _active_tasks(line)
    if busy:
        raise PrepareError(
            "fw_line_busy",
            f"{line} 有运行中/待执行任务，不能准备固件：{', '.join(busy[:3])}",
            status_code=409, tasks=busy)
    try:
        tftp_busy = _tftp_busy_reason(line)
    except Exception as e:
        raise PrepareError(
            "fw_tftp_busy",
            f"{line} 无法确认 TFTP 空闲，按安全策略拒绝准备：{e}",
            status_code=409, reason=str(e),
            idle_seconds=tftp_idle_seconds())
    if tftp_busy:
        raise PrepareError(
            "fw_tftp_busy",
            f"{line} 的 TFTP 仍在使用，暂不能准备固件：{tftp_busy}",
            status_code=409, reason=tftp_busy,
            idle_seconds=tftp_idle_seconds())

    policy_key = _policy_key(mode, target_json)
    prepare_id = uuid.uuid4().hex
    owner_id = str(owner_id or f"prepare:{prepare_id}")
    con = _db()
    try:
        _ensure_tables(con)
        _acquire_lease(con, line, mode, policy_key, target_json, owner_id,
                       prepare_id, code, wo)
        _insert_prepare(con, prepare_id=prepare_id, test_code=code, wo_no=wo,
                        line=line, mode=mode, policy_source=policy_source,
                        target_json=target_json, policy_key=policy_key,
                        lease_owner=owner_id, operator=operator)
    finally:
        con.close()

    package_version = ""
    package_sha = ""
    detail: dict = {}
    audit_source = f"prepare:{code}" + (f";wo:{wo}" if wo else "")
    try:
        if mode == "no_flash":
            _notify(progress, "cleaning")
            cleaned = fm.clean_applied_files(
                line, operator=operator, source=audit_source)
            detail = {"clean": cleaned}
            if not cleaned.get("ok"):
                raise PrepareError(
                    "fw_root_not_clean",
                    "TFTP 根有清单外文件，未自动删除："
                    + ", ".join((cleaned.get("extras")
                                 or cleaned.get("leftovers") or [])[:5]),
                    status_code=409, detail=cleaned)
            status = "prepared_no_flash"
        else:
            if default_item is not None:
                item = default_item
                res_item = {"item": item, "selector": "line_default"}
            else:
                attested_cands = []
                for cand in _target_items(line, target):
                    if str(cand.get("identity") or "") != "attested":
                        continue
                    backing = _attestation(cand)
                    if not backing:
                        raise PrepareError(
                            "package_not_attested",
                            "该固件包未背书，请先在固件页确认",
                            status_code=400,
                            package=str(cand.get("filename") or ""))
                    attested_cands.append((cand, backing))
                    allow_attested = True
                    reason = reason or backing["reason"]
                    operator = operator or backing["by"]
                if (len(attested_cands) == 1
                        and not str(target.get("package_sha256") or "")):
                    target["package_sha256"] = str(
                        attested_cands[0][0].get("sha256") or "")
                _notify(progress, "locating")
                res_item = _resolve_flash(line, target, allow_attested,
                                          operator, reason)
                item = res_item.get("item") or {}
            _notify(progress, "verifying")
            package_version = str(item.get("filename")
                                  or item.get("version") or "")
            package_sha = str(item.get("sha256") or "")
            if not fm.valid_version(package_version):
                raise PrepareError("fw_package_invalid",
                                   f"包名非法: {package_version!r}",
                                   status_code=409)
            applied_now = fm.read_applied(line)
            root_now = fm.root_state(line)
            if (package_sha
                    and str(applied_now.get("tarball_sha256") or "") == package_sha
                    and int(root_now.get("package_files") or 0) > 0):
                _notify(progress, "finalizing")
                status = "prepared_flash"
                detail = {"apply": {"version": package_version,
                                    "sha256": package_sha,
                                    "root": str(fm.firmware_root(line)),
                                    "root_state": root_now,
                                    "skipped": "already_applied"},
                          "resolve": res_item}
                _notify(progress, "done")
                _finish_prepare(prepare_id, status,
                                package_version=package_version,
                                package_sha256=package_sha,
                                root=str(fm.firmware_root(line)),
                                detail=detail)
                fm.add_log(line, package_version, "firmware_prepare",
                           "success", operator=operator,
                           source=audit_source, error="already_applied")
                return _prepare_record(prepare_id)
            need = int(float(item.get("bytes") or 0) * fm.APPLY_DISK_FACTOR)
            root = fm.firmware_root(line)
            probe = root if root.exists() else root.parent
            probe.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(str(probe)).free
            if need and free < need:
                raise PrepareError(
                    "fw_disk_low",
                    f"磁盘余量不足：需要 {need} 字节，剩余 {free}",
                    status_code=409)
            applied = fm.apply_version(
                line, package_version,
                allow_unverified=bool(allow_attested),
                reason=reason, operator=operator,
                source=audit_source, enforce_config=False,
                progress_cb=(lambda done, total: _notify(
                    progress, "extracting", done, total)))
            applied_meta = fm.read_applied(line)
            root_state = fm.root_state(line)
            if (str(applied_meta.get("version") or "") != package_version
                    or int(root_state.get("package_files") or 0) <= 0
                    or not (applied_meta.get("files_list") or [])):
                _rollback_applied(line, applied)
                raise PrepareError(
                    "fw_apply_verify_failed",
                    "apply 后校验失败（.applied_version/package_files）",
                    status_code=409)
            detail = {"apply": {"version": package_version,
                                "sha256": package_sha,
                                "root": str(root),
                                "root_state": root_state},
                      "resolve": res_item}
            _notify(progress, "finalizing")
            status = "prepared_flash"
        _notify(progress, "done")
        _finish_prepare(prepare_id, status, package_version=package_version,
                        package_sha256=package_sha,
                        root=str(fm.firmware_root(line)), detail=detail)
        fm.add_log(line, package_version or mode, "firmware_prepare",
                   "success", operator=operator,
                   source=audit_source, error="")
        return _prepare_record(prepare_id)
    except PrepareError as e:
        _finish_prepare(prepare_id, "failed", package_version=package_version,
                        package_sha256=package_sha, error=e.message,
                        detail=e.detail)
        fm.add_log(line, package_version or mode, "firmware_prepare", "failed",
                   operator=operator, source=audit_source,
                   error=f"{e.code}: {e.message}"[:500])
        _release_lease(line, owner_id)
        raise
    except Exception as e:
        _finish_prepare(prepare_id, "failed", package_version=package_version,
                        package_sha256=package_sha, error=str(e),
                        detail=detail)
        fm.add_log(line, package_version or mode, "firmware_prepare", "failed",
                   operator=operator, source=audit_source,
                   error=str(e)[:500])
        _release_lease(line, owner_id)
        raise PrepareError("fw_prepare_failed", f"固件准备失败: {e}",
                           status_code=409)


def get(prepare_id: str) -> dict:
    return _prepare_record(str(prepare_id or ""))


def release(prepare_id: str) -> dict:
    """释放该 prepare 持有的产线策略 lease；幂等，可重复调用。"""
    rec = _prepare_record(str(prepare_id or ""))
    line = str(rec.get("line") or "")
    owner_id = str(rec.get("lease_owner") or f"prepare:{rec['prepare_id']}")
    released = _release_lease(line, owner_id)
    try:
        con = _db()
        try:
            _ensure_tables(con)
            detail = rec.get("detail") if isinstance(rec.get("detail"), dict) else {}
            detail["release"] = {"released": released, "at": _now(),
                                 "owner_id": owner_id}
            con.execute(
                "UPDATE firmware_prepare SET detail_json=?, updated_at=? "
                "WHERE prepare_id=?",
                (json.dumps(detail, ensure_ascii=False), _now(),
                 rec["prepare_id"]))
            con.commit()
        finally:
            con.close()
    except Exception:
        pass
    return {"prepare_id": rec["prepare_id"], "line": line,
            "owner_id": owner_id, "released": released,
            "status": rec.get("status") or ""}


# ---------------------------------------------------------------------------
# P1-1 job API：POST /firmware/prepare 返回 job_id，GET /firmware/jobs/{id}
# ---------------------------------------------------------------------------
_JOB_RECOVERED = False
_PROCESS_START = time.time()
_JOB_ERROR_MAP = {
    "fw_package_not_found": "package_not_found",
    "fw_disk_low": "disk_full",
    "fw_tftp_busy": "tftp_busy",
    "fw_root_not_clean": "extra_files",
    "package_not_attested": "package_not_attested",
    "fw_package_not_ready": "identity_failed",
    "fw_package_invalid": "identity_failed",
    "fw_apply_verify_failed": "identity_failed",
    "fw_policy_conflict": "policy_conflict",
}


def _recover_interrupted_jobs() -> None:
    global _JOB_RECOVERED
    if _JOB_RECOVERED:
        return
    _JOB_RECOVERED = True
    stale = []
    con = _db()
    try:
        _ensure_tables(con)
        cutoff = datetime.fromtimestamp(_PROCESS_START).strftime(
            "%Y-%m-%d %H:%M:%S")
        stale = con.execute(
            "SELECT job_id,line,lease_owner FROM firmware_prepare_jobs "
            "WHERE status='running' AND heartbeat_at < ?", (cutoff,)).fetchall()
        con.execute(
            "UPDATE firmware_prepare_jobs SET status='interrupted',"
            " stage='failed', error_code='interrupted',"
            " error_message='平台重启，准备任务已中断', updated_at=?"
            " WHERE status='running' AND heartbeat_at < ?",
            (_now(), cutoff))
        con.commit()
    finally:
        con.close()
    for row in stale:
        if row["lease_owner"]:
            _release_lease(str(row["line"] or ""), str(row["lease_owner"]))
    try:
        for line in fm.PRODUCT_LINES:
            root = fm.firmware_root(line)
            if not root.is_dir():
                continue
            for p in root.iterdir():
                if p.is_dir() and p.name.startswith(".staging-"):
                    shutil.rmtree(p, ignore_errors=True)
    except Exception:
        pass


def _job_dict(row: sqlite3.Row) -> dict:
    data = dict(row)
    try:
        data["target"] = json.loads(data.pop("target_json") or "{}")
    except Exception:
        data["target"] = {}
        data.pop("target_json", None)
    return data


def _job_by_id(job_id: str) -> dict:
    con = _db()
    try:
        _ensure_tables(con)
        row = con.execute(
            "SELECT * FROM firmware_prepare_jobs WHERE job_id=?",
            (str(job_id or ""),)).fetchone()
    finally:
        con.close()
    if not row:
        raise PrepareError("job_not_found", "固件准备任务不存在",
                           status_code=404)
    return _job_dict(row)


def _job_update(job_id: str, **fields) -> None:
    allowed = {"stage", "status", "percent", "bytes_done", "bytes_total",
               "error_code", "error_message", "prepare_id", "heartbeat_at",
               "files"}
    keys = [k for k in fields if k in allowed]
    if not keys:
        return
    vals = [fields[k] for k in keys]
    con = _db()
    try:
        _ensure_tables(con)
        sets = ", ".join(f"{k}=?" for k in keys)
        con.execute(
            f"UPDATE firmware_prepare_jobs SET {sets}, updated_at=? "
            f"WHERE job_id=?", (*vals, _now(), str(job_id)))
        con.commit()
    finally:
        con.close()


def _job_plan(order: dict) -> dict:
    """轻量解析 job 的 line/mode/target/policy，不执行 prepare。"""
    code = str(order.get("test_code") or "").strip().upper()
    wo = str(order.get("wo_no") or "").strip()
    firmware = order.get("firmware") or {}
    if not isinstance(firmware, dict):
        raise PrepareError("fw_invalid", "工单 firmware 块必须是对象",
                           status_code=400)
    target = firmware.get("target") or {}
    if target and not isinstance(target, dict):
        raise PrepareError("fw_target_invalid", "firmware.target 必须是对象",
                           status_code=400)
    mode = str(firmware.get("mode") or "").strip().lower()
    if mode and mode not in ("flash", "no_flash"):
        raise PrepareError("fw_mode_invalid", "firmware.mode 只能是 flash / no_flash",
                           status_code=400)
    if not mode and target:
        raise PrepareError("fw_mode_required", "firmware.mode 为空时不能带 target",
                           status_code=400)
    if mode == "no_flash" and target:
        raise PrepareError("fw_target_not_allowed", "mode=no_flash 不能带 target",
                           status_code=400)
    line = _parse_order_line(order, firmware, target)
    if not mode:
        cfg = fm.line_config(line)
        mode = "flash" if cfg.get("flash_enabled") else "no_flash"
        if mode == "flash":
            target, target_json, _ = _default_flash_target(line)
        else:
            target_json = "{}"
    elif mode == "flash":
        if not target:
            raise PrepareError("fw_target_required", "mode=flash 必须提供 target",
                               status_code=400)
        target, target_json = _normalize_target(target, line)
    else:
        target_json = "{}"
    return {"test_code": code, "wo_no": wo, "line": line, "mode": mode,
            "target": target, "target_json": target_json,
            "policy_key": _policy_key(mode, target_json)}


def _any_lease(line: str) -> Optional[str]:
    con = _db()
    try:
        _ensure_tables(con)
        now = _now()
        con.execute("DELETE FROM firmware_policy_leases WHERE line=? "
                    "AND expires_at<=?", (line, now))
        row = con.execute(
            "SELECT owner_id FROM firmware_policy_leases WHERE line=? LIMIT 1",
            (line,)).fetchone()
        con.commit()
    finally:
        con.close()
    return str(row["owner_id"]) if row else None


def _lease_conflict(line: str, policy_key: str) -> Optional[str]:
    con = _db()
    try:
        _ensure_tables(con)
        now = _now()
        con.execute("DELETE FROM firmware_policy_leases WHERE line=? "
                    "AND expires_at<=?", (line, now))
        rows = con.execute(
            "SELECT * FROM firmware_policy_leases WHERE line=?", (line,)
        ).fetchall()
        con.commit()
    finally:
        con.close()
    for row in rows:
        if str(row["policy_key"]) != policy_key:
            return str(row["owner_id"])
    return None


def _heartbeat_lease(line: str, owner_id: str, ttl: int = PREPARE_TTL) -> None:
    if not line or not owner_id:
        return
    now_dt = datetime.now()
    now = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    expires = (now_dt + timedelta(seconds=ttl)).strftime("%Y-%m-%d %H:%M:%S")
    con = _db()
    try:
        _ensure_tables(con)
        con.execute(
            "UPDATE firmware_policy_leases SET heartbeat_at=?, expires_at=?,"
            " ttl_seconds=? WHERE line=? AND owner_id=?",
            (now, expires, ttl, line, owner_id))
        con.commit()
    finally:
        con.close()


def _job_ready(plan: dict) -> bool:
    line = plan["line"]
    if plan["mode"] == "no_flash":
        return int(fm.root_state(line).get("package_files") or 0) == 0
    sha = str((plan.get("target") or {}).get("package_sha256") or "")
    if not sha:
        return False
    applied = fm.read_applied(line)
    files = applied.get("files_list") or applied.get("applied_files") or []
    root = fm.root_state(line)
    return (str(applied.get("tarball_sha256") or "") == sha
            and bool(files)
            and int(root.get("package_files") or 0) > 0)


def _run_job(job_id: str, plan: dict, order: dict, operator: str,
             allow_attested: bool, reason: str, owner_id: str) -> None:
    last_lease = {"at": 0.0}

    def progress(stage: str, done: int = 0, total: int = 0) -> None:
        cur = _job_by_id(job_id)
        if cur.get("status") == "cancelled":
            raise PrepareError("cancelled", "固件准备已取消", status_code=409)
        if total:
            pct = int(done * 100 / total)
        elif stage in ("finalizing", "done"):
            pct = 100
        else:
            pct = int(cur.get("percent") or 0)
        fields = {"stage": stage, "status": "running", "percent": pct,
                  "heartbeat_at": _now()}
        if total:
            fields["bytes_done"] = done
            fields["bytes_total"] = total
        _job_update(job_id, **fields)
        now = time.time()
        if now - last_lease["at"] >= 1.0:
            _heartbeat_lease(plan["line"], owner_id)
            last_lease["at"] = now

    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(5.0):
            try:
                _job_update(job_id, heartbeat_at=_now())
                _heartbeat_lease(plan["line"], owner_id)
            except Exception:
                pass

    threading.Thread(target=beat, daemon=True,
                     name=f"fw-job-hb-{job_id[:8]}").start()

    try:
        rec = prepare(plan["test_code"], plan["wo_no"], operator=operator,
                      allow_attested=allow_attested, reason=reason,
                      order=order, progress=progress, owner_id=owner_id)
        try:
            detail = rec.get("detail") or {}
            files_n = int((detail.get("apply") or {})
                          .get("root_state", {}).get("files")
                          or (detail.get("clean") or {})
                          .get("after", {}).get("files") or 0)
        except Exception:
            files_n = 0
        _job_update(job_id, stage="done", status="done", percent=100,
                    prepare_id=rec.get("prepare_id") or "",
                    files=files_n, heartbeat_at=_now())
    except PrepareError as e:
        if e.code == "cancelled":
            _job_update(job_id, stage="cancelled", status="cancelled",
                        error_code="cancelled", error_message=e.message,
                        heartbeat_at=_now())
            _release_lease(plan["line"], owner_id)
            return
        code = _JOB_ERROR_MAP.get(e.code, e.code or "prepare_failed")
        _job_update(job_id, stage="failed", status="failed",
                    error_code=code, error_message=e.message,
                    heartbeat_at=_now())
        _release_lease(plan["line"], owner_id)
    except Exception as e:
        _job_update(job_id, stage="failed", status="failed",
                    error_code="prepare_failed", error_message=str(e)[:500],
                    heartbeat_at=_now())
        _release_lease(plan["line"], owner_id)
    finally:
        stop.set()


def start_job(test_code: str = "", wo_no: str = "", operator: str = "",
              allow_attested: bool = False, reason: str = "",
              order: Optional[dict] = None) -> dict:
    """创建/复用 job，异步执行 prepare；HTTP 层返回 job_id。"""
    _recover_interrupted_jobs()
    code = str(test_code or "").strip().upper()
    wo = str(wo_no or "").strip()
    if not code and not wo and order is None:
        raise PrepareError("fw_test_code_required", "test_code/wo_no 至少给一个",
                           status_code=400)
    order = _order_of(code, wo, order)
    fw = order.get("firmware")
    if not isinstance(fw, dict) or not str(fw.get("mode") or "").strip():
        raise PrepareError("firmware_policy_missing",
                           "工单未配置固件策略", status_code=400)
    plan = _job_plan(order)
    code = code or plan["test_code"]
    wo = wo or plan["wo_no"]
    if not fm.auto_provision_enabled(plan["line"]):
        raise PrepareError(
            "fw_auto_provision_disabled",
            f"{plan['line']} 未启用固件自动准备", status_code=409)
    if plan["mode"] == "no_flash":
        root_now = fm.root_state(plan["line"])
        if int(root_now.get("package_files") or 0) == 0:
            return {"job_id": "", "ready": True, "status": "done",
                    "stage": "done", "percent": 100, "bytes_done": 0,
                    "bytes_total": 0, "line": plan["line"],
                    "mode": "no_flash", "target": plan["target"],
                    "test_code": code, "wo_no": wo,
                    "error_code": "", "error_message": "",
                    "prepare_id": "", "skipped": True}
    if plan["mode"] == "flash":
        for pkg in _target_items(plan["line"], plan.get("target") or {}):
            if str(pkg.get("identity") or "") == "attested" and not _attestation(pkg):
                raise PrepareError(
                    "package_not_attested",
                    "该固件包未背书，请先在固件页确认",
                    status_code=400, package=str(pkg.get("filename") or ""))
    busy = _active_tasks(plan["line"])
    if busy:
        raise PrepareError("fw_line_busy",
                           f"{plan['line']} 有运行中/待执行任务：{', '.join(busy[:3])}",
                           status_code=409, tasks=busy)
    tftp_busy = _tftp_busy_reason(plan["line"])
    if tftp_busy:
        raise PrepareError("fw_tftp_busy",
                           f"{plan['line']} 的 TFTP 仍在使用：{tftp_busy}",
                           status_code=409, reason=tftp_busy)
    if plan["mode"] == "no_flash":
        leased = _any_lease(plan["line"])
        if leased:
            raise PrepareError("fw_line_busy",
                               f"{plan['line']} 仍有 lease 占用：{leased}",
                               status_code=409, owner_id=leased)
    if _job_ready(plan):
        return {"job_id": "", "ready": True, "status": "done",
                "stage": "done", "percent": 100, "bytes_done": 0,
                "bytes_total": 0, "files": 0, "line": plan["line"],
                "mode": plan["mode"], "target": plan.get("target") or {},
                "error_code": "", "error_message": "", "skipped": True}
    conflict = _lease_conflict(plan["line"], plan["policy_key"])
    if conflict:
        raise PrepareError("fw_policy_conflict",
                           f"{plan['line']} 已有不同固件策略占用：{conflict}",
                           status_code=409, owner_id=conflict)

    con = _db()
    try:
        _ensure_tables(con)
        existing = con.execute(
            "SELECT * FROM firmware_prepare_jobs WHERE line=? AND policy_key=? "
            "AND status IN ('running','done') ORDER BY created_at DESC LIMIT 1",
            (plan["line"], plan["policy_key"])).fetchone()
        if existing:
            return _job_dict(existing)
        job_id = uuid.uuid4().hex
        owner_id = f"job:{job_id}"
        now = _now()
        con.execute(
            "INSERT INTO firmware_prepare_jobs(job_id,line,mode,target_json,"
            "policy_key,stage,status,percent,bytes_done,bytes_total,"
            "error_code,error_message,test_code,wo_no,prepare_id,files,"
            "lease_owner,created_at,updated_at,heartbeat_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, plan["line"], plan["mode"], plan["target_json"],
             plan["policy_key"], "checking", "running", 0, 0, 0, "", "",
             code, wo, "", 0, owner_id, now, now, now))
        con.commit()
    finally:
        con.close()
    threading.Thread(
        target=_run_job,
        args=(job_id, plan, order, operator, allow_attested, reason, owner_id),
        daemon=True, name=f"fw-prepare-{job_id[:8]}").start()
    data = _job_by_id(job_id)
    data["ready"] = False
    return data


def get_job(job_id: str) -> dict:
    _recover_interrupted_jobs()
    job = _job_by_id(job_id)
    if job.get("status") == "running":
        try:
            hb = datetime.strptime(str(job.get("heartbeat_at") or ""),
                                   "%Y-%m-%d %H:%M:%S")
            if (datetime.now() - hb).total_seconds() > 30:
                _job_update(str(job_id), stage="failed", status="interrupted",
                            error_code="interrupted",
                            error_message="准备任务心跳超时",
                            heartbeat_at=_now())
                owner = str(job.get("lease_owner") or "")
                if owner:
                    _release_lease(str(job.get("line") or ""), owner)
                job = _job_by_id(job_id)
        except Exception:
            pass
    return job


def cancel_job(job_id: str) -> dict:
    """取消尚未进入解压阶段的 job；解压/写入开始后不允许取消。"""
    job = _job_by_id(job_id)
    if job.get("status") != "running":
        return job
    if job.get("stage") in ("cleaning", "extracting", "finalizing"):
        raise PrepareError("fw_job_not_cancellable",
                           "固件已开始清理/解压/写入，不能取消",
                           status_code=409, stage=job.get("stage"))
    _job_update(str(job_id), stage="cancelled", status="cancelled",
                error_code="cancelled", error_message="操作员取消",
                heartbeat_at=_now())
    owner = str(job.get("lease_owner") or "")
    if owner:
        _release_lease(str(job.get("line") or ""), owner)
    return _job_by_id(job_id)


def recover_jobs() -> None:
    _recover_interrupted_jobs()
