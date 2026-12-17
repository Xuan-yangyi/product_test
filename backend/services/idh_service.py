"""IDH 协同平台对接

对接总管理平台（IDH）的公开产测接口：
  GET  /public/test/{wo_no}/{test_code}        拉取工单生产信息 + 待测 SN
  POST /public/test/{wo_no}/{test_code}/sn     回填 SN 测试结果

设计要点：
- 工单号/产测码保存在平台配置（cfg/idh_config.json），不写入日志、不返回前端明文
- 拉取的待测 SN 可直接导入本地号池（按工单批次），沿用现有选号烧录流程
- 测试完成后可按 SN 回填结果；支持手动回填与自动回填开关
- 限流 30 次/60s：不做高频轮询，全部为「拉取 → 测试 → 批量回填」
"""
import json
import logging
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from typing import List, Optional

from ..config import Config

logger = logging.getLogger(__name__)

CONFIG_PATH = Config.CFG_DIR / "idh_config.json"
_LOCK = threading.Lock()

# 本进程内的简单节流：每 60 秒最多 25 次（平台上限 30，留余量）
_RATE_WINDOW = 60.0
_RATE_MAX = 25
_call_times: List[float] = []

DEFAULTS = {
    "enabled": False,
    "base_url": "",            # 形如 http://10.80.40.x:8080
    "wo_no": "",
    "test_code": "",           # 6 位产测码，不回显
    "auto_fill": True,         # 测试完成后自动回填
    "timeout": 15,
    "line": "SE13",            # 导入号池时的产品线
}


def _quote(v: str) -> str:
    """URL 路径片段转义，避免工单号含空格/斜杠时路径错误。"""
    from urllib.parse import quote
    return quote(str(v or ""), safe="")


def _load() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
    except Exception:
        data = {}
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
    return cfg


