"""工位互斥租约（station_leases）。

生产循环（production）和接口循环（interface_loop）共用一个工位时，
用 `station:<ip>` 资源键做互斥：

- acquire: 启动前抢占；被别的 owner 占用则返回冲突，不启动任务；
- heartbeat: 运行中续租，防止长流程被误判过期；
- release: 停止/结束/异常时释放；暂停不释放；
- backfill_leases: 服务启动时给已在跑的任务补登记。

存储落在 results.db 的 station_leases 表；过期租约可被新任务接管。
租约异常不应阻塞现场：调用方捕获异常后按 fail-open 处理。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta

from ..config import Config

DEFAULT_TTL = 120
_LOCK = threading.Lock()
_COLS = ("resource", "kind", "owner_id", "acquired_at",
         "heartbeat_at", "expires_at", "ttl_seconds")


def _now_dt() -> datetime:
    return datetime.now()


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=20)
    con.row_factory = sqlite3.Row
    return con


def _ensure(con: sqlite3.Connection) -> None:
    con.execute(
        "CREATE TABLE IF NOT EXISTS station_leases ("
        "resource TEXT PRIMARY KEY, kind TEXT NOT NULL, owner_id TEXT NOT NULL, "
        "acquired_at TEXT NOT NULL, heartbeat_at TEXT NOT NULL, "
        "expires_at TEXT NOT NULL, ttl_seconds INTEGER NOT NULL DEFAULT 120, "
        "device_ip TEXT DEFAULT '', meta TEXT DEFAULT '{}')")
    # 兼容 2.2.4 之前没有 device_ip/meta 的库
    cols = {r[1] for r in con.execute("PRAGMA table_info(station_leases)")}
    if "device_ip" not in cols:
        con.execute("ALTER TABLE station_leases ADD COLUMN device_ip TEXT DEFAULT ''")
    if "meta" not in cols:
        con.execute("ALTER TABLE station_leases ADD COLUMN meta TEXT DEFAULT '{}'")
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_station_leases_owner "
        "ON station_leases(owner_id)")


def ensure_table() -> None:
    con = _db()
    try:
        _ensure(con)
        con.commit()
    finally:
        con.close()


def _rows(con: sqlite3.Connection, resources: list[str]) -> list[dict]:
    if not resources:
        return []
    marks = ",".join("?" for _ in resources)
    rows = con.execute(
        f"SELECT * FROM station_leases WHERE resource IN ({marks})",
        resources).fetchall()
    return [dict(r) for r in rows]


def owner_text(result: dict) -> str:
    """从 acquire 冲突结果里取占用方描述。"""
    conflicts = result.get("conflicts") or []
    if conflicts:
        c = conflicts[0]
        return f"{c.get('owner_id') or '未知'}（{c.get('kind') or 'unknown'}）"
    return str(result.get("owner") or "未知占用方")


def conflicts_for(resources: list[str], owner_id: str = "") -> list[dict]:
    """只查询不抢占：返回当前被其他 owner 占用的行。"""
    resources = [str(r) for r in resources if r]
    if not resources:
        return []
    now = _fmt(_now_dt())
    con = _db()
    try:
        _ensure(con)
        con.commit()
        rows = _rows(con, resources)
        return [r for r in rows
                if r["expires_at"] > now and r["owner_id"] != owner_id]
    finally:
        con.close()


def acquire(resources, kind: str, owner_id: str, ttl: int = DEFAULT_TTL,
            device_ip: str = "", meta=None) -> dict:
    """抢占资源；成功返回 ok=True，冲突返回 ok=False + owner/conflicts。"""
    resources = [str(r).strip() for r in (resources or []) if str(r).strip()]
    owner_id = str(owner_id or "").strip()
    kind = str(kind or "unknown")
    device_ip = str(device_ip or "").strip()
    meta_json = json.dumps(meta or {}, ensure_ascii=False)
    ttl = max(1, int(ttl or DEFAULT_TTL))
    if not resources:
        return {"ok": True, "acquired": True, "resources": []}
    if not owner_id:
        raise ValueError("owner_id 不能为空")

    now_dt = _now_dt()
    now = _fmt(now_dt)
    expires = _fmt(now_dt + timedelta(seconds=ttl))
    con = _db()
    try:
        _ensure(con)
        con.isolation_level = None
        con.execute("BEGIN IMMEDIATE")
        try:
            con.execute("DELETE FROM station_leases WHERE expires_at <= ?", (now,))
            rows = _rows(con, resources)
            conflicts = [r for r in rows if r["owner_id"] != owner_id]
            if conflicts:
                con.rollback()
                first = conflicts[0]
                return {"ok": False, "acquired": False,
                        "owner": first["owner_id"],
                        "conflicts": conflicts}
            for res in resources:
                if any(r["resource"] == res for r in rows):
                    con.execute(
                        "UPDATE station_leases SET kind=?, heartbeat_at=?, "
                        "expires_at=?, ttl_seconds=?, device_ip=?, meta=? "
                        "WHERE resource=? AND owner_id=?",
                        (kind, now, expires, ttl, device_ip, meta_json,
                         res, owner_id))
                else:
                    con.execute(
                        "INSERT INTO station_leases(resource,kind,owner_id,"
                        "acquired_at,heartbeat_at,expires_at,ttl_seconds,"
                        "device_ip,meta) VALUES(?,?,?,?,?,?,?,?,?)",
                        (res, kind, owner_id, now, now, expires, ttl,
                         device_ip, meta_json))
            con.commit()
            return {"ok": True, "acquired": True,
                    "resources": resources, "expires_at": expires}
        except Exception:
            try:
                con.rollback()
            except Exception:
                pass
            raise
    finally:
        con.close()


def heartbeat(resources, kind: str, owner_id: str,
              ttl: int = DEFAULT_TTL) -> dict:
    resources = [str(r).strip() for r in (resources or []) if str(r).strip()]
    if not resources:
        return {"ok": True, "updated": 0}
    ttl = max(1, int(ttl or DEFAULT_TTL))
    now_dt = _now_dt()
    now = _fmt(now_dt)
    expires = _fmt(now_dt + timedelta(seconds=ttl))
    marks = ",".join("?" for _ in resources)
    con = _db()
    try:
        _ensure(con)
        cur = con.execute(
            f"UPDATE station_leases SET kind=?, heartbeat_at=?, expires_at=?, "
            f"ttl_seconds=? WHERE resource IN ({marks}) AND owner_id=?",
            [str(kind or "unknown"), now, expires, ttl, *resources, owner_id])
        con.commit()
        return {"ok": cur.rowcount > 0, "updated": max(0, cur.rowcount)}
    finally:
        con.close()


def release(resources, kind: str, owner_id: str) -> dict:
    resources = [str(r).strip() for r in (resources or []) if str(r).strip()]
    if not resources:
        return {"ok": True, "released": 0}
    marks = ",".join("?" for _ in resources)
    con = _db()
    try:
        _ensure(con)
        cur = con.execute(
            f"DELETE FROM station_leases WHERE resource IN ({marks}) "
            f"AND owner_id=?", [*resources, owner_id])
        con.commit()
        return {"ok": True, "released": max(0, cur.rowcount)}
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 共享资源（tftp:<root>）
#
# 同一产品线的多个工位共用一个 TFTP root，不能像 station:<ip> 那样独占；
# 这里用一行聚合记录，meta.owners 里按 owner 记心跳/过期。它用于展示占用、
# 以及后续按 root 做跨产品线冲突判断，不会因为同 root 多工位而互相阻塞。
# ---------------------------------------------------------------------------
def _parse_meta(meta_text) -> dict:
    try:
        data = json.loads(meta_text or "{}")
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _parse_owners(meta_text) -> dict:
    data = _parse_meta(meta_text)
    owners = data.get("owners")
    return owners if isinstance(owners, dict) else {}


def _shared_write(resource: str, owners: dict) -> None:
    con = _db()
    try:
        _ensure(con)
        if owners:
            con.execute(
                "INSERT INTO station_leases(resource,kind,owner_id,acquired_at,"
                "heartbeat_at,expires_at,ttl_seconds,device_ip,meta) "
                "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(resource) DO UPDATE SET "
                "kind=excluded.kind, owner_id=excluded.owner_id, "
                "heartbeat_at=excluded.heartbeat_at, "
                "expires_at=excluded.expires_at, ttl_seconds=excluded.ttl_seconds, "
                "device_ip=excluded.device_ip, meta=excluded.meta",
                (resource, "shared", "", _fmt(_now_dt()), _fmt(_now_dt()),
                 _fmt(_now_dt()), 0, "",
                 json.dumps({"owners": owners}, ensure_ascii=False)))
        else:
            con.execute("DELETE FROM station_leases WHERE resource=?", (resource,))
        con.commit()
    finally:
        con.close()


def acquire_shared(resource: str, kind: str, owner_id: str,
                   device_ip: str = "", ttl: int = DEFAULT_TTL) -> dict:
    resource = str(resource or "").strip()
    owner_id = str(owner_id or "").strip()
    ttl = max(1, int(ttl or DEFAULT_TTL))
    if not resource or not owner_id:
        return {"ok": False, "error": "resource/owner_id 不能为空"}
    now_dt = _now_dt()
    now = _fmt(now_dt)
    expires = _fmt(now_dt + timedelta(seconds=ttl))
    con = _db()
    try:
        _ensure(con)
        con.isolation_level = None
        con.execute("BEGIN IMMEDIATE")
        try:
            row = con.execute(
                "SELECT meta FROM station_leases WHERE resource=?",
                (resource,)).fetchone()
            owners = _parse_owners(row["meta"] if row else "")
            owners = {k: v for k, v in owners.items()
                      if str((v or {}).get("expires_at") or "") > now}
            owners[owner_id] = {
                "kind": str(kind or "unknown"),
                "device_ip": str(device_ip or ""),
                "heartbeat_at": now,
                "expires_at": expires,
            }
            if row:
                con.execute(
                    "UPDATE station_leases SET kind='shared', heartbeat_at=?, "
                    "expires_at=?, ttl_seconds=?, meta=? WHERE resource=?",
                    (now, expires, ttl,
                     json.dumps({"owners": owners}, ensure_ascii=False), resource))
            else:
                con.execute(
                    "INSERT INTO station_leases(resource,kind,owner_id,acquired_at,"
                    "heartbeat_at,expires_at,ttl_seconds,device_ip,meta) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (resource, "shared", "", now, now, expires, ttl, "",
                     json.dumps({"owners": owners}, ensure_ascii=False)))
            con.commit()
            return {"ok": True, "resource": resource, "expires_at": expires}
        except Exception:
            try:
                con.rollback()
            except Exception:
                pass
            raise
    finally:
        con.close()


def heartbeat_shared(resource: str, owner_id: str,
                     ttl: int = DEFAULT_TTL) -> dict:
    resource = str(resource or "").strip()
    owner_id = str(owner_id or "").strip()
    if not resource or not owner_id:
        return {"ok": False}
    ttl = max(1, int(ttl or DEFAULT_TTL))
    now_dt = _now_dt()
    now = _fmt(now_dt)
    expires = _fmt(now_dt + timedelta(seconds=ttl))
    con = _db()
    try:
        _ensure(con)
        con.isolation_level = None
        con.execute("BEGIN IMMEDIATE")
        try:
            row = con.execute(
                "SELECT meta FROM station_leases WHERE resource=?",
                (resource,)).fetchone()
            owners = _parse_owners(row["meta"] if row else "")
            owners = {k: v for k, v in owners.items()
                      if str((v or {}).get("expires_at") or "") > now}
            if owner_id not in owners:
                con.rollback()
                return {"ok": False, "updated": 0}
            owners[owner_id]["heartbeat_at"] = now
            owners[owner_id]["expires_at"] = expires
            con.execute(
                "UPDATE station_leases SET heartbeat_at=?, expires_at=?, "
                "ttl_seconds=?, meta=? WHERE resource=?",
                (now, expires, ttl,
                 json.dumps({"owners": owners}, ensure_ascii=False), resource))
            con.commit()
            return {"ok": True, "updated": 1}
        except Exception:
            try:
                con.rollback()
            except Exception:
                pass
            raise
    finally:
        con.close()


def release_shared(resource: str, owner_id: str) -> dict:
    resource = str(resource or "").strip()
    owner_id = str(owner_id or "").strip()
    if not resource or not owner_id:
        return {"ok": True, "released": 0}
    now = _fmt(_now_dt())
    con = _db()
    try:
        _ensure(con)
        con.isolation_level = None
        con.execute("BEGIN IMMEDIATE")
        try:
            row = con.execute(
                "SELECT meta FROM station_leases WHERE resource=?",
                (resource,)).fetchone()
            owners = _parse_owners(row["meta"] if row else "")
            owners = {k: v for k, v in owners.items()
                      if str((v or {}).get("expires_at") or "") > now}
            exists = owner_id in owners
            owners.pop(owner_id, None)
            if owners:
                con.execute(
                    "UPDATE station_leases SET meta=?, heartbeat_at=? "
                    "WHERE resource=?",
                    (json.dumps({"owners": owners}, ensure_ascii=False),
                     now, resource))
            else:
                con.execute("DELETE FROM station_leases WHERE resource=?",
                            (resource,))
            con.commit()
            return {"ok": True, "released": 1 if exists else 0}
        except Exception:
            try:
                con.rollback()
            except Exception:
                pass
            raise
    finally:
        con.close()


def backfill_leases(items) -> int:
    """服务启动补登记：items=[{resources,kind,owner_id,ttl?,device_ip?,meta?}]"""
    n = 0
    for item in items or []:
        d = dict(item or {})
        try:
            res = acquire(d.get("resources") or [], d.get("kind") or "unknown",
                          d.get("owner_id") or "", ttl=d.get("ttl") or DEFAULT_TTL,
                          device_ip=d.get("device_ip") or "",
                          meta=d.get("meta"))
            if res.get("ok"):
                n += 1
        except Exception:
            continue
    return n


def backfill_shared(items) -> int:
    """共享资源补登记：items=[{resource,kind,owner_id,device_ip?,ttl?}]"""
    n = 0
    for item in items or []:
        d = dict(item or {})
        try:
            res = acquire_shared(d.get("resource") or "",
                                 d.get("kind") or "unknown",
                                 d.get("owner_id") or "",
                                 device_ip=d.get("device_ip") or "",
                                 ttl=d.get("ttl") or DEFAULT_TTL)
            if res.get("ok"):
                n += 1
        except Exception:
            continue
    return n


def purge_kinds(kinds) -> int:
    """启动时清理指定 kind 的残留租约（manual/cluster 没有后台循环补登记）。"""
    wanted = {str(k) for k in (kinds or []) if str(k)}
    if not wanted:
        return 0
    now = _fmt(_now_dt())
    removed = 0
    con = _db()
    try:
        _ensure(con)
        con.isolation_level = None
        con.execute("BEGIN IMMEDIATE")
        try:
            rows = con.execute(
                "SELECT resource, kind, meta FROM station_leases").fetchall()
            for row in rows:
                resource, kind, meta_text = row["resource"], row["kind"], row["meta"]
                if kind in wanted:
                    con.execute("DELETE FROM station_leases WHERE resource=?",
                                (resource,))
                    removed += 1
                    continue
                if kind != "shared":
                    continue
                owners = _parse_owners(meta_text)
                keep = {k: v for k, v in owners.items()
                        if str((v or {}).get("kind") or "") not in wanted}
                if len(keep) == len(owners):
                    continue
                removed += 1
                if keep:
                    con.execute(
                        "UPDATE station_leases SET meta=?, heartbeat_at=? "
                        "WHERE resource=?",
                        (json.dumps({"owners": keep}, ensure_ascii=False),
                         now, resource))
                else:
                    con.execute("DELETE FROM station_leases WHERE resource=?",
                                (resource,))
            con.commit()
            return removed
        except Exception:
            try:
                con.rollback()
            except Exception:
                pass
            raise
    finally:
        con.close()


def list_leases(include_expired: bool = False) -> list[dict]:
    now = _fmt(_now_dt())
    con = _db()
    try:
        _ensure(con)
        if include_expired:
            rows = con.execute(
                "SELECT * FROM station_leases ORDER BY resource").fetchall()
        else:
            con.execute("DELETE FROM station_leases WHERE expires_at <= ?", (now,))
            con.commit()
            rows = con.execute(
                "SELECT * FROM station_leases ORDER BY resource").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["expired"] = d["expires_at"] <= now
            d["meta"] = _parse_meta(d.get("meta"))
            out.append(d)
        return out
    finally:
        con.close()
