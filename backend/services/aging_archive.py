"""老化结果归档：平台日志 + 设备 results/logs，成功 summary、失败 full。

- 归档目录按 产测码/工单/日期/SN 组织；
- 平台日志 gzip；设备端 results/logs 打包 tar.gz；
- 文件索引写 aging_artifacts，保留策略按通过 90 天/失败 365 天；
- 清理任务可 dry-run，只删过期文件，不删数据库元数据。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import shutil
import sqlite3
import threading
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from ..config import Config

logger = logging.getLogger(__name__)

CONFIG_PATH = Config.CFG_DIR / "aging_history.json"
DEFAULT_CONFIG = {
    "enabled": True,
    "archive_dir": "data/aging_archive",
    "retention_days": 90,
    "retention_failed_days": 365,
    "collect_passed": "summary",
    "collect_failed": "full",
    "quota_gb": 25,
    "cleanup_interval_hours": 6,
    "max_full_mb": 2048,
}

_scheduler_lock = threading.Lock()
_scheduler_started = False


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) or {}
        cfg.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
    except Exception:
        pass
    return cfg


def save_config(payload: dict) -> dict:
    cfg = load_config()
    for key in DEFAULT_CONFIG:
        if key in (payload or {}):
            try:
                if key in ("enabled",):
                    cfg[key] = bool(payload[key])
                elif key in ("archive_dir", "collect_passed", "collect_failed"):
                    cfg[key] = str(payload[key])
                else:
                    cfg[key] = float(payload[key]) if key == "quota_gb" else int(payload[key])
            except (TypeError, ValueError):
                continue
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_PATH)
    return cfg


def _root() -> Path:
    cfg = load_config()
    p = Path(str(cfg.get("archive_dir") or "data/aging_archive"))
    if not p.is_absolute():
        p = Config.ATHENA2_ROOT / p
    p.mkdir(parents=True, exist_ok=True)
    return p


def _db():
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=20)
    con.row_factory = sqlite3.Row
    return con


def _ensure_tables() -> None:
    con = _db()
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS aging_artifacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                test_id TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT '',
                module TEXT DEFAULT '',
                path TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER DEFAULT 0,
                sha256 TEXT DEFAULT '',
                created_at DATETIME,
                retention_until DATETIME
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_art_test ON aging_artifacts(test_id)")
        con.commit()
    finally:
        con.close()


def _safe(part: str) -> str:
    text = "".join(ch if ch.isalnum() or ch in "._-" else "_"
                   for ch in str(part or "").strip())
    return text or "unknown"


def _gzip_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(src, "rb") as fi, gzip.open(dst, "wb", compresslevel=6) as fo:
        shutil.copyfileobj(fi, fo, 1024 * 1024)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _record_artifact(test_id: str, kind: str, path: Path,
                     retention_days: int, module: str = "") -> None:
    con = _db()
    try:
        con.execute(
            "INSERT INTO aging_artifacts(test_id,kind,module,path,size_bytes,"
            "sha256,created_at,retention_until) VALUES(?,?,?,?,?,?,?,?)",
            (test_id, kind, module, str(path), path.stat().st_size,
             _sha256(path), datetime.now(),
             datetime.now() + timedelta(days=int(retention_days))))
        con.commit()
    finally:
        con.close()


def _update_record(test_id: str, **fields) -> None:
    if not fields:
        return
    con = _db()
    try:
        sets = ",".join(f"{k}=?" for k in fields)
        con.execute(f"UPDATE web_test_records SET {sets} WHERE test_id=?",
                    list(fields.values()) + [test_id])
        con.commit()
    except Exception as e:
        logger.warning(f"更新老化归档状态失败 [{test_id}]: {e}")
    finally:
        con.close()


def _task_fields(task: dict) -> dict:
    params = task.get("params") or {}
    def pick(*keys):
        for src in (task, params):
            for key in keys:
                v = src.get(key)
                if v not in (None, ""):
                    return v
        return ""
    return {
        "test_code": str(pick("test_code") or "").strip().upper(),
        "wo_no": str(pick("wo_no") or "").strip(),
        "device_sn": str(pick("device_sn") or "").strip(),
        "sn": str(task.get("serial_number") or "").strip(),
        "status": str(task.get("status") or "").strip(),
    }


def _infer_full(test_id: str) -> bool:
    """成功（PASS_ALL 且无 FAIL）走 summary，其余走 full。"""
    log = Config.LOG_DIR / f"aging_{test_id}.log"
    try:
        text = log.read_text(encoding="utf-8", errors="ignore")[-2 * 1024 * 1024:]
    except Exception:
        return True
    if "AGING_FAIL" in text:
        return True
    return "AGING_PASS_ALL" not in text and "PASS_ALL" not in text


def _collect_device(test_id: str, task: dict, ssh, device_ip: str,
                    full: bool, dest: Path) -> tuple[list[tuple[str, Path]], str]:
    """采集设备端 results/logs；返回 (artifacts, 错误说明)。"""
    from ..engine.ssh_client import SSHClient
    own_ssh = False
    if ssh is None and device_ip:
        ssh = SSHClient()
        if not ssh.connect(device_ip, user="linaro", password="linaro", timeout=10):
            return [], f"SSH 连接 {device_ip} 失败"
        own_ssh = True
    if ssh is None:
        return [], "没有 device_ip/SSH 连接"

    files: list[tuple[str, Path]] = []
    try:
        out, _, _ = ssh.exec_cmd(
            "ls -d /data/cv84x6_soc_aging /data/soc_aging 2>/dev/null | head -1",
            timeout=10)
        pkg = (out or "").strip().splitlines()[-1] if (out or "").strip() else ""
        if not pkg:
            return [], "设备上没有找到老化目录"
        if full:
            remote_tar = f"/tmp/aging_results_{test_id}.tar.gz"
            ssh.exec_cmd(f"rm -f {remote_tar}", timeout=10, sudo=True,
                         sudo_password="linaro")
            _, stderr, code = ssh.exec_cmd(
                f"tar -czf {remote_tar} -C {pkg} results logs 2>/dev/null",
                timeout=300, sudo=True, sudo_password="linaro")
            if code == 0:
                ssh.exec_cmd(f"chmod 644 {remote_tar}", timeout=10, sudo=True,
                             sudo_password="linaro")
                sftp = ssh.open_sftp()
                if sftp:
                    local = dest / "device_results.tar.gz"
                    sftp.get(remote_tar, str(local))
                    sftp.close()
                    files.append(("device_results", local))
                ssh.exec_cmd(f"rm -f {remote_tar}", timeout=10, sudo=True,
                             sudo_password="linaro")
            # 设备端 /data/aging.log 也留一份
            remote_log = f"/tmp/aging_device_{test_id}.log"
            ssh.exec_cmd(f"cp /data/aging.log {remote_log} 2>/dev/null; "
                         f"chmod 644 {remote_log} 2>/dev/null",
                         timeout=30, sudo=True, sudo_password="linaro")
            sftp = ssh.open_sftp()
            if sftp:
                local = dest / "device_aging.log"
                try:
                    sftp.get(remote_log, str(local))
                    files.append(("device_aging_log", local))
                except Exception:
                    pass
                sftp.close()
            ssh.exec_cmd(f"rm -f {remote_log}", timeout=10, sudo=True,
                         sudo_password="linaro")
        else:
            out, _, _ = ssh.exec_cmd(
                f"find {pkg}/results -maxdepth 3 -name aging_summary.log "
                f"-print -quit 2>/dev/null", timeout=20, sudo=True,
                sudo_password="linaro")
            remote = (out or "").strip().splitlines()[-1] if (out or "").strip() else ""
            if not remote:
                return [], "设备上没有 aging_summary.log"
            tmp_remote = f"/tmp/aging_summary_{test_id}.log"
            ssh.exec_cmd(f"cp {remote} {tmp_remote} 2>/dev/null; "
                         f"chmod 644 {tmp_remote} 2>/dev/null",
                         timeout=20, sudo=True, sudo_password="linaro")
            sftp = ssh.open_sftp()
            if sftp:
                local = dest / "device_aging_summary.log"
                sftp.get(tmp_remote, str(local))
                sftp.close()
                files.append(("device_summary", local))
            ssh.exec_cmd(f"rm -f {tmp_remote}", timeout=10, sudo=True,
                         sudo_password="linaro")
        return files, ""
    except Exception as e:
        return files, f"设备采集失败: {e}"
    finally:
        if own_ssh:
            try:
                ssh.close()
            except Exception:
                pass


def archive_test(test_id: str, task: Optional[dict] = None, ssh=None,
                 device_ip: str = "", full: Optional[bool] = None,
                 upload_idh: bool = True) -> dict:
    """归档一次老化测试。返回 {enabled,state,dir,full,files,error}。"""
    cfg = load_config()
    if not cfg.get("enabled", True):
        return {"enabled": False, "state": "disabled"}
    task = dict(task or {})
    task.setdefault("test_id", test_id)
    fields = _task_fields(task)
    device_ip = device_ip or str(task.get("device_ip") or "")
    if full is None:
        full = _infer_full(test_id)
    retention = int(cfg["retention_failed_days"] if
                    (fields["status"] == "failed" or full) else cfg["retention_days"])

    code = _safe(fields["test_code"] or "NO_WO")
    wo = _safe(fields["wo_no"] or "NO_WO")
    sn = _safe(fields["device_sn"] or fields["sn"] or "UNKNOWN")
    day = datetime.now().strftime("%Y%m%d")
    dest = _root() / code / wo / day / f"{sn}_{_safe(test_id)}"
    dest.mkdir(parents=True, exist_ok=True)

    _ensure_tables()
    files: list[tuple[str, Path]] = []
    errors: list[str] = []

    # 平台日志
    for kind, name in (("aging_log", f"aging_{test_id}.log"),
                       ("syslog", f"syslog_{test_id}.log")):
        src = Config.LOG_DIR / name
        if src.is_file():
            dst = dest / f"{kind}.log.gz"
            try:
                _gzip_copy(src, dst)
                files.append((kind, dst))
            except Exception as e:
                errors.append(f"{kind}: {e}")

    # 设备端 results/logs
    dev_files, dev_err = _collect_device(test_id, task, ssh, device_ip, full, dest)
    files.extend(dev_files)
    if dev_err:
        errors.append(dev_err)

    # 分析摘要 + meta
    try:
        from .aging_analysis import analyze_aging
        analysis = analyze_aging(test_id, task=task)
    except Exception as e:
        analysis = {"level": "", "facts": {}, "report": "", "error": str(e)}
    meta = {
        "test_id": test_id,
        "test_code": fields["test_code"],
        "wo_no": fields["wo_no"],
        "device_sn": fields["device_sn"],
        "sn": fields["sn"],
        "status": fields["status"],
        "product_model": task.get("product_model", ""),
        "device_ip": device_ip,
        "full": full,
        "params": task.get("params") or {},
        "steps": task.get("steps") or [],
        "analysis": {
            "level": analysis.get("level"),
            "hints": analysis.get("hints"),
            "facts": analysis.get("facts"),
            "report": analysis.get("report"),
        },
        "archived_at": datetime.now().isoformat(timespec="seconds"),
        "errors": errors,
    }
    meta_path = dest / "meta.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                         encoding="utf-8")

    artifact_files = files + [("meta", meta_path)]
    for kind, path in artifact_files:
        try:
            _record_artifact(test_id, kind, path, retention)
        except Exception as e:
            errors.append(f"索引 {kind} 失败: {e}")

    state = "complete" if not errors else "partial"
    _update_record(
        test_id,
        archive_dir=str(dest),
        archive_state=state,
        **({"max_temp": analysis["facts"]["temperature"]["max"],
            "avg_temp": analysis["facts"]["temperature"]["avg"],
            "temp_samples": analysis["facts"]["temperature"]["count"] or 0}
           if (analysis.get("facts") or {}).get("temperature", {}).get("max") is not None
           else {}),
        **({"ai_level": analysis.get("level")} if analysis.get("level") else {}),
    )
    if upload_idh and state in ("complete", "partial"):
        _upload_idh_async(test_id, bool(full), errors)
    return {"enabled": True, "state": state, "dir": str(dest),
            "full": full, "files": [str(p) for _, p in artifact_files],
            "error": "; ".join(errors)}


def _upload_idh_async(test_id: str, full: bool, errors: list) -> None:
    """归档后异步同步到 IDH（不阻塞老化清理步骤）。"""
    try:
        from . import idh_service
        cfg = idh_service._load()
        if not (cfg.get("enabled") and cfg.get("base_url")):
            return
        threading.Thread(target=idh_service.upload_aging_history,
                         args=(test_id, bool(full)), daemon=True).start()
    except Exception as e:
        errors.append(f"IDH 上传启动失败: {e}")


def list_artifacts(test_id: str) -> list[dict]:
    _ensure_tables()
    con = _db()
    try:
        rows = con.execute(
            "SELECT id,kind,module,path,size_bytes,sha256,created_at,"
            "retention_until FROM aging_artifacts WHERE test_id=? ORDER BY id",
            (test_id,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def artifact_by_id(test_id: str, artifact_id: int) -> Optional[dict]:
    _ensure_tables()
    con = _db()
    try:
        row = con.execute(
            "SELECT * FROM aging_artifacts WHERE id=? AND test_id=?",
            (artifact_id, test_id)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def zip_archive(test_id: str) -> Optional[Path]:
    """把该 test 的归档目录压成一个 zip，返回路径。"""
    con = _db()
    try:
        row = con.execute(
            "SELECT archive_dir FROM web_test_records WHERE test_id=?",
            (test_id,)).fetchone()
    finally:
        con.close()
    if not row or not row["archive_dir"]:
        return None
    src = Path(row["archive_dir"])
    if not src.is_dir():
        return None
    root = _root().resolve()
    try:
        src.resolve().relative_to(root)
    except ValueError:
        return None
    out = Path("/tmp") / f"aging_{_safe(test_id)}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in src.rglob("*"):
            if p.is_file():
                zf.write(p, p.relative_to(src))
    return out


def cleanup_expired(dry_run: bool = False) -> dict:
    """删除超过保留期的归档文件；数据库元数据保留。"""
    _ensure_tables()
    cfg = load_config()
    if not cfg.get("enabled", True):
        return {"enabled": False, "deleted": 0}
    now = datetime.now()
    con = _db()
    deleted, failed, freed = 0, 0, 0
    touched_tests = set()
    try:
        rows = con.execute(
            "SELECT id,test_id,path,size_bytes FROM aging_artifacts "
            "WHERE retention_until IS NOT NULL AND retention_until < ?",
            (now,)).fetchall()
        root = _root().resolve()
        for row in rows:
            path = Path(row["path"])
            try:
                path.resolve().relative_to(root)
            except ValueError:
                failed += 1
                continue
            if dry_run:
                deleted += 1
                freed += int(row["size_bytes"] or 0)
                touched_tests.add(row["test_id"])
                continue
            try:
                if path.is_file():
                    path.unlink()
                con.execute("DELETE FROM aging_artifacts WHERE id=?", (row["id"],))
                deleted += 1
                freed += int(row["size_bytes"] or 0)
                touched_tests.add(row["test_id"])
            except Exception as e:
                failed += 1
                logger.warning(f"删除归档失败 {path}: {e}")
        if not dry_run:
            con.commit()
            for test_id in touched_tests:
                left = con.execute(
                    "SELECT COUNT(*) FROM aging_artifacts WHERE test_id=?",
                    (test_id,)).fetchone()[0]
                if left == 0:
                    con.execute(
                        "UPDATE web_test_records SET archive_state='expired' "
                        "WHERE test_id=?", (test_id,))
            con.commit()
    except Exception as e:
        logger.warning(f"归档清理失败: {e}")
    finally:
        con.close()
    return {"enabled": True, "deleted": deleted, "failed": failed,
            "freed_bytes": freed, "dry_run": dry_run}


def _cleanup_loop(interval_hours: float):
    while True:
        try:
            cleanup_expired(dry_run=False)
        except Exception as e:
            logger.warning(f"归档清理线程异常: {e}")
        time.sleep(max(600, int(interval_hours * 3600)))


def ensure_cleanup_scheduler() -> None:
    global _scheduler_started
    with _scheduler_lock:
        if _scheduler_started:
            return
        cfg = load_config()
        if not cfg.get("enabled", True):
            return
        _scheduler_started = True
        t = threading.Thread(target=_cleanup_loop,
                             args=(float(cfg.get("cleanup_interval_hours") or 6),),
                             daemon=True, name="aging-archive-cleanup")
        t.start()