def _save(cfg: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    tmp.replace(CONFIG_PATH)
    try:
        CONFIG_PATH.chmod(0o600)
    except Exception:
        pass


def _throttle() -> None:
    """按 IP 限流留余量，避免触发平台 429。"""
    now = time.time()
    with _LOCK:
        _call_times[:] = [t for t in _call_times if now - t < _RATE_WINDOW]
        if len(_call_times) >= _RATE_MAX:
            wait = _RATE_WINDOW - (now - _call_times[0]) + 0.5
            raise RuntimeError(f"请求过于频繁，请 {max(1, int(wait))} 秒后再试")
        _call_times.append(now)


def _request(cfg: dict, method: str, path: str, body: Optional[dict] = None) -> dict:
    if not cfg.get("enabled"):
        raise ValueError("IDH 对接未启用，请先在「IDH 工单」页打开「启用对接」")
    base = (cfg.get("base_url") or "").rstrip("/")
    if not base:
        raise ValueError("未配置 IDH 平台地址")
    url = f"{base}{path}"
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    _throttle()
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    timeout = float(cfg.get("timeout") or 15)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="ignore")
        try:
            err = json.loads(raw)
        except Exception:
            err = {"code": e.code, "message": raw[:200]}
        msg = err.get("message") or f"HTTP {e.code}"
        raise RuntimeError(f"IDH 返回错误：{msg}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"无法连接 IDH 平台：{e.reason}")
    try:
        return json.loads(raw)
    except Exception:
        raise RuntimeError("IDH 返回内容无法解析")


def public_config() -> dict:
    """给前端的配置：产测码只返回是否已设置。"""
    cfg = _load()
    return {
        "enabled": cfg["enabled"],
        "base_url": cfg["base_url"],
        "wo_no": cfg["wo_no"],
        "test_code_set": bool(cfg.get("test_code")),
        "auto_fill": cfg["auto_fill"],
        "line": cfg["line"],
    }


def update_config(payload: dict) -> dict:
    cfg = _load()
    for key in ("enabled", "base_url", "wo_no", "auto_fill", "line"):
        if key in payload and payload[key] is not None:
            cfg[key] = payload[key]
    if cfg.get("line") not in ("A2", "SE13", "SM13"):
        raise ValueError(f"产品线取值非法: {cfg.get('line')!r}")
    # 产测码：留空表示保持不变
    code = (payload.get("test_code") or "").strip()
    if code:
        if not code.isdigit() or len(code) != 6:
            raise ValueError("产测码为 6 位数字")
        cfg["test_code"] = code
    cfg["base_url"] = (cfg.get("base_url") or "").strip()
    _save(cfg)
    return public_config()


def fetch_work_order(wo_no: str = "", test_code: str = "") -> dict:
    """拉取工单信息 + 待测 SN 列表。"""
    cfg = _load()
    wo_no = (wo_no or cfg.get("wo_no") or "").strip()
    test_code = (test_code or cfg.get("test_code") or "").strip()
    if not wo_no:
        raise ValueError("工单号不能为空")
    if not test_code:
        raise ValueError("产测码不能为空")
    if not test_code.isdigit() or len(test_code) != 6:
        raise ValueError("产测码为 6 位数字")

    res = _request(cfg, "GET", f"/public/test/{_quote(wo_no)}/{_quote(test_code)}")
    if res.get("code") != 0:
        raise RuntimeError(res.get("message") or "拉取工单失败")
    data = res.get("data") or {}
    data["sn_list"] = [str(s).strip() for s in (data.get("sn_list") or []) if str(s).strip()]
    data["sn_count"] = len(data["sn_list"])
    return data


def fill_results(results: List[dict], wo_no: str = "", test_code: str = "") -> dict:
    """回填 SN 测试结果（批量）。"""
    if not results:
        raise ValueError("没有可回填的结果")
    cfg = _load()
    wo_no = (wo_no or cfg.get("wo_no") or "").strip()
    test_code = (test_code or cfg.get("test_code") or "").strip()
    if not wo_no or not test_code:
        raise ValueError("请先配置工单号与产测码")

    payload = {"results": [
        {"sn": str(r.get("sn") or "").strip(),
         "passed": bool(r.get("passed", True)),
         "result": r.get("result") or {}}
        for r in results if str(r.get("sn") or "").strip()
    ]}
    if not payload["results"]:
        raise ValueError("结果中缺少有效 SN")
    res = _request(cfg, "POST", f"/public/test/{_quote(wo_no)}/{_quote(test_code)}/sn", payload)
    if res.get("code") != 0:
        raise RuntimeError(res.get("message") or "回填失败")
    return {"updated": (res.get("data") or {}).get("updated", len(payload["results"])),
            "message": res.get("message") or "回填成功"}


def import_work_order_sns(wo_no: str = "", test_code: str = "") -> dict:
    """把工单的待测 SN 导入本地号池。

    号池按 SN0/SN1 成对使用，而工单只下发每台一个 SN，故 SN0=SN1=工单 SN；
    成对的 MAC 仍由操作员在选号弹窗中从 MAC 号池选择。
    """
    from .oem_service import get_oem_service

    data = fetch_work_order(wo_no, test_code)
    sn_list = data.get("sn_list") or []
    if not sn_list:
        return {"inserted": 0, "skipped": 0, "total": 0,
                "message": "该工单没有待测 SN"}

    cfg = _load()
    line = cfg.get("line") or "SE13"
    batch = f"IDH-{(data.get('wo_no') or wo_no)}"
    svc = get_oem_service()
    svc.ensure_tables()
    con = svc._db()
    inserted, skipped, errors = 0, 0, []
    try:
        for sn in sn_list:
            # 与 CSV 导入同一套跨产品线判定：他线已用/占用中的号不能再进本线，
            # 否则同一 SN 会被两台设备各烧一次
            action, detail = svc._pool_conflict(con, "oem_sn_pool", "sn0", line, sn)
            if action != "ok":
                skipped += 1
                if len(errors) < 50:
                    errors.append({"sn": sn, "reason": f"SN {detail}"})
                continue
            try:
                con.execute(
                    "INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) VALUES(?,?,?,'unused',?)",
                    (line, sn, sn, batch))
                inserted += 1
            except sqlite3.IntegrityError:
                # 唯一约束冲突 = 该 SN 已在本线号池
                skipped += 1
        con.execute(
            "INSERT INTO oem_imports(line,kind,filename,md5,inserted,skipped,batch,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (line, "sn", f"IDH:{data.get('wo_no') or wo_no}", "", inserted, skipped,
             batch, datetime.now().isoformat(timespec="seconds")))
        con.commit()
    finally:
        con.close()
    return {"inserted": inserted, "skipped": skipped, "total": len(sn_list),
            "batch": batch, "line": line, "wo_no": data.get("wo_no") or wo_no,
            "errors": errors,
            "message": f"导入 {inserted} 个 SN（跳过 {skipped} 个）"}


