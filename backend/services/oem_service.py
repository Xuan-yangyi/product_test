"""SE13 OEM 烧录服务（按产品线隔离：A2 / SE13 / SM13）

目录规范：oem_cfg_data/<LINE>/{sn_pool.csv, mac_pool.csv, bindings/}
"""
import csv
import hashlib
import io
import logging
import os
import re
import shlex
import sqlite3
import time
import uuid
from datetime import datetime, timedelta
from typing import List, Optional

import yaml

from ..config import Config
from ..engine.ssh_client import SSHClient

logger = logging.getLogger(__name__)

RULES_PATH = Config.CFG_DIR / "oem_rules.yaml"
OEM_DIR = Config.ATHENA2_ROOT / "oem_cfg_data"
LINES = ("A2", "SE13", "SM13")
POOL_FILES = {"sn": "sn_pool.csv", "mac": "mac_pool.csv"}

# 拼入 shell 的字段名 / 型号值白名单
_SHELL_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
_TYPE_VALUE_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")


class OemReadError(RuntimeError):
    """OEM 区读取失败（连接/权限/文件为空等），可重试；与内容不一致区分。"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# 号池状态中文名（仅用于报错文案）
_STATUS_CN = {"unused": "未使用", "reserved": "被占用", "burning": "烧录中",
              "used": "已使用", "failed": "烧录失败"}


def build_burn_fields(line: str, sn_row, mac_row, pdef: dict, rules: dict,
                      ptype: str, module_type: str, dts_type: str) -> list:
    """OEM 烧录字段列表（顺序即执行顺序）。

    SE13：板上默认已有 SN/MAC0/MAC1，只写 DEVICE_SN（脚本字段 SN1）和产品信息，
    避免把设备原有的 SN/MAC 覆盖掉。其它产品线仍写完整的 SN0/SN1/MAC0/MAC1。
    """
    fields = [
        ("PRODUCT", pdef.get("product", "SE13")),
        ("VENDER", rules.get("fixed", {}).get("vender", "SOPHGO")),
        ("CHIP", pdef.get("chip", "CV84X6")),
        ("HW_VERSION", pdef.get("hw_version", "V1.0")),
        ("PRODUCT_TYPE", ptype),
        ("MODULE_TYPE", module_type),
        ("DTS_TYPE", dts_type),
    ]
    if str(line).upper() == "SE13":
        # DEVICE_SN 在 OEM 区 offset 32，burn_oem.sh 的字段名是 SN1
        fields.append(("SN1", sn_row["sn1"]))
        # 新烧录的板子接口标志从 0 开始，避免沿用旧板的 0x01
        fields.append(("INTERFACE_FLAG", "0x00"))
    else:
        fields += [("SN0", sn_row["sn0"]), ("SN1", sn_row["sn1"]),
                   ("MAC0", mac_row["mac0"]), ("MAC1", mac_row["mac1"])]
    return fields

# 号池唯一约束迁移：失败后 60s 内不再重试，避免每个请求都去抢写锁
_MIGRATION_STATE = {"last_try": 0.0, "failed": False}
_MIGRATION_RETRY_SECONDS = 60.0


class OemService:
    # ------------------------------------------------------------------ #
    def rules(self) -> dict:
        try:
            with open(RULES_PATH, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except Exception as e:
            logger.error(f"读取 oem_rules.yaml 失败: {e}")
            return {}

    def _line_dir(self, line: str):
        line = line if line in LINES else "SE13"
        return OEM_DIR / line

    def _safe_csv(self, line: str, filename: str):
        if not re.fullmatch(r"[A-Za-z0-9._\-\u4e00-\u9fa5]+\.csv", filename or ""):
            raise ValueError("文件名非法（仅允许字母/数字/._-中文，且以 .csv 结尾）")
        d = self._line_dir(line).resolve()
        p = (d / filename).resolve()
        if p.parent != d:
            raise ValueError("文件必须在对应产品线目录下")
        if not p.exists():
            raise ValueError(f"文件不存在: {p}")
        return p

    def files_list(self, line: str) -> dict:
        d = self._line_dir(line)
        d.mkdir(parents=True, exist_ok=True)
        files = []
        for p in sorted(d.glob("*.csv")):
            st = p.stat()
            files.append({"name": p.name, "size": st.st_size,
                          "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")})
        last = {}
        con = self._db()
        try:
            for k in ("sn", "mac"):
                r = con.execute("SELECT value FROM oem_settings WHERE key=?",
                                (f"last_{k}_file:{line}",)).fetchone()
                last[k] = r["value"] if r else ""
        finally:
            con.close()
        return {"line": line, "dir": str(d), "files": files, "last": last}

    # ------------------------------------------------------------------ #
    def _db(self):
        con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=15)
        con.row_factory = sqlite3.Row
        return con

    # ------------------------------------------------------------------ #
    @staticmethod
    def _pool_ddl(table: str, c0: str, c1: str) -> str:
        """号池建表语句。

        唯一约束按「产品线 + 编号」：同一 SN/MAC 可以同时存在于 SE13、SM13 等多个号池，
        但同一条产品线内不允许重复。是否还能被使用由 status 决定（已用过的不能再用）。
        """
        return (
            f"CREATE TABLE IF NOT EXISTS {table}(\n"
            "    id INTEGER PRIMARY KEY AUTOINCREMENT,\n"
            "    line TEXT NOT NULL DEFAULT 'SE13',\n"
            f"    {c0} TEXT NOT NULL,\n"
            f"    {c1} TEXT NOT NULL,\n"
            "    status TEXT NOT NULL DEFAULT 'unused',\n"
            "    batch TEXT DEFAULT '', reserved_at TEXT, used_at TEXT,\n"
            "    reserve_token TEXT, test_id TEXT, device_ip TEXT,\n"
            f"    UNIQUE(line, {c0}), UNIQUE(line, {c1})\n"
            ");\n"
        )

    def _migrate_pool_unique_per_line(self, con) -> None:
        """把旧库的全局唯一（sn0 UNIQUE）重建成按产品线唯一。

        列级 UNIQUE 无法用索引改掉，只能重建表；老数据本身满足更严的全局唯一，
        拷进新表不会有约束冲突。
        """
        for table, c0 in (("oem_sn_pool", "sn0"), ("oem_mac_pool", "mac0")):
            if _MIGRATION_STATE["failed"] and \
                    time.time() - _MIGRATION_STATE["last_try"] < _MIGRATION_RETRY_SECONDS:
                return
            row = con.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            sql = (row[0] if row else "") or ""
            if f"{c0} TEXT NOT NULL UNIQUE" not in sql:
                continue
            tmp = f"{table}_mig_tmp"
            try:
                con.execute("BEGIN IMMEDIATE")
                # 双检：并发请求可能已经迁移完
                row = con.execute(
                    "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
                if f"{c0} TEXT NOT NULL UNIQUE" not in ((row[0] if row else "") or ""):
                    con.commit()
                    continue
                con.execute(f"DROP TABLE IF EXISTS {tmp}")
                con.execute(f"ALTER TABLE {table} RENAME TO {tmp}")
                c1 = "sn1" if c0 == "sn0" else "mac1"
                con.execute(self._pool_ddl(table, c0, c1))
                # 必须按列名搬：旧表的 line 列是 ALTER 后加的，位置与新建表不同，
                # 用 SELECT * 会整体错位
                new_cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
                old_cols = {r[1] for r in con.execute(f"PRAGMA table_info({tmp})")}
                cols = [c for c in new_cols if c in old_cols]
                collist = ",".join(cols)
                con.execute(f"INSERT INTO {table} ({collist}) SELECT {collist} FROM {tmp}")
                con.execute(f"DROP TABLE {tmp}")
                con.commit()
                _MIGRATION_STATE["failed"] = False
                logger.info(f"{table} 唯一约束已改为按产品线（line,{c0}）")
            except Exception as e:
                con.rollback()
                _MIGRATION_STATE["failed"] = True
                _MIGRATION_STATE["last_try"] = time.time()
                logger.error(
                    f"{table} 唯一约束迁移失败（{_MIGRATION_RETRY_SECONDS:.0f}s 内不再重试，"
                    f"旧约束仍然生效，跨产品线导入会撞唯一约束）: {e}")

    def ensure_tables(self):
        con = self._db()
        try:
            con.executescript("""
            """ + self._pool_ddl("oem_sn_pool", "sn0", "sn1") + """
            """ + self._pool_ddl("oem_mac_pool", "mac0", "mac1") + """
            CREATE TABLE IF NOT EXISTS oem_bindings(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                line TEXT NOT NULL DEFAULT 'SE13',
                sn0 TEXT, sn1 TEXT, mac0 TEXT, mac1 TEXT,
                product_type TEXT, module_type TEXT, dts_type TEXT,
                hw_version TEXT, product TEXT, chip TEXT, vender TEXT,
                test_id TEXT, device_ip TEXT, operator TEXT,
                burned_at TEXT, result TEXT, message TEXT, batch TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS oem_imports(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                line TEXT, kind TEXT, filename TEXT, md5 TEXT,
                inserted INTEGER, skipped INTEGER, batch TEXT, created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS oem_settings(
                key TEXT PRIMARY KEY, value TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_oem_bind_sn ON oem_bindings(sn0);
            CREATE INDEX IF NOT EXISTS idx_oem_bind_mac ON oem_bindings(mac0);
            """)
            # 旧表迁移：补 line 列
            for table in ("oem_sn_pool", "oem_mac_pool", "oem_bindings"):
                cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
                if "line" not in cols:
                    try:
                        con.execute(f"ALTER TABLE {table} ADD COLUMN line TEXT NOT NULL DEFAULT 'SE13'")
                    except sqlite3.OperationalError as e:
                        # 并发请求可能已先加过列，忽略重复列错误
                        if "duplicate column" not in str(e).lower():
                            raise
            # 旧表迁移：绑定表补 batch 列（旧记录留空）
            bind_cols = [r[1] for r in con.execute("PRAGMA table_info(oem_bindings)")]
            if "batch" not in bind_cols:
                try:
                    con.execute("ALTER TABLE oem_bindings ADD COLUMN batch TEXT DEFAULT ''")
                except sqlite3.OperationalError as e:
                    if "duplicate column" not in str(e).lower():
                        raise
            # 按批次/测试关联查询的索引（结果页、IDH 回填都会用到）
            try:
                con.execute("CREATE INDEX IF NOT EXISTS idx_oem_bind_batch "
                            "ON oem_bindings(batch, test_id)")
            except sqlite3.OperationalError:
                pass
            # 号池唯一约束：旧库是全局唯一，重建为按产品线唯一（必须放在补 line 列之后）
            con.commit()   # 迁移内要用 BEGIN IMMEDIATE，先结束当前事务
            self._migrate_pool_unique_per_line(con)
            con.commit()
        finally:
            con.close()

    def _cleanup_expired(self, con):
        ttl = int(self.rules().get("reserve_ttl_seconds", 600))
        cutoff = (datetime.now() - timedelta(seconds=ttl)).isoformat(timespec="seconds")
        for table in ("oem_sn_pool", "oem_mac_pool"):
            # 只回收「选中未烧」的占用；burning 表示正在烧录，不能被 TTL 抢走
            con.execute(
                f"UPDATE {table} SET status='unused', reserve_token=NULL, reserved_at=NULL "
                "WHERE status='reserved' AND (reserved_at IS NULL OR reserved_at < ?)",
                (cutoff,),
            )
            # 烧录中途进程崩溃会留下 burning，超过 2 小时按失败处理，交人工确认
            stale = (datetime.now() - timedelta(hours=2)).isoformat(timespec="seconds")
            con.execute(
                f"UPDATE {table} SET status='failed', reserve_token=NULL "
                "WHERE status='burning' AND (reserved_at IS NULL OR reserved_at < ?)",
                (stale,),
            )

    # ------------------------------------------------------------------ #
    def lines_status(self) -> dict:
        self.ensure_tables()
        con = self._db()
        try:
            out = {}
            for line in LINES:
                d = self._line_dir(line)
                counts = {r["status"]: r["c"] for r in con.execute(
                    "SELECT status, COUNT(*) c FROM oem_sn_pool WHERE line=? GROUP BY status", (line,))}
                out[line] = {
                    "dir": str(d),
                    "sn_pool_csv": str(d / POOL_FILES["sn"]),
                    "mac_pool_csv": str(d / POOL_FILES["mac"]),
                    "sn_pool_exists": (d / POOL_FILES["sn"]).exists(),
                    "mac_pool_exists": (d / POOL_FILES["mac"]).exists(),
                    "sn_counts": counts,
                }
            return {"lines": out}
        finally:
            con.close()

    # ------------------------------------------------------------------ #
    def _normalize_mac(self, v: str) -> str:
        return re.sub(r"[^0-9A-Fa-f]", "", (v or "").strip()).upper()

    def _ensure_manual_sn_row(self, line: str, manual_ds: str) -> int:
        """手输 SE13 DEVICE_SN：号池已有则复用，没有则建一条 MANUAL 号池行。

        手输值仍进号池，烧录成功后按 used 记录，避免绕过重复 SN 防护。
        """
        ds = str(manual_ds or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", ds):
            raise ValueError(f"手输 DEVICE_SN 非法: {ds!r}（仅允许字母、数字、下划线、连字符，4~64 位）")
        self.ensure_tables()
        con = self._db()
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT id,status FROM oem_sn_pool WHERE line=? "
                "AND sn1=? LIMIT 1", (line, ds)).fetchone()
            if row:
                status = str(row["status"] or "")
                if status in ("used", "burning", "reserved"):
                    raise ValueError(f"手输 DEVICE_SN {ds} 当前状态为 {status}，不能烧录")
                con.commit()
                return int(row["id"])
            cur = con.execute(
                "INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) "
                "VALUES(?,?,?,?,?)", (line, ds, ds, "unused", "MANUAL"))
            con.commit()
            return int(cur.lastrowid)
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def _pool_conflict(self, con, table: str, col: str, line: str, value: str):
        """判断一个编号能否导入当前产品线。

        同一 SN/MAC 允许同时存在于多个产品线号池，但**已使用过的不能再进别的线**，
        否则同一编号可能被两台设备各烧一次。

        返回 (action, detail)：action = "ok" | "reject"；
        ok 时 detail 为「同时存在的其它产品线」（逗号分隔，可能为空）。
        """
        rows = con.execute(
            f"SELECT line, status FROM {table} WHERE {col}=?", (value,)).fetchall()
        other_lines = sorted({r["line"] for r in rows if r["line"] != line})
        for r in rows:
            if r["line"] == line:
                if r["status"] == "used":
                    return "reject", "已在本产品线使用"
                return "reject", "本产品线号池已存在（跳过）"
            if r["status"] == "used":
                return "reject", f"已在 {r['line']} 使用"
            if r["status"] in ("reserved", "burning"):
                return "reject", f"正在 {r['line']} 占用中"
        return "ok", ",".join(other_lines)

    def import_csv(self, kind: str, content: bytes, batch: str = "", line: str = "SE13",
                   source: str = "") -> dict:
        if kind not in ("sn", "mac"):
            raise ValueError("kind 必须为 sn 或 mac")
        line = line if line in LINES else "SE13"
        md5 = hashlib.md5(content).hexdigest()
        rules = self.rules()
        prefix = str(rules.get("mac_prefix", "E0")).upper()
        text = content.decode("utf-8-sig", errors="ignore")
        rows = [r for r in csv.reader(io.StringIO(text)) if any((c or "").strip() for c in r)]
        if not rows:
            return {"inserted": 0, "errors": [{"line": 0, "reason": "空文件"}], "line": line}

        if rows[0][0].strip().lower() in ("sn0", "mac0"):
            rows = rows[1:]

        self.ensure_tables()
        con = self._db()
        inserted, errors, shared = 0, [], 0
        seen = set()
        batch = batch or datetime.now().strftime("B%Y%m%d%H%M%S")
        try:
            for i, r in enumerate(rows, start=1):
                if len(r) < 2:
                    errors.append({"line": i, "reason": "列数不足（需要 2 列）"})
                    continue
                a, b = (r[0] or "").strip(), (r[1] or "").strip()
                if kind == "sn":
                    if not a or not b or len(a) > 32 or len(b) > 32 or " " in a or " " in b:
                        errors.append({"line": i, "reason": "SN 为空/超长/含空格"})
                        continue
                    if a.upper() in seen:
                        errors.append({"line": i, "reason": "文件内重复"})
                        continue
                    seen.add(a.upper())
                    action, detail = self._pool_conflict(con, "oem_sn_pool", "sn0", line, a)
                    if action != "ok":
                        errors.append({"line": i, "reason": f"SN {detail}"})
                        continue
                    if detail:
                        shared += 1
                    try:
                        con.execute(
                            "INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) VALUES(?,?,?,'unused',?)",
                            (line, a, b, batch))
                        inserted += 1
                    except sqlite3.IntegrityError:
                        errors.append({"line": i, "reason": "SN 号池约束冲突（并发导入或唯一约束迁移未完成）"})
                else:
                    m0, m1 = self._normalize_mac(a), self._normalize_mac(b)
                    if not re.fullmatch(rf"{prefix}[0-9A-F]{{10}}", m0) or \
                       not re.fullmatch(rf"{prefix}[0-9A-F]{{10}}", m1):
                        errors.append({"line": i, "reason": f"MAC 需 12 位十六进制且以 {prefix} 开头"})
                        continue
                    if m0 in seen:
                        errors.append({"line": i, "reason": "文件内重复"})
                        continue
                    seen.add(m0)
                    action, detail = self._pool_conflict(con, "oem_mac_pool", "mac0", line, m0)
                    if action != "ok":
                        errors.append({"line": i, "reason": f"MAC {detail}"})
                        continue
                    if detail:
                        shared += 1
                    try:
                        con.execute(
                            "INSERT INTO oem_mac_pool(line,mac0,mac1,status,batch) VALUES(?,?,?,'unused',?)",
                            (line, m0, m1, batch))
                        inserted += 1
                    except sqlite3.IntegrityError:
                        errors.append({"line": i, "reason": "MAC 号池约束冲突（并发导入或唯一约束迁移未完成）"})
            con.execute(
                "INSERT INTO oem_imports(line,kind,filename,md5,inserted,skipped,batch,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (line, kind, source or "", md5, inserted, len(errors), batch, _now()))
            if source:
                con.execute("INSERT OR REPLACE INTO oem_settings(key,value) VALUES(?,?)",
                            (f"last_{kind}_file:{line}", source))
            con.commit()
        finally:
            con.close()
        return {"inserted": inserted, "skipped": len(errors), "errors": errors[:50],
                "batch": batch, "line": line, "source": source, "md5": md5,
                "shared": shared}

    def import_file(self, kind: str, line: str, filename: str) -> dict:
        """从 oem_cfg_data/<line>/<filename> 导入（任选文件）"""
        path = self._safe_csv(line, filename)
        with open(path, "rb") as f:
            content = f.read()
        res = self.import_csv(kind, content, batch=f"DIR-{line}-{datetime.now():%Y%m%d}",
                              line=line, source=path.name)
        res["source"] = str(path)
        return res

    def import_from_dir(self, kind: str, line: str) -> dict:
        """固定文件名导入：sn_pool.csv / mac_pool.csv"""
        return self.import_file(kind, line, POOL_FILES[kind if kind in POOL_FILES else "sn"])

    # ------------------------------------------------------------------ #
    def list_pool(self, kind: str, q: str = "", status: str = "", page: int = 1,
                  page_size: int = 20, line: str = "SE13", batch: str = "") -> dict:
        table, col = ("oem_sn_pool", "sn0") if kind == "sn" else ("oem_mac_pool", "mac0")
        line = line if line in LINES else "SE13"
        self.ensure_tables()
        con = self._db()
        try:
            self._cleanup_expired(con)
            con.commit()
            where, args = ["line = ?"], [line]
            if q:
                other = "sn1" if kind == "sn" else "mac1"
                where.append(f"({col} LIKE ? OR {other} LIKE ?)")
                args += [f"%{q}%", f"%{q}%"]
            if status in ("unused", "reserved", "burning", "used", "failed"):
                where.append("status = ?")
                args.append(status)
            if batch:
                where.append("batch = ?")
                args.append(batch)
            wsql = " WHERE " + " AND ".join(where)
            total = con.execute(f"SELECT COUNT(*) FROM {table}{wsql}", args).fetchone()[0]
            counts = {r["status"]: r["c"] for r in con.execute(
                f"SELECT status, COUNT(*) c FROM {table}{wsql} GROUP BY status", args)}
            items = [dict(r) for r in con.execute(
                f"SELECT * FROM {table}{wsql} ORDER BY id DESC LIMIT ? OFFSET ?",
                args + [page_size, (page - 1) * page_size])]
            # 同一编号可能被别的产品线烧掉（跨线共享时本行也会被同步成 used），
            # 这里回查绑定表，让页面能看到「是哪条产品线用的、烧在哪台设备上」
            if items:
                keys = [it.get(col) for it in items if it.get(col)]
                if keys:
                    marks = ",".join("?" for _ in keys)
                    bind_rows = con.execute(
                        f"SELECT {col}, line, product, device_ip, test_id, burned_at FROM oem_bindings "
                        f"WHERE {col} IN ({marks}) AND result IN ('pass','fail','burned') "
                        f"ORDER BY id", keys).fetchall()
                    used_map = {r[col]: dict(r) for r in bind_rows}   # 后出现的覆盖，取最后一次
                    for it in items:
                        b = used_map.get(it.get(col))
                        if b:
                            it["used_line"] = b["line"]
                            it["used_product"] = b.get("product") or b["line"]
                            it["used_device_ip"] = b["device_ip"]
                            it["used_test_id"] = b["test_id"]
            # 批次汇总：不受 batch 过滤影响，否则选中一个批次后下拉只剩它自己；
            # 空批次（历史数据）不列出，避免与「全部批次」的取值冲突
            batches = [{"batch": r["batch"], "total": r["c"], "unused": r["u"]}
                       for r in con.execute(
                           f"SELECT batch, COUNT(*) c, "
                           f"SUM(CASE WHEN status='unused' THEN 1 ELSE 0 END) u "
                           f"FROM {table} WHERE line=? AND batch != '' GROUP BY batch "
                           f"ORDER BY MAX(id) DESC LIMIT 200", (line,))]
            return {"total": total, "page": page, "page_size": page_size,
                    "items": items, "counts": counts, "line": line,
                    "batches": batches}
        finally:
            con.close()

    def reserve(self, kind: str, ids: List[int]) -> dict:
        table = "oem_sn_pool" if kind == "sn" else "oem_mac_pool"
        ids = [int(i) for i in (ids or [])]
        if not ids:
            raise ValueError("ids 不能为空")
        token = uuid.uuid4().hex
        self.ensure_tables()
        con = self._db()
        try:
            con.execute("BEGIN IMMEDIATE")
            self._cleanup_expired(con)
            marks = ",".join("?" for _ in ids)
            # 同一编号可能同时存在于多个产品线号池，占用前先确认没被别的线用掉
            key_col = "sn0" if table == "oem_sn_pool" else "mac0"
            for r in con.execute(
                    f"SELECT id,{key_col} AS v FROM {table} WHERE id IN ({marks})", ids).fetchall():
                conflict = con.execute(
                    f"SELECT line, status FROM {table} WHERE {key_col}=? AND id<>? "
                    "AND status IN ('reserved','burning','used') LIMIT 1", (r["v"], r["id"])).fetchone()
                if conflict:
                    con.rollback()
                    raise ValueError(f"{r['v']} 已在 {conflict['line']} 使用/占用，请换号")
            cur = con.execute(
                f"UPDATE {table} SET status='reserved', reserve_token=?, reserved_at=? "
                f"WHERE status='unused' AND id IN ({marks})",
                [token, _now()] + ids)
            if cur.rowcount != len(ids):
                con.rollback()
                raise ValueError("部分号已被占用，请刷新后重选")
            con.commit()
            return {"token": token, "kind": kind, "ids": ids}
        finally:
            con.close()

    def release(self, kind: str, ids: List[int], token: str = "") -> dict:
        table = "oem_sn_pool" if kind == "sn" else "oem_mac_pool"
        if not ids:
            return {"released": 0}
        self.ensure_tables()
        con = self._db()
        try:
            marks = ",".join("?" for _ in ids)
            sql = (f"UPDATE {table} SET status='unused', reserve_token=NULL, reserved_at=NULL "
                   f"WHERE status='reserved' AND id IN ({marks})")
            args = list(ids)
            if token:
                sql += " AND reserve_token=?"
                args.append(token)
            cur = con.execute(sql, args)
            con.commit()
            return {"released": cur.rowcount}
        finally:
            con.close()

    # ------------------------------------------------------------------ #
    def _release_claim(self, sn_rows, mac_rows, token: str, keep_status: str = "unused") -> None:
        """释放 burn 认领（早退路径用），按 token 覆盖本线与跨线被认领的行。"""
        if not token:
            return
        con = self._db()
        try:
            for table in ("oem_sn_pool", "oem_mac_pool"):
                con.execute(
                    f"UPDATE {table} SET status=?, reserve_token=NULL, reserved_at=NULL "
                    "WHERE reserve_token=? AND status='burning'", (keep_status, token))
            con.commit()
        finally:
            con.close()

    def _ensure_burn_script(self, ssh: SSHClient, line: str = "SE13") -> str:
        remote = "/tmp/burn_oem.sh"
        # 按产品线取脚本：SM13 目录存在时优先用它，便于后续替换成 SM13 专用脚本
        candidates = [Config.DATA_DIR / f"{line}_test_files" / "burn_oem.sh",
                      Config.DATA_DIR / "SE13_test_files" / "burn_oem.sh"]
        local = next((p for p in candidates if p.exists()), None)
        if not local:
            raise RuntimeError(f"本地缺少烧录脚本: {candidates[0]}")
        if not ssh.upload_file(str(local), remote):
            raise RuntimeError("上传 burn_oem.sh 失败")
        ssh.exec_cmd(f"chmod +x {remote}", timeout=10)
        return remote

    def _burn_field(self, ssh: SSHClient, script: str, name: str, value: str) -> dict:
        # 字段名必须为字母/数字/下划线；值统一 shell 引用，防止命令注入
        if not _SHELL_NAME_RE.fullmatch(name or ""):
            raise ValueError(f"非法字段名: {name!r}（仅允许字母、数字、下划线）")
        # 型号类字段额外做白名单校验
        if name in ("MODULE_TYPE", "DTS_TYPE") and not _TYPE_VALUE_RE.fullmatch(str(value or "")):
            raise ValueError(f"{name} 取值非法: {value!r}（仅允许字母、数字、点、下划线、连字符）")
        cmd = f"{script} {name} {shlex.quote(str(value))}"
        stdout, stderr, code = ssh.exec_cmd(
            cmd, timeout=90, sudo=True, sudo_password="linaro")
        out = (stdout or "") + "\n" + (stderr or "")
        return {"field": name, "ok": "QA_PASS_OEM" in out, "code": code,
                "tail": out.strip()[-600:]}

    def link_pending_binding(self, device_ip: str, test_id: str, max_age_hours: int = 4) -> int:
        """把刚烧录、尚未关联 test_id 的绑定记录挂到本次测试上。

        烧录发生在建测试之前，前端拿不到 test_id，因此在 create_test 时回填。
        只关联 max_age_hours 内最近一条「烧录成功」的绑定，避免挂错。
        """
        if not device_ip or not test_id:
            return 0
        from datetime import datetime as _dt, timedelta as _td
        cutoff = (_dt.now() - _td(hours=max_age_hours)).isoformat(timespec="seconds")
        self.ensure_tables()
        con = self._db()
        try:
            row = con.execute(
                "SELECT id FROM oem_bindings WHERE device_ip=? "
                "AND (test_id IS NULL OR test_id='') "
                "AND datetime(burned_at) >= datetime(?) "
                "AND result='pass' ORDER BY id DESC LIMIT 1", (device_ip, cutoff)).fetchone()
            if not row:
                return 0
            con.execute("UPDATE oem_bindings SET test_id=? WHERE id=?", (test_id, row["id"]))
            con.commit()
            return 1
        finally:
            con.close()

    def _is_local_ip(self, ip: str) -> bool:
        """判断目标 IP 是不是平台自己（本机/回环）。

        burn 会通过 SSH 在目标上跑烧录脚本，若目标是平台自身，会把平台所在盒子的
        OEM 区（/dev/mmcblk0boot1）当被测板烧掉——必须拦死。
        """
        ip = (ip or "").strip()
        if ip in ("127.0.0.1", "localhost", "::1"):
            return True
        try:
            import socket as _socket
            if _socket.gethostbyname(_socket.gethostname()) == ip:
                return True
        except Exception:
            pass
        try:
            import re as _re
            import subprocess as _sp
            out = _sp.run(["ip", "-4", "-o", "addr"], capture_output=True, text=True, timeout=5).stdout
            for m in _re.finditer(r"inet (\d+\.\d+\.\d+\.\d+)", out):
                if m.group(1) == ip:
                    return True
        except Exception:
            pass
        return False

    def burn(self, req: dict) -> dict:
        device_ip = (req.get("device_ip") or "").strip()
        if not device_ip:
            raise ValueError("device_ip 不能为空")
        if self._is_local_ip(device_ip):
            raise ValueError(
                f"拒绝烧录：{device_ip} 是平台自身地址。"
                "烧录会改写目标设备的 OEM 区，请填写被测板的 IP")
        rules = self.rules()
        ptype = str(req.get("product_type") or "")
        pdef = next((p for p in rules.get("product_types", []) if p.get("code") == ptype), None)
        if not pdef:
            raise ValueError(f"未知产品类型: {ptype}")
        line = pdef.get("line") or "SE13"
        is_se13 = line.upper() == "SE13"

        module_type = (req.get("module_type") or pdef.get("module_type") or "").strip()
        if not module_type:
            raise ValueError("MODULE_TYPE 不能为空（SM13 请手工填写）")
        dts_type = (req.get("dts_type") or rules.get("default_dts") or "").strip()
        if not dts_type:
            raise ValueError("DTS_TYPE 不能为空")
        if not _TYPE_VALUE_RE.fullmatch(module_type):
            raise ValueError(f"MODULE_TYPE 取值非法: {module_type!r}（仅允许字母、数字、点、下划线、连字符）")
        if not _TYPE_VALUE_RE.fullmatch(dts_type):
            raise ValueError(f"DTS_TYPE 取值非法: {dts_type!r}（仅允许字母、数字、点、下划线、连字符）")

        sn_ids = [int(i) for i in (req.get("sn_ids") or [])]
        mac_ids = [int(i) for i in (req.get("mac_ids") or [])]
        manual_ds = str(req.get("manual_device_sn") or "").strip()
        if not sn_ids and manual_ds:
            if not is_se13:
                raise ValueError("手输 DEVICE_SN 仅支持 SE13")
            sn_ids = [self._ensure_manual_sn_row(line, manual_ds)]
        if not sn_ids:
            raise ValueError("SN 不能为空，请先在号池中选择 Device SN，或手输 SE13 DEVICE_SN")
        if not mac_ids and not is_se13:
            raise ValueError("MAC 不能为空，请先在号池中选择")
        if len(sn_ids) != 1 or len(mac_ids) > 1:
            raise ValueError("每次烧录仅支持 1 个 SN 和最多 1 个 MAC")
        if not is_se13 and len(mac_ids) != 1:
            raise ValueError("每次烧录仅支持 1 个 MAC")
        test_id = req.get("test_id") or ""
        operator = req.get("operator") or ""
        token = req.get("reserve_token") or ""

        self.ensure_tables()
        burn_token = uuid.uuid4().hex
        con = self._db()
        try:
            # 占号必须原子：校验 + 认领放在同一事务里，否则两个产品线可能同时选中同一编号
            con.execute("BEGIN IMMEDIATE")
            self._cleanup_expired(con)
            marks = ",".join("?" for _ in sn_ids)
            sn_rows = con.execute(
                f"SELECT * FROM oem_sn_pool WHERE id IN ({marks}) AND line=?", sn_ids + [line]).fetchall()
            if mac_ids:
                marks = ",".join("?" for _ in mac_ids)
                mac_rows = con.execute(
                    f"SELECT * FROM oem_mac_pool WHERE id IN ({marks}) AND line=?",
                    mac_ids + [line]).fetchall()
            else:
                mac_rows = []
            if len(sn_rows) != len(sn_ids) or len(mac_rows) != len(mac_ids):
                raise ValueError(f"所选 SN/MAC 不属于产品线 {line} 或不存在")
            for r in list(sn_rows) + list(mac_rows):
                if r["status"] == "used":
                    raise ValueError("所选号已被使用，请刷新重选")
                if r["status"] == "burning":
                    raise ValueError("所选号正在烧录中，请勿重复提交")
                if r["status"] == "reserved" and token and r["reserve_token"] != token:
                    raise ValueError("占用令牌不匹配，请刷新重选")

            # 跨产品线冲突：同一编号在别的线已使用/占用/烧录中 -> 拒绝，避免两台设备同号
            for table, col, rows in (("oem_sn_pool", "sn0", sn_rows),
                                     ("oem_mac_pool", "mac0", mac_rows)):
                for r in rows:
                    other = con.execute(
                        f"SELECT line, status FROM {table} WHERE {col}=? AND line<>? "
                        "AND status IN ('used','reserved','burning') LIMIT 1",
                        (r[col], line)).fetchone()
                    if other:
                        raise ValueError(
                            f"{r[col]} 已在 {other['line']} {_STATUS_CN.get(other['status'], other['status'])}，"
                            "不能重复烧录")

            # 认领：本线所选行 + 其它线同号的未使用行都标记 burning（烧录中不受占用 TTL 回收）
            claimed_at = _now()
            claim_sets = [("oem_sn_pool", "sn0", sn_ids, sn_rows)]
            if mac_ids:
                claim_sets.append(("oem_mac_pool", "mac0", mac_ids, mac_rows))
            for table, col, ids, rows in claim_sets:
                marks = ",".join("?" for _ in ids)
                con.execute(
                    f"UPDATE {table} SET status='burning', reserve_token=?, reserved_at=? "
                    f"WHERE id IN ({marks})", [burn_token, claimed_at] + ids)
                for r in rows:
                    con.execute(
                        f"UPDATE {table} SET status='burning', reserve_token=?, reserved_at=? "
                        f"WHERE {col}=? AND line<>? AND status='unused'",
                        (burn_token, claimed_at, r[col], line))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

        sn = sn_rows[0]
        mac = mac_rows[0] if mac_rows else None
        fields = build_burn_fields(
            line, sn, mac, pdef, rules, ptype, module_type, dts_type)

        results, success, message = [], False, ""
        identity_result = None
        ssh = SSHClient()
        try:
            if not ssh.connect(device_ip, user="linaro", password="linaro", timeout=10):
                raise RuntimeError(f"SSH 连接 {device_ip} 失败")
            script = self._ensure_burn_script(ssh, line)

            # SE13 不写 MAC，必须保留板端出厂 MAC；MAC0 为空/全零属于异常板，
            # 不能继续烧录（否则会把没有 MAC 的板放行到接口测试）。
            existing = None
            if is_se13 or not req.get("force"):
                existing, read_ok = self._read_oem_fields_ex(ssh)
            if is_se13:
                if not read_ok:
                    self._release_claim(sn_rows, mac_rows, burn_token, keep_status="unused")
                    return {
                        "success": False,
                        "code": "oem_read_failed",
                        "message": "读取 SE13 板端 OEM 失败，无法确认出厂 MAC，已取消烧录",
                    }
                mac0 = self._normalize_mac(existing.get("MAC0", ""))
                if len(mac0) != 12 or mac0 == "000000000000":
                    self._release_claim(sn_rows, mac_rows, burn_token, keep_status="unused")
                    return {
                        "success": False,
                        "code": "mac_missing",
                        "existing_mac0": existing.get("MAC0", ""),
                        "message": (
                            f"SE13 板端 MAC0 无效（{existing.get('MAC0') or '空'}）："
                            "本流程不写 MAC，请先修复/恢复出厂 MAC 后再烧录"),
                    }

            # 防重复烧录：板上已有 SN 时默认拦截，需前端显式 force。
            # SE13 不写 SN/MAC0/MAC1，已有 SN 不算冲突，只检查 DEVICE_SN。
            if not req.get("force") and existing is not None:
                existing_sn = (existing.get("SN") or "").strip()
                existing_sn1 = (existing.get("DEVICE_SN") or "").strip()
                conflict = existing_sn1 if is_se13 else (existing_sn or existing_sn1)
                if conflict:
                    # 已占号要原样释放（含跨产品线认领的行），否则该号会被 burning 卡住
                    self._release_claim(sn_rows, mac_rows, burn_token, keep_status="unused")
                    return {
                        "success": False,
                        "code": "already_burned",
                        "existing_sn": existing_sn,
                        "existing_sn1": existing_sn1,
                        "message": (f"该设备已烧录过 DEVICE_SN（{existing_sn1 or '-'}），"
                                    f"请确认是否换板；如确需重烧，请勾选「允许重新烧录」"
                                    if is_se13 else
                                    f"该设备已烧录过 SN（{existing_sn or '-'} / {existing_sn1 or '-'}），"
                                    f"请确认是否换板；如确需重烧，请勾选「允许重新烧录」"),
                    }

            for name, value in fields:
                r = self._burn_field(ssh, script, name, str(value))
                results.append(r)
                if not r["ok"]:
                    message = f"烧录 {name} 失败"
                    break
            success = all(r["ok"] for r in results) and len(results) == len(fields)
            if success:
                message = "全部字段烧录并回读校验通过"

            # SE13：烧录完成后读取板上实际 SN/Device SN/MAC，按 Device SN 上传 IDH
            identity_item = None
            if success and is_se13:
                try:
                    from . import idh_service
                    actual = self._read_oem_fields(ssh)
                    ds = (actual.get("DEVICE_SN") or sn["sn1"] or "").strip()
                    item = {"device_sn": ds}
                    for key, target in (("SN", "sn"), ("MAC0", "mac0"), ("MAC1", "mac1")):
                        v = (actual.get(key) or "").strip()
                        if v:
                            item[target] = v
                    identity_item = item
                    idh_service.record_device_identity(
                        ds, item.get("sn", ""), item.get("mac0", ""),
                        item.get("mac1", ""), source="oem_burn")
                    identity_result = idh_service.upload_identity(
                        [item], req.get("wo_no", ""), req.get("test_code", ""))
                except Exception as e:
                    conflict = idh_service._is_identity_conflict(e) if "idh_service" in locals() else False
                    # 未配置产测码时不入队，避免产生永远补传不了的记录
                    if "产测码" in str(e):
                        identity_result = {"error": str(e)}
                    elif identity_item:
                        try:
                            idh_service._enqueue_identity(
                                [identity_item], req.get("wo_no", ""),
                                req.get("test_code", ""), str(e), blocked=conflict)
                            identity_result = {"queued": True, "blocked": conflict,
                                               "error": str(e)}
                        except Exception as e2:
                            identity_result = {"error": f"{e}; {e2}"}
                    else:
                        identity_result = {"error": str(e)}
            else:
                identity_result = None
        except Exception as e:
            message = str(e)
            logger.error(f"OEM 烧录异常: {e}")
        finally:
            try:
                ssh.close()
            except Exception:
                pass

        con = self._db()
        try:
            if success:
                now = _now()
                # 同一 SN/MAC 可能在其它产品线号池各有一行，本线烧录成功后一并置 used，
                # 否则另一条产线还能把同一个编号烧到第二台设备上（含他线此前 failed 的行）
                for r in sn_rows:
                    con.execute("UPDATE oem_sn_pool SET status='used', used_at=?, reserve_token=NULL, "
                                "reserved_at=NULL, test_id=?, device_ip=? "
                                "WHERE sn0=? AND status<>'used'",
                                (now, test_id, device_ip, r["sn0"]))
                for r in mac_rows:
                    if is_se13:
                        # SE13 不烧 MAC，选择 MAC 只为占位；成功后释放，避免浪费号池
                        con.execute("UPDATE oem_mac_pool SET status='unused', used_at=NULL, "
                                    "reserve_token=NULL, reserved_at=NULL WHERE id=?", (r["id"],))
                        con.execute("UPDATE oem_mac_pool SET status='unused', used_at=NULL, "
                                    "reserve_token=NULL, reserved_at=NULL "
                                    "WHERE mac0=? AND reserve_token=?", (r["mac0"], burn_token))
                    else:
                        con.execute("UPDATE oem_mac_pool SET status='used', used_at=?, reserve_token=NULL, "
                                    "reserved_at=NULL, test_id=?, device_ip=? "
                                    "WHERE mac0=? AND status<>'used'",
                                    (now, test_id, device_ip, r["mac0"]))
            else:
                # 烧录失败：本线行标记 failed 交人工重试，其它线只是被本次认领占住，恢复 unused
                for r in sn_rows:
                    con.execute("UPDATE oem_sn_pool SET status='failed', reserve_token=NULL, "
                                "reserved_at=NULL WHERE id=?", (r["id"],))
                    con.execute("UPDATE oem_sn_pool SET status='unused', reserve_token=NULL, "
                                "reserved_at=NULL WHERE sn0=? AND reserve_token=?",
                                (r["sn0"], burn_token))
                for r in mac_rows:
                    if is_se13:
                        con.execute("UPDATE oem_mac_pool SET status='unused', reserve_token=NULL, "
                                    "reserved_at=NULL WHERE id=?", (r["id"],))
                        con.execute("UPDATE oem_mac_pool SET status='unused', reserve_token=NULL, "
                                    "reserved_at=NULL WHERE mac0=? AND reserve_token=?",
                                    (r["mac0"], burn_token))
                    else:
                        con.execute("UPDATE oem_mac_pool SET status='failed', reserve_token=NULL, "
                                    "reserved_at=NULL WHERE id=?", (r["id"],))
                        con.execute("UPDATE oem_mac_pool SET status='unused', reserve_token=NULL, "
                                    "reserved_at=NULL WHERE mac0=? AND reserve_token=?",
                                    (r["mac0"], burn_token))

            if results:
                con.execute(
                    "INSERT INTO oem_bindings(line,sn0,sn1,mac0,mac1,product_type,module_type,dts_type,"
                    "hw_version,product,chip,vender,test_id,device_ip,operator,burned_at,result,message,batch) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (line, sn["sn0"], sn["sn1"],
                     "" if is_se13 else mac["mac0"], "" if is_se13 else mac["mac1"],
                     ptype, module_type, dts_type,
                     pdef.get("hw_version", "V1.0"), pdef.get("product", "SE13"),
                     pdef.get("chip", "CV84X6"), rules.get("fixed", {}).get("vender", "SOPHGO"),
                     test_id, device_ip, operator, _now(), "pass" if success else "fail", message,
                     (sn["batch"] or "") if "batch" in sn.keys() else ""))
            con.commit()
        finally:
            con.close()

        return {"success": success, "message": message, "line": line, "device_ip": device_ip,
                "identity": identity_result,
                "sn0": sn["sn0"], "sn1": sn["sn1"],
                "mac0": mac["mac0"] if mac else "", "mac1": mac["mac1"] if mac else "",
                "product_type": ptype, "module_type": module_type, "dts_type": dts_type,
                "fields": results}

    def _read_oem_fields_ex(self, ssh: SSHClient) -> tuple[dict, bool]:
        """读取 OEMconfig.ini，返回 ({KEY: value}, read_ok)。

        read_ok=True 要求命令退出 0 且至少解析到一个 OEM 字段；
        文件缺失/为空/命令失败返回 read_ok=False，用于区分“读到空白”和“读取失败”。
        """
        import re as _re
        out, _, code = ssh.exec_cmd(
            "/usr/sbin/read_oem.sh >/dev/null 2>&1; "
            "test -s /factory/OEMconfig.ini && cat /factory/OEMconfig.ini",
            timeout=20, sudo=True, sudo_password="linaro")
        fields = {}
        for line in (out or "").splitlines():
            m = _re.match(r"^\s*(\w+)\s*=\s*(.*)$", line)
            if m:
                fields[m.group(1)] = m.group(2).strip()
        return fields, bool(code == 0 and fields)

    def _read_oem_fields(self, ssh: SSHClient) -> dict:
        """读取板上 OEMconfig.ini，返回 {KEY: value}"""
        return self._read_oem_fields_ex(ssh)[0]

    def clear_autotftp_marker(self, device_ip: str, timeout: int = 10) -> dict:
        """清除 U-Boot 自动 TFTP 完成标记（boot1 block1 的 ATFT）。

        SM13 产测按设计每轮都要刷机：任务启动时清掉标记，重启后 U-Boot 才会
        重新拉 oem_<IP>.bin + 全量固件。
        """
        if not device_ip:
            raise ValueError("device_ip 不能为空")
        ssh = SSHClient()
        try:
            if not ssh.connect(device_ip, user="linaro", password="linaro",
                               timeout=max(1, int(timeout or 10))):
                return {"ok": False, "ip": device_ip,
                        "error": f"SSH 连接 {device_ip} 失败"}
            cmd = ("echo 0 > /sys/block/mmcblk0boot1/force_ro; "
                   "dd if=/dev/zero of=/dev/mmcblk0boot1 bs=512 seek=1 "
                   "count=1 conv=notrunc 2>/dev/null; sync; "
                   "echo 1 > /sys/block/mmcblk0boot1/force_ro; "
                   "dd if=/dev/mmcblk0boot1 bs=512 skip=1 count=1 "
                   "2>/dev/null | xxd -l 8")
            out, err, code = ssh.exec_cmd(cmd, timeout=25, sudo=True,
                                          sudo_password="linaro")
            text = (out or "").replace(" ", "")
            ok = code == 0 and "54465441" not in text
            return {"ok": ok, "ip": device_ip,
                    "marker": " ".join((out or "").split())[:80],
                    "exit": code, "stderr": (err or "")[:120]}
        finally:
            ssh.close()

    def burn_device_sn(self, device_ip: str, device_sn: str, line: str = "SE13",
                       product_type: str = "", module_type: str = "",
                       dts_type: str = "", product: str = "", chip: str = "",
                       hw_version: str = "", force: bool = True,
                       timeout: int = 10) -> dict:
        """把本轮领到的 Device SN 写进板端 OEM 区（接口循环自用，不占号池）。

        场景：SE13 接口循环按产测码领到 Device SN 后，必须先把该号写到板上再
        校验/测试；板上旧值不同时（force=True）直接覆盖。只写 DEVICE_SN 与产品
        字段，不写 SN0/MAC0/MAC1，不触发 TFTP、不重启、不刷机。
        """
        ip = str(device_ip or "").strip()
        ds = str(device_sn or "").strip()
        if not ip:
            raise ValueError("device_ip 不能为空")
        if not ds:
            raise ValueError("device_sn 不能为空")
        line = (line or "SE13").upper()
        if line != "SE13":
            # 其它产品线走完整 burn()（需要 SN0/MAC），不在循环里隐式烧录
            raise ValueError("burn_device_sn 仅支持 SE13")
        rules = self.rules()
        ptype = str(product_type or "").strip()
        pdef = next((p for p in rules.get("product_types", [])
                     if p.get("code") == ptype), None)
        if not ptype:
            ptype = next((p.get("code") for p in rules.get("product_types", [])
                          if (p.get("line") or "SE13").upper() == "SE13"), "")
        pdef = pdef or {"product": product or "SE13", "chip": chip or "CV84X6",
                        "hw_version": hw_version or "V1.0"}
        module_type = str(module_type or pdef.get("module_type") or "").strip()
        dts_type = str(dts_type or rules.get("default_dts") or "").strip()
        product = str(product or pdef.get("product") or "SE13")
        chip = str(chip or pdef.get("chip") or "CV84X6")
        hw_version = str(hw_version or pdef.get("hw_version") or "V1.0")

        ssh = SSHClient()
        try:
            if not ssh.connect(ip, user="linaro", password="linaro",
                               timeout=max(1, int(timeout or 10))):
                return {"ok": False, "code": "ssh_failed", "device_sn": ds,
                        "message": f"SSH 连接 {ip} 失败"}
            script = self._ensure_burn_script(ssh, line)
            existing, read_ok = self._read_oem_fields_ex(ssh)
            current = str((existing or {}).get("DEVICE_SN") or "").strip()
            if not read_ok:
                return {"ok": False, "code": "oem_read_failed", "device_sn": ds,
                        "message": "读取板端 OEM 失败，拒绝烧写 DEVICE_SN"}
            if current.upper() == ds.upper():
                return {"ok": True, "skipped": True, "device_sn": ds,
                        "existing_device_sn": current,
                        "message": f"板端 DEVICE_SN 已是 {ds}，跳过烧写"}
            if current and not force:
                return {"ok": False, "code": "already_burned", "device_sn": ds,
                        "existing_device_sn": current,
                        "message": f"板端已有 DEVICE_SN {current}，未允许覆盖"}

            fields = [
                ("PRODUCT", product),
                ("VENDER", rules.get("fixed", {}).get("vender", "SOPHGO")),
                ("CHIP", chip),
                ("HW_VERSION", hw_version),
                ("PRODUCT_TYPE", ptype),
                ("MODULE_TYPE", module_type),
                ("DTS_TYPE", dts_type),
                ("SN1", ds),
                ("INTERFACE_FLAG", "0x00"),
            ]
            results = []
            for name, value in fields:
                if not str(value or "").strip():
                    if name in ("MODULE_TYPE", "DTS_TYPE", "PRODUCT_TYPE"):
                        return {"ok": False, "code": "missing_field",
                                "device_sn": ds,
                                "message": f"{name} 为空，拒绝烧写 DEVICE_SN"}
                    continue
                r = self._burn_field(ssh, script, name, str(value))
                results.append(r)
                if not r.get("ok"):
                    return {"ok": False, "code": "burn_failed", "device_sn": ds,
                            "field": name, "results": results,
                            "message": f"烧写 {name} 失败: {r.get('message') or r.get('stderr') or ''}"[:200]}
            # 回读校验：必须是本轮领到的 Device SN
            after, after_ok = self._read_oem_fields_ex(ssh)
            got = str((after or {}).get("DEVICE_SN") or "").strip()
            if not after_ok or got.upper() != ds.upper():
                return {"ok": False, "code": "verify_failed", "device_sn": ds,
                        "existing_device_sn": got, "results": results,
                        "message": f"烧写后回读 DEVICE_SN={got or '空'}，与期望 {ds} 不一致"}
            return {"ok": True, "skipped": False, "device_sn": ds,
                    "previous_device_sn": current,
                    "message": f"已烧写 DEVICE_SN={ds}（原值 {current or '空'}）并回读校验通过"}
        finally:
            try:
                ssh.close()
            except Exception:
                pass

    def read_device_oem(self, device_ip: str, timeout: int = 10,
                        require_fields: bool = False,
                        exec_timeout: float = 0) -> dict:
        """读取设备当前 OEM 信息（用于烧录前防重复校验）。

        timeout 只控制 SSH 建连超时；接口循环用 5 秒做探测。
        require_fields=True 时，OEM 文件为空/完全不可解析会抛 OemReadError，
        让调用方把「读取失败」和「内容不一致」分开处理。
        返回里的 read_ok 表示“确实读到了可解析的 OEM 内容”。
        """
        if not device_ip:
            raise ValueError("device_ip 不能为空")
        ssh = SSHClient()
        budget_started = False
        t_budget = time.monotonic()
        try:
            if not ssh.connect(device_ip, user="linaro", password="linaro",
                               timeout=max(1, int(timeout or 10))):
                raise OemReadError(f"SSH 连接 {device_ip} 失败")
            if exec_timeout:
                remaining = float(exec_timeout) - (time.monotonic() - t_budget)
                if remaining <= 0.1:
                    raise OemReadError(
                        f"读取 {device_ip} OEM 超时（总预算 {exec_timeout}s）")
                if hasattr(ssh, "begin_step_budget"):
                    # 停止/恢复后台校验用：SSH 建连 + 读 OEM 命令总预算收紧
                    ssh.begin_step_budget(remaining)
                    budget_started = True
            f, read_ok = self._read_oem_fields_ex(ssh)
            if require_fields and not read_ok:
                raise OemReadError(
                    f"读取 {device_ip} OEM 失败：/factory/OEMconfig.ini 为空或不可解析")
            return {
                "device_ip": device_ip,
                "read_ok": read_ok,
                "sn0": f.get("SN", ""), "sn1": f.get("DEVICE_SN", ""),
                "mac0": f.get("MAC0", ""), "mac1": f.get("MAC1", ""),
                "product_type": f.get("PRODUCT_TYPE", ""),
                "module_type": f.get("MODULE_TYPE", ""),
                "dts_type": f.get("DTS_TYPE", ""),
            }
        finally:
            if budget_started and hasattr(ssh, "end_step_budget"):
                try:
                    ssh.end_step_budget()
                except Exception:
                    pass
            try:
                ssh.close()
            except Exception:
                pass

    def switch_dts(self, device_ip: str, dts_type: str) -> dict:
        if not device_ip or not dts_type:
            raise ValueError("device_ip / dts_type 不能为空")
        ssh = SSHClient()
        try:
            if not ssh.connect(device_ip, user="linaro", password="linaro", timeout=10):
                raise RuntimeError(f"SSH 连接 {device_ip} 失败")
            # 复测常见场景：板上 DTS 已经是目标值，直接跳过写 eMMC，
            # 避免设备忙时 burn_oem.sh 偶发校验失败。
            try:
                current = (self._read_oem_fields(ssh).get("DTS_TYPE") or "").strip()
            except Exception:
                current = ""
            if current and current == dts_type.strip():
                return {"success": True, "dts_type": dts_type,
                        "output": f"DTS 已是 {dts_type}，跳过切换"}

            script = self._ensure_burn_script(ssh)
            r = self._burn_field(ssh, script, "DTS_TYPE", dts_type)
            if not r["ok"]:
                # 偶发失败（eMMC 忙/读回抖动）重试一次
                time.sleep(1.0)
                r = self._burn_field(ssh, script, "DTS_TYPE", dts_type)
            return {"success": r["ok"], "dts_type": dts_type, "output": r["tail"]}
        finally:
            try:
                ssh.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ #
    def mark_used_from_loop(self, *, line: str, sn0: str = "", sn1: str = "",
                            mac0: str = "", mac1: str = "",
                            product_fields: dict | None = None,
                            device_ip: str = "", test_id: str = "",
                            batch: str = "", result: str = "burned") -> dict:
        """接口循环生成 OEM 并确认写入后回写号池与绑定表。

        资源模块「OEM 数据」显示 unused / 无使用时间 / 无归属型号，根因就是
        接口循环只生成 oem_<IP>.bin，从不写 oem_sn_pool / oem_bindings。
        """
        line = line if line in LINES else "SE13"
        pf = product_fields or {}
        key = str(sn1 or sn0 or "").strip()
        if not key:
            return {"ok": False, "message": "缺少 SN"}
        now = _now()
        is_se13 = str(line).upper() == "SE13"
        self.ensure_tables()
        con = self._db()
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT id FROM oem_sn_pool WHERE line=? AND (sn1=? OR sn0=?) LIMIT 1",
                (line, key, key)).fetchone()
            if row:
                con.execute(
                    "UPDATE oem_sn_pool SET status='used', used_at=COALESCE(used_at, ?), "
                    "reserve_token=NULL, reserved_at=NULL WHERE id=?",
                    (now, row["id"]))
            else:
                con.execute(
                    "INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch,used_at) "
                    "VALUES(?,?,?,'used',?,?)",
                    (line, str(sn0 or key), key, batch, now))
            mk = str(mac0 or mac1 or "").strip()
            if mk and not is_se13:
                mrow = con.execute(
                    "SELECT id FROM oem_mac_pool WHERE line=? AND (mac0=? OR mac1=?) LIMIT 1",
                    (line, mk, mk)).fetchone()
                if mrow:
                    con.execute(
                        "UPDATE oem_mac_pool SET status='used', used_at=COALESCE(used_at, ?), "
                        "reserve_token=NULL, reserved_at=NULL WHERE id=?",
                        (now, mrow["id"]))
                else:
                    con.execute(
                        "INSERT INTO oem_mac_pool(line,mac0,mac1,status,batch,used_at) "
                        "VALUES(?,?,?,'used',?,?)",
                        (line, str(mac0 or mk), str(mac1 or mk), batch, now))
            exists = None
            if test_id:
                exists = con.execute(
                    "SELECT id FROM oem_bindings WHERE test_id=? AND sn1=? LIMIT 1",
                    (test_id, key)).fetchone()
            if exists:
                con.execute(
                    "UPDATE oem_bindings SET result=?, device_ip=?, burned_at=? WHERE id=?",
                    (result, device_ip, now, exists["id"]))
            else:
                con.execute(
                    "INSERT INTO oem_bindings(line,sn0,sn1,mac0,mac1,product_type,module_type,"
                    "dts_type,hw_version,product,chip,vender,test_id,device_ip,operator,"
                    "burned_at,result,message,batch) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (line, str(sn0 or key), key,
                     "" if is_se13 else str(mac0 or ""),
                     "" if is_se13 else str(mac1 or ""),
                     str(pf.get("product_type") or ""), str(pf.get("module_type") or ""),
                     str(pf.get("dts_type") or ""), str(pf.get("hw_version") or ""),
                     str(pf.get("product") or line), str(pf.get("chip") or ""),
                     str(pf.get("vender") or "SOPHGO"), test_id, device_ip, "interface_loop",
                     now, result, "", batch))
            con.commit()
            return {"ok": True, "sn": key, "line": line}
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def update_binding_result(self, *, test_id: str = "", device_sn: str = "",
                              result: str = "pass") -> int:
        """测试结束：把绑定记录结果从 burned 更新为 pass/fail（按 test_id，退化按 SN）。"""
        if not test_id and not device_sn:
            return 0
        self.ensure_tables()
        con = self._db()
        try:
            if test_id:
                cur = con.execute(
                    "UPDATE oem_bindings SET result=? WHERE test_id=?",
                    (result, test_id))
            else:
                cur = con.execute(
                    "UPDATE oem_bindings SET result=? WHERE sn1=? AND result='burned'",
                    (result, device_sn))
            con.commit()
            return int(cur.rowcount or 0)
        finally:
            con.close()

    def list_bindings(self, q: str = "", start: str = "", end: str = "", line: str = "",
                      page: int = 1, page_size: int = 20) -> dict:
        self.ensure_tables()
        con = self._db()
        try:
            where, args = [], []
            if line:
                where.append("line = ?")
                args.append(line)
            if q:
                where.append("(sn0 LIKE ? OR sn1 LIKE ? OR mac0 LIKE ? OR mac1 LIKE ?)")
                args += [f"%{q}%"] * 4
            if start:
                where.append("date(burned_at) >= date(?)")
                args.append(start)
            if end:
                where.append("date(burned_at) <= date(?)")
                args.append(end)
            wsql = (" WHERE " + " AND ".join(where)) if where else ""
            total = con.execute(f"SELECT COUNT(*) FROM oem_bindings{wsql}", args).fetchone()[0]
            items = [dict(r) for r in con.execute(
                f"SELECT * FROM oem_bindings{wsql} ORDER BY id DESC LIMIT ? OFFSET ?",
                args + [page_size, (page - 1) * page_size])]
            return {"total": total, "items": items, "page": page, "page_size": page_size}
        finally:
            con.close()

    def export_bindings_csv(self, line: str = "") -> tuple:
        """导出并归档到 oem_cfg_data/<line>/bindings/，返回 (csv_text, archive_path)"""
        self.ensure_tables()
        con = self._db()
        try:
            if line:
                rows = con.execute("SELECT * FROM oem_bindings WHERE line=? ORDER BY id", (line,)).fetchall()
            else:
                rows = con.execute("SELECT * FROM oem_bindings ORDER BY id").fetchall()
        finally:
            con.close()
        cols = ["id", "line", "sn0", "sn1", "mac0", "mac1", "product_type", "module_type", "dts_type",
                "hw_version", "product", "chip", "vender", "test_id", "device_ip", "operator",
                "burned_at", "result", "message", "batch"]
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        for r in rows:
            w.writerow([r[c] for c in cols])
        text = buf.getvalue()

        archive = ""
        try:
            line_dir = self._line_dir(line) if line else (OEM_DIR / "SE13")
            bdir = line_dir / "bindings"
            bdir.mkdir(parents=True, exist_ok=True)
            tag = line or "ALL"
            archive = str(bdir / f"bindings_{tag}_{datetime.now():%Y%m%d_%H%M%S}.csv")
            with open(archive, "w", encoding="utf-8") as f:
                f.write(text)
        except Exception as e:
            logger.warning(f"绑定归档失败: {e}")
        return text, archive


_oem_service: Optional[OemService] = None


def get_oem_service() -> OemService:
    global _oem_service
    if _oem_service is None:
        _oem_service = OemService()
        _oem_service.ensure_tables()
    return _oem_service