def build_result_payload(test_id: str, sn: str, passed: bool, detail: dict) -> dict:
    return {"sn": sn, "passed": passed, "result": detail or {}}


def _sn_in_work_order(sn: str, cfg: dict) -> bool:
    """判断 SN 是否属于当前工单批次且烧录成功（用于自动回填前置校验）。"""
    import sqlite3
    wo = (cfg.get("wo_no") or "").strip()
    if not wo:
        return False
    db = Config.DATA_DIR / "results.db"
    if not db.exists():
        return False
    con = sqlite3.connect(str(db), timeout=10)
    try:
        row = con.execute(
            "SELECT 1 FROM oem_bindings WHERE batch=? AND sn0=? AND result='pass' LIMIT 1",
            (f"IDH-{wo}", sn)).fetchone()
        return bool(row)
    except Exception:
        return False
    finally:
        con.close()


def auto_fill_on_complete(task: dict) -> Optional[dict]:
    """测试完成时的自动回填入口（失败只记日志，不影响测试主流程）。

    只回填「本工单批次烧录成功」的 SN，避免工程调试的测试被当作正式结果上报。
    """
    try:
        cfg = _load()
        if not (cfg.get("enabled") and cfg.get("auto_fill")):
            return None
        if not (cfg.get("base_url") and cfg.get("wo_no") and cfg.get("test_code")):
            return None
        status = task.get("status")
        if status not in ("completed", "failed"):
            logger.info(f"IDH 自动回填跳过：测试状态为 {status}")
            return None
        sn = (task.get("serial_number") or task.get("board_sn") or "").strip()
        if not sn:
            logger.info("IDH 自动回填跳过：测试记录中无 SN")
            return None
        if not _sn_in_work_order(sn, cfg):
            logger.info(f"IDH 自动回填跳过：SN {sn} 不属于工单 {cfg.get('wo_no')} 的烧录批次")
            return None
        passed = (status == "completed")
        detail = {
            "test_id": task.get("test_id", ""),
            "product_model": task.get("product_model", ""),
            "total_steps": task.get("total_steps", 0),
            "passed": task.get("passed", 0),
            "failed": task.get("failed", 0),
            "duration_seconds": task.get("duration_seconds", 0),
        }
        res = fill_results([{"sn": sn, "passed": passed, "result": detail}])
        # 直连成功：作废该 SN 在队列里的旧报文体，避免补传时用旧结果覆盖新结果
        supersede_pending(sn)
        logger.info(f"IDH 自动回填完成: sn={sn} passed={passed} {res}")
        return res
    except Exception as e:
        # 产线断网/IDH 不可达时不丢结果：落本地待回传队列，后台自动补传
        logger.warning(f"IDH 自动回填失败，转入待回传队列: {e}")
        try:
            cfg = _load()
            _enqueue(
                test_id=str(task.get("test_id", "")),
                sn=(task.get("serial_number") or task.get("board_sn") or "").strip(),
                passed=(task.get("status") == "completed"),
                detail={
                    "test_id": task.get("test_id", ""),
                    "product_model": task.get("product_model", ""),
                    "total_steps": task.get("total_steps", 0),
                    "passed": task.get("passed", 0),
                    "failed": task.get("failed", 0),
                    "duration_seconds": task.get("duration_seconds", 0),
                },
                wo_no=(cfg.get("wo_no") or "").strip(),
                test_code=(cfg.get("test_code") or "").strip(),
                error=str(e),
            )
        except Exception as e2:
            logger.warning(f"写入待回传队列失败: {e2}")
        return None


# ---------------------------------------------------------------------------
# 待回传队列（idh_outbox）
#
# 产线可能没有外网/IDH 暂时不可达。测试结果本身已落本地 SQLite，
# 这里只保证「回填报文」不丢：发送失败入队，后台每 60s 补传，也可人工触发。
# ---------------------------------------------------------------------------

BACKOFF_SECONDS = [30, 60, 300]   # 第 1/2/3 次失败后的重试间隔，之后固定 300s
MAX_ATTEMPTS = 10                 # 反复失败（工单号错/平台拒绝）不再无限重试
_flush_lock = threading.Lock()    # 后台循环与人工重试互斥


def _outbox_db():
    return Config.DATA_DIR / "results.db"


def _ensure_outbox(con) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS idh_outbox (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            test_id TEXT,
            sn TEXT,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            next_retry_at TEXT,
            created_at TEXT,
            updated_at TEXT
        )
    """)
    con.execute("CREATE INDEX IF NOT EXISTS idx_idh_outbox_status "
                "ON idh_outbox(status, next_retry_at)")


def _enqueue(test_id: str, sn: str, passed: bool, detail: dict,
             wo_no: str, test_code: str, error: str = "") -> int:
    """写入待回传记录；同一 test_id+sn 只保留一条（更新报文体）。

    主库正忙（database is locked）时重试几次，仍失败则把报文体落盘，
    绝不能因为入队失败把这条结果彻底丢掉。
    """
    item = {"sn": sn, "passed": bool(passed), "result": detail or {},
            "wo_no": wo_no, "test_code": test_code}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    last_exc = None
    for attempt in range(3):
        try:
            con = sqlite3.connect(str(_outbox_db()), timeout=10)
            try:
                _ensure_outbox(con)
                row = con.execute(
                    "SELECT id FROM idh_outbox WHERE test_id=? AND sn=? AND status='pending' "
                    "ORDER BY id DESC LIMIT 1", (test_id, sn)).fetchone()
                if row:
                    con.execute(
                        "UPDATE idh_outbox SET payload_json=?, last_error=?, updated_at=?, "
                        "next_retry_at=? WHERE id=?",
                        (json.dumps(item, ensure_ascii=False), error, now, now, row[0]))
                    con.commit()
                    return int(row[0])
                cur = con.execute(
                    "INSERT INTO idh_outbox (test_id, sn, payload_json, status, attempts, "
                    "last_error, next_retry_at, created_at, updated_at) "
                    "VALUES (?,?,?, 'pending', 0, ?, ?, ?, ?)",
                    (test_id, sn, json.dumps(item, ensure_ascii=False), error, now, now, now))
                con.commit()
                return int(cur.lastrowid)
            finally:
                con.close()
        except sqlite3.OperationalError as e:      # 数据库忙/被锁
            last_exc = e
            time.sleep(0.5 * (attempt + 1))

    try:
        dump_dir = Config.LOG_DIR / "outbox-failed"
        dump_dir.mkdir(parents=True, exist_ok=True)
        dump = dump_dir / f"{int(time.time() * 1000)}-{(sn or 'unknown').replace('/', '_')}.json"
        with open(dump, "w", encoding="utf-8") as f:
            json.dump(item, f, ensure_ascii=False)
        logger.error(f"待回传入队失败，已落盘 {dump}: {last_exc}")
    except Exception as e:
        logger.error(f"待回传入队失败且落盘也失败，结果可能丢失: {e}")
    return 0


def _backoff_seconds(attempts: int) -> int:
    if attempts <= 0:
        return BACKOFF_SECONDS[0]
    if attempts > len(BACKOFF_SECONDS):
        return BACKOFF_SECONDS[-1]
    return BACKOFF_SECONDS[attempts - 1]


def list_outbox(limit: int = 50) -> dict:
    """待回传列表 + 统计。"""
    con = sqlite3.connect(str(_outbox_db()), timeout=10)
    try:
        _ensure_outbox(con)
        con.row_factory = sqlite3.Row
        # 进程崩溃会把行卡在 sending，10 分钟后回收成 pending，否则永远不补传
        stale = (datetime.now() - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
        con.execute("UPDATE idh_outbox SET status='pending' "
                    "WHERE status='sending' AND (updated_at IS NULL OR updated_at < ?)", (stale,))
        con.commit()
        rows = con.execute(
            "SELECT id, test_id, sn, status, attempts, last_error, next_retry_at, "
            "created_at, updated_at FROM idh_outbox ORDER BY id DESC LIMIT ?",
            (int(limit),)).fetchall()
        pending = con.execute(
            "SELECT COUNT(*) FROM idh_outbox WHERE status IN ('pending','sending')").fetchone()[0]
        sent = con.execute(
            "SELECT COUNT(*) FROM idh_outbox WHERE status='sent'").fetchone()[0]
        dead = con.execute(
            "SELECT COUNT(*) FROM idh_outbox WHERE status='dead'").fetchone()[0]
        return {"pending": pending, "sent": sent, "dead": dead,
                "items": [dict(r) for r in rows]}
    finally:
        con.close()


def flush_outbox(force: bool = False) -> dict:
    """补传待回传记录。

    force=False 只处理 next_retry_at 到期的记录（后台定时调用）；
    force=True 忽略退避（人工点「立即补传」）。

    并发保护：进程内互斥 + 逐条 DB 认领（pending -> sending），
    后台循环与人工重试同时触发也不会重复回填。
    """
    cfg = _load()
    if not (cfg.get("enabled") and cfg.get("base_url")):
        return {"ok": False, "message": "IDH 未启用或未配置地址", "sent": 0, "failed": 0}

    if not _flush_lock.acquire(blocking=False):
        return {"ok": True, "sent": 0, "failed": 0, "message": "已有补传任务在执行，请稍后刷新"}

    sent = failed = 0
    try:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        con = sqlite3.connect(str(_outbox_db()), timeout=10)
        try:
            _ensure_outbox(con)
            con.row_factory = sqlite3.Row
            if force:
                rows = con.execute(
                    "SELECT * FROM idh_outbox WHERE status='pending' ORDER BY id ASC"
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM idh_outbox WHERE status='pending' "
                    "AND (next_retry_at IS NULL OR next_retry_at <= ?) ORDER BY id ASC",
                    (now,)).fetchall()
        finally:
            con.close()

        for row in rows:
            # 认领：只有把 pending 改成 sending 成功的那一方才发，避免重复回填
            con = sqlite3.connect(str(_outbox_db()), timeout=10)
            try:
                cur = con.execute(
                    "UPDATE idh_outbox SET status='sending', updated_at=? "
                    "WHERE id=? AND status='pending'", (now, row["id"]))
                con.commit()
                claimed = cur.rowcount == 1
            finally:
                con.close()
            if not claimed:
                continue

            try:
                item = json.loads(row["payload_json"])
            except Exception as e:
                item, last_error = None, f"报文体损坏: {e}"
            else:
                last_error = ""

            if item is not None:
                try:
                    fill_results(
                        [{"sn": item.get("sn", ""), "passed": bool(item.get("passed", False)),
                          "result": item.get("result") or {}}],
                        wo_no=item.get("wo_no", ""), test_code=item.get("test_code", ""),
                    )
                    last_error = ""
                except Exception as e:
                    last_error = str(e)

            con = sqlite3.connect(str(_outbox_db()), timeout=10)
            try:
                if not last_error:
                    con.execute(
                        "UPDATE idh_outbox SET status='sent', attempts=attempts+1, "
                        "last_error='', updated_at=? WHERE id=?", (now, row["id"]))
                    sent += 1
                else:
                    attempts = int(row["attempts"] or 0) + 1
                    # 反复失败（工单号错、平台拒绝等）不再无限重试，标 dead 交人工处理
                    status = "dead" if attempts >= MAX_ATTEMPTS else "pending"
                    nxt = datetime.now().timestamp() + _backoff_seconds(attempts)
                    nxt_s = datetime.fromtimestamp(nxt).strftime("%Y-%m-%d %H:%M:%S")
                    con.execute(
                        "UPDATE idh_outbox SET status=?, attempts=?, last_error=?, "
                        "next_retry_at=?, updated_at=? WHERE id=?",
                        (status, attempts, last_error[:500], nxt_s, now, row["id"]))
                    failed += 1
                con.commit()
            finally:
                con.close()
    finally:
        _flush_lock.release()

    if sent or failed:
        logger.info(f"IDH 待回传补传: 成功 {sent}，失败 {failed}")
    return {"ok": True, "sent": sent, "failed": failed,
            "message": f"补传完成：成功 {sent}，失败 {failed}"}


def supersede_pending(sn: str) -> int:
    """直连回填成功后，把该 SN 在队列里的旧报文体作废，避免旧结果覆盖新结果。"""
    if not sn:
        return 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    con = sqlite3.connect(str(_outbox_db()), timeout=10)
    try:
        _ensure_outbox(con)
        cur = con.execute(
            "UPDATE idh_outbox SET status='superseded', updated_at=? "
            "WHERE sn=? AND status='pending'", (now, sn))
        con.commit()
        return cur.rowcount
    except Exception as e:
        logger.warning(f"作废旧待回传记录失败（忽略）: {e}")
        return 0
    finally:
        con.close()


async def outbox_loop(interval: float = 60.0) -> None:
    """后台补传循环（由 main.startup_event 启动）。"""
    import asyncio
    while True:
        try:
            await asyncio.to_thread(flush_outbox, False)
        except Exception as e:
            logger.warning(f"待回传后台补传异常: {e}")
        await asyncio.sleep(interval)

