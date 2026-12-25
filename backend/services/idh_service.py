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
import hashlib
import json
import logging
import math
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

import httpx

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
    "test_code": "",           # 8 位产测码，不回显
    "auto_fill": True,         # 测试完成后自动回填
    "timeout": 15,
    "line": "SE13",            # 导入号池时的产品线
    # 多台盒子同时生产：每台只领工单的一段，避免抢同一个 SN。
    # 归属按 SN 自身尾号判定，不看列表位置（列表会随回填变短、位置会漂移）。
    "partition": {
        "enabled": False,          # 默认关闭，关闭时行为与旧版完全一致
        "index": 1,                # 本机第几台（1 起）
        "total": 1,                # 本批共几台盒子
        "segment_size": 0,         # 0 = 按 production_qty/total 自动算
        "mode": "auto",            # auto | tail | mod
        "auto_release": True,      # 整批回填成功后自动释放未用号
        "release_on_single_fill": False,  # 单台回填也释放（危险，默认关）
    },
}

_MAX_SAMPLE = 50     # 预览接口最多回显的 SN 条数
_TAIL_RE = re.compile(r"(\d+)$")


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
    cfg["partition"] = dict(DEFAULTS["partition"])   # 深拷贝，避免改到模块级默认值
    cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
    # partition 是嵌套 dict，整体覆盖会丢默认键，这里逐键合并
    part = data.get("partition")
    if isinstance(part, dict):
        cfg["partition"].update({k: v for k, v in part.items() if k in DEFAULTS["partition"]})
    return cfg


def _norm_partition(part: dict, base: Optional[dict] = None) -> dict:
    """把前端传来的字段统一成正确类型，避免字符串/空值落盘后算出奇怪区间。

    base 是当前已保存的号段配置：只传部分键时（如只改 index）其余键保持原值，
    不会被重置回默认值。
    """
    out = dict(DEFAULTS["partition"])
    if isinstance(base, dict):
        out.update({k: base[k] for k in out if k in base})
    if not isinstance(part, dict):
        return out
    for key in ("enabled", "auto_release", "release_on_single_fill"):
        if key in part:
            out[key] = bool(part[key])
    for key in ("index", "total", "segment_size"):
        if key in part and part[key] not in (None, ""):
            try:
                out[key] = int(part[key])
            except (TypeError, ValueError):
                raise ValueError(f"本机号段 {key} 必须是整数")
    mode = str(part.get("mode") or out["mode"]).strip()
    if mode not in ("auto", "tail", "mod"):
        raise ValueError("本机号段 mode 只能是 auto/tail/mod")
    out["mode"] = mode
    if out["total"] < 1:
        raise ValueError("共几台必须 ≥ 1")
    if out["index"] < 1 or out["index"] > out["total"]:
        raise ValueError("本机第几台必须在 1 ~ 共几台 之间")
    if out["segment_size"] < 0:
        raise ValueError("段长不能为负")
    return out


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
        detail = err.get("detail")
        if isinstance(detail, dict) and detail.get("message"):
            msg = detail["message"]
        elif isinstance(detail, str) and detail:
            msg = detail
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
        "partition": cfg["partition"],
    }


def normalize_test_code(code) -> str:
    """产测码归一化：固定 8 位字母数字，去掉空格/连字符并转大写。"""
    raw = str(code or "").strip()
    if not raw:
        return ""
    clean = re.sub(r"[\s\-]", "", raw).upper()
    if not re.fullmatch(r"[0-9A-Z]{8}", clean):
        raise ValueError("产测码为 8 位字母数字")
    return clean


def update_config(payload: dict) -> dict:
    cfg = _load()
    for key in ("enabled", "base_url", "wo_no", "auto_fill", "line"):
        if key in payload and payload[key] is not None:
            cfg[key] = payload[key]
    if "partition" in payload and payload["partition"] is not None:
        cfg["partition"] = _norm_partition(payload["partition"], cfg["partition"])
    if cfg.get("line") not in ("A2", "SE9", "SE13", "SM13"):
        raise ValueError(f"产品线取值非法: {cfg.get('line')!r}")
    # 产测码：留空表示保持不变；固定 8 位字母数字
    code = (payload.get("test_code") or "").strip()
    if code:
        cfg["test_code"] = normalize_test_code(code)
    cfg["base_url"] = (cfg.get("base_url") or "").strip()
    _save(cfg)
    return public_config()


def _item_key(item: dict) -> str:
    """工单行的稳定键：优先 Device SN（3.x 行标识），旧数据回退 SN。"""
    return str(item.get("device_sn") or item.get("sn") or "").strip()


def _test_key(item: dict) -> str:
    """测试/回填/号段用的键：优先显式 test_key，其次 SN，最后 Device SN。

    工单快照回读设备 SN 后 items[].sn 可能从空变成真实 SN；test_key 在
    规范化时就固定下来，保证测试结果仍按原来的键匹配。
    """
    stored = str(item.get("test_key") or "").strip()
    if stored:
        return stored
    return str(item.get("sn") or item.get("device_sn") or "").strip()


def _order_is_se13(data: dict) -> bool:
    return "SE13" in str((data or {}).get("product_model") or "").upper()


def _canonical_items(data: dict) -> List[dict]:
    """把平台返回的 sn_list / devices / items 统一成工单行。

    3.x 工单可能只有 Device SN：此时 SN 不再用 Device SN 顶替（否则界面会把
    两者显示成同一个值），而是留空并由设备回读；行的内部键仍用
    `_item_key()`（Device SN）保证测试任务/结果回填有稳定标识。
    """
    raw = data.get("devices") or data.get("items") or data.get("sn_list") or []
    device_only_order = (_order_is_se13(data)
                         or data.get("sn_required") is False
                         or data.get("mac_required") is False)
    out: List[dict] = []
    seen: set[str] = set()
    for x in raw:
        if isinstance(x, str):
            sn_raw, device_sn = x.strip(), ""
            item = {"sn": sn_raw, "device_sn": "", "mac0": "", "mac1": ""}
        elif isinstance(x, dict):
            sn_raw = str(x.get("sn") or "").strip()
            device_sn = str(x.get("device_sn") or "").strip()
            item = {k: str(x.get(k) or "").strip()
                    for k in ("sn", "device_sn", "mac0", "mac1")}
        else:
            continue
        # 老数据只有 SN 时，用 SN 当 Device SN 兜底（identity 接口要求 device_sn）
        had_device_sn = bool(device_sn)
        if not device_sn:
            device_sn = sn_raw
        # 平台把 SN 回填成 Device SN（或本来就没有独立 SN）：不把它当 SN 展示。
        # 仅对 SE13 / 明确 sn_required=false 的 Device-SN-only 工单生效，避免
        # SM13 这类 SN 与 Device SN 恰好相同的工单被误清空。
        if had_device_sn and sn_raw == device_sn and device_only_order:
            item["sn"] = ""
        item["device_sn"] = device_sn
        item["sn_from_device"] = not bool(item["sn"])
        # 固定测试键：后续回读设备 SN 写入 items[].sn 时不影响结果匹配
        item["test_key"] = _test_key(item)
        key = _item_key(item)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _canonical_test_options(raw) -> dict:
    """test_options 统一成 {case_name: bool}；数组形式也兼容。"""
    if isinstance(raw, dict):
        return {str(k).strip(): bool(v) for k, v in raw.items() if str(k).strip()}
    if isinstance(raw, list):
        out = {}
        for v in raw:
            if isinstance(v, str) and v.strip():
                out[v.strip()] = True
            elif isinstance(v, dict):
                name = (v.get("code") or v.get("name") or v.get("case") or v.get("key"))
                if name:
                    out[str(name).strip()] = bool(v.get("enabled", v.get("value", True)))
        return out
    return {}


def _results_db():
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=10)
    con.row_factory = sqlite3.Row
    return con


def _ensure_device_identity(con) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS idh_device_identity(
            device_sn TEXT PRIMARY KEY,
            sn TEXT,
            mac0 TEXT,
            mac1 TEXT,
            source TEXT,
            updated_at TEXT
        )
    """)


def record_device_identity(device_sn: str, sn: str = "", mac0: str = "",
                           mac1: str = "", source: str = "") -> None:
    """保存从设备 OEM 区回读到的真实身份，供工单详情展示。

    空值不覆盖已有值：一次只回读到部分字段时，保留上次的非空结果。
    """
    ds = str(device_sn or "").strip()
    if not ds:
        return
    now = datetime.now().isoformat(timespec="seconds")
    con = _results_db()
    try:
        _ensure_device_identity(con)
        con.execute(
            "INSERT INTO idh_device_identity(device_sn,sn,mac0,mac1,source,updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(device_sn) DO UPDATE SET "
            "sn=COALESCE(NULLIF(excluded.sn,''),sn), "
            "mac0=COALESCE(NULLIF(excluded.mac0,''),mac0), "
            "mac1=COALESCE(NULLIF(excluded.mac1,''),mac1), "
            "source=CASE WHEN excluded.source<>'' THEN excluded.source ELSE source END, "
            "updated_at=excluded.updated_at",
            (ds, str(sn or "").strip(), str(mac0 or "").strip(),
             str(mac1 or "").strip(), source, now))
        con.commit()
        # 同步写回工单快照的 items，让"工单测试结果"页面直接看到真实 SN/MAC。
        # test_key 保持规范化时的值，不能被回读 SN 改掉。
        try:
            sn_v = str(sn or "").strip()
            mac0_v = str(mac0 or "").strip()
            mac1_v = str(mac1 or "").strip()
            rows = con.execute(
                "SELECT test_code, payload_json FROM idh_work_orders").fetchall()
            for row in rows:
                try:
                    payload = json.loads(row["payload_json"] or "{}")
                except Exception:
                    continue
                changed = False
                for item in payload.get("items") or []:
                    if _item_key(item) != ds:
                        continue
                    if not item.get("test_key"):
                        item["test_key"] = _test_key(item)
                    if sn_v:
                        item["sn"] = sn_v
                        item["sn_readback"] = True
                    if mac0_v:
                        item["mac0"] = mac0_v
                    if mac1_v:
                        item["mac1"] = mac1_v
                    item["identity_source"] = source
                    item["identity_updated_at"] = now
                    changed = True
                if changed:
                    con.execute(
                        "UPDATE idh_work_orders SET payload_json=?, updated_at=? "
                        "WHERE test_code=?",
                        (json.dumps(payload, ensure_ascii=False), now,
                         row["test_code"]))
            con.commit()
        except Exception:
            pass
    finally:
        con.close()


def _device_identities(con) -> dict:
    """{device_sn: {sn,mac0,mac1,source,updated_at}}"""
    out = {}
    try:
        _ensure_device_identity(con)
        for r in con.execute("SELECT * FROM idh_device_identity"):
            out[r["device_sn"]] = dict(r)
    except Exception:
        pass
    return out


def _display_order(data: dict) -> dict:
    """工单快照的展示副本：隐藏回填成 Device SN 的假 SN，并叠加设备回读值。"""
    out = dict(data or {})
    se13 = _order_is_se13(data)
    items = []
    for item in (data or {}).get("items") or []:
        row = dict(item)
        device_sn = str(row.get("device_sn") or row.get("sn") or "").strip()
        if (device_sn and str(row.get("sn") or "").strip() == device_sn
                and not row.get("sn_readback")
                and (row.get("sn_from_device") or se13)):
            row["sn"] = ""
        if device_sn:
            row["device_sn"] = device_sn
        row["sn_from_device"] = not bool(row.get("sn"))
        items.append(row)
    out["items"] = items
    out["sn_list"] = [_test_key(i) for i in items]
    out["sn_count"] = len(items)
    return _apply_identity_overlay(out)


def _apply_identity_overlay(data: dict) -> dict:
    """把设备回读到的 SN/MAC 叠加到工单行上（只改返回给界面的数据，不写回快照）。"""
    if not data.get("items"):
        return data
    try:
        con = _results_db()
        try:
            identities = _device_identities(con)
        finally:
            con.close()
    except Exception:
        return data
    if not identities:
        return data
    items = []
    for item in data["items"]:
        row = dict(item)
        ident = identities.get(str(row.get("device_sn") or "").strip())
        if ident:
            if not row.get("sn") and ident.get("sn"):
                row["sn"] = ident["sn"]
                row["sn_readback"] = True
            if not row.get("mac0") and ident.get("mac0"):
                row["mac0"] = ident["mac0"]
            if not row.get("mac1") and ident.get("mac1"):
                row["mac1"] = ident["mac1"]
            row["identity_source"] = ident.get("source") or ""
            row["identity_updated_at"] = ident.get("updated_at") or ""
        items.append(row)
    out = dict(data)
    out["items"] = items
    return out


def _ensure_batch_table(con) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS idh_batches(
            wo_no TEXT PRIMARY KEY,
            batch TEXT,
            test_options TEXT,
            updated_at TEXT
        )
    """)


def save_batch_options(wo_no: str, test_options: dict) -> None:
    wo_no = (wo_no or "").strip()
    if not wo_no:
        return
    con = _results_db()
    try:
        _ensure_batch_table(con)
        con.execute(
            "INSERT INTO idh_batches(wo_no,batch,test_options,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(wo_no) DO UPDATE SET batch=excluded.batch, "
            "test_options=excluded.test_options, updated_at=excluded.updated_at",
            (wo_no, f"IDH-{wo_no}", json.dumps(test_options or {}, ensure_ascii=False),
             datetime.now().isoformat(timespec="seconds")))
        con.commit()
    finally:
        con.close()


def get_batch_test_options(wo_no: str) -> dict:
    wo_no = (wo_no or "").strip()
    if not wo_no:
        return {}
    con = _results_db()
    try:
        _ensure_batch_table(con)
        row = con.execute("SELECT test_options FROM idh_batches WHERE wo_no=?",
                          (wo_no,)).fetchone()
        if row and row["test_options"]:
            return _canonical_test_options(json.loads(row["test_options"]))
        return {}
    except Exception:
        return {}
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 历史工单：以产测码为唯一键，一个产测码 = 一个工单
# ---------------------------------------------------------------------------

def _ensure_work_orders_table(con) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS idh_work_orders(
            test_code TEXT PRIMARY KEY,
            wo_no TEXT,
            wo_id TEXT,
            product_model TEXT,
            sn_count INTEGER,
            payload_json TEXT NOT NULL,
            created_at TEXT,
            updated_at TEXT
        )
    """)


def save_work_order(data: dict) -> None:
    """保存/更新产测码对应的工单快照（同产测码覆盖工单信息，测试记录另存历史）。

    IDH 拉取接口只返回「待测」SN；同一工单回填后 SN 会从列表消失。
    因此这里与旧快照按 SN 合并，保留已经测过的 SN，避免历史工单丢行。
    """
    code = normalize_test_code(data.get("test_code") or "")
    if not code:
        return
    now = datetime.now().isoformat(timespec="seconds")
    con = _results_db()
    try:
        _ensure_work_orders_table(con)
        old = con.execute(
            "SELECT payload_json FROM idh_work_orders WHERE test_code=?", (code,)).fetchone()
        merged = dict(data)
        if old:
            try:
                prev = json.loads(old["payload_json"] or "{}")
            except Exception:
                prev = {}
            new_items = [i for i in (data.get("items") or []) if _item_key(i)]
            new_by_key = {_item_key(i): i for i in new_items}
            items, seen = [], set()
            for item in (prev.get("items") or []):
                key = _item_key(item)
                if not key or key in seen:
                    continue
                new_item = new_by_key.pop(key, None)
                if new_item is None:
                    items.append(item)
                else:
                    # 平台只回待测列表，不带设备回读的 SN/MAC；合并时保留
                    # 本地已有值，避免恢复任务后 OEM 重新生成时丢号。
                    for f in ("sn", "mac0", "mac1", "sn_readback",
                              "sn_from_device", "test_key", "identity_source",
                              "identity_updated_at"):
                        if not new_item.get(f) and item.get(f):
                            new_item[f] = item[f]
                    items.append(new_item)
                seen.add(key)
            for key, item in new_by_key.items():
                if key not in seen:
                    items.append(item)
                    seen.add(key)
            merged["items"] = items
            merged["sn_list"] = [_test_key(i) for i in items]
            merged["sn_count"] = len(items)
            for key in ("oem_config", "test_items", "test_options", "wo_no", "wo_id",
                        "product_model", "production_qty", "idh_id", "customer_id",
                        "bom_ver", "firmware_ver", "production_notes", "lines"):
                if not merged.get(key) and prev.get(key):
                    merged[key] = prev[key]
        payload = json.dumps(merged, ensure_ascii=False)
        con.execute(
            "INSERT INTO idh_work_orders(test_code,wo_no,wo_id,product_model,sn_count,"
            "payload_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(test_code) DO UPDATE SET wo_no=excluded.wo_no, "
            "wo_id=excluded.wo_id, product_model=excluded.product_model, "
            "sn_count=excluded.sn_count, payload_json=excluded.payload_json, "
            "updated_at=excluded.updated_at",
            (code, str(merged.get("wo_no") or ""), str(merged.get("wo_id") or ""),
             str(merged.get("product_model")
                 or (merged.get("oem_config") or {}).get("product") or ""),
             int(merged.get("sn_count") or 0), payload, now, now))
        con.commit()
    finally:
        con.close()


def list_work_orders(limit: int = 100) -> List[dict]:
    """历史工单列表（按最近拉取排序）。"""
    con = _results_db()
    try:
        _ensure_work_orders_table(con)
        rows = con.execute(
            "SELECT test_code,wo_no,product_model,sn_count,created_at,updated_at "
            "FROM idh_work_orders ORDER BY updated_at DESC LIMIT ?",
            (max(1, min(int(limit or 100), 500)),)).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []
    finally:
        con.close()


def _latest_record(con, sql: str, args: tuple) -> Optional[dict]:
    try:
        row = con.execute(sql, args).fetchone()
        return dict(row) if row else None
    except Exception:
        return None


def _result_state(status: str, result: str = "") -> str:
    s = (result or status or "").lower()
    if s in ("pass", "passed", "completed", "ok", "success"):
        return "PASS"
    if s in ("fail", "failed", "error", "aborted"):
        return "FAIL"
    if s in ("running", "paused", "pending", "waiting"):
        return "RUNNING"
    if s in ("stopped", "stop", "interrupted", "canceled", "cancelled"):
        return "STOP"
    return s.upper() if s else ""


def _work_order_claim_items(test_code: str, wo_no: str = "") -> list[dict]:
    """按工单快照的原始顺序返回待测 Device SN（用于接口循环顺序取号）。"""
    code = normalize_test_code(test_code)
    if not code:
        return []
    data = {}
    con = _results_db()
    try:
        _ensure_work_orders_table(con)
        row = con.execute(
            "SELECT payload_json FROM idh_work_orders WHERE test_code=?",
            (code,)).fetchone()
        if row:
            try:
                data = json.loads(row["payload_json"] or "{}")
            except Exception:
                data = {}
    finally:
        con.close()
    if not data.get("items"):
        try:
            data = fetch_work_order(wo_no, code)
        except Exception:
            return []
    out, seen = [], set()
    for item in data.get("items") or []:
        ds = str(item.get("device_sn") or item.get("sn") or "").strip()
        if not ds or ds in seen:
            continue
        seen.add(ds)
        out.append({
            "device_sn": ds,
            "sn": str(item.get("sn") or ds).strip(),
            "mac0": str(item.get("mac0") or "").strip(),
            "mac1": str(item.get("mac1") or "").strip(),
        })
    return out


def device_sn_in_work_order(test_code: str, wo_no: str,
                            device_sn: str) -> Optional[bool]:
    """Device SN 是否属于工单快照。

    返回 None 表示没有工单快照可校验；True/False 表示明确在/不在。
    """
    ds = str(device_sn or "").strip()
    if not ds:
        return False
    items = _work_order_claim_items(test_code, wo_no)
    if not items:
        return None
    return any(str(x.get("device_sn") or "").strip() == ds for x in items)


def claim_work_order_sn_value(test_code: str, wo_no: str, device_sn: str,
                              task_id: str) -> tuple[bool, str]:
    """按设备实际 DEVICE_SN 认领工单 SN（集群/手动测试用）。

    与顺序 claim 不同：这里必须认领板上已经存在的 SN，不能随意换号。
    返回 (ok, reason)；reason=not_in_work_order/also_passed/in_use/defective 等。
    """
    code = normalize_test_code(test_code)
    ds = str(device_sn or "").strip()
    if not code or not ds or not task_id:
        return False, "missing_args"
    items = _work_order_claim_items(code, wo_no)
    if not any(str(x.get("device_sn") or "").strip() == ds for x in items):
        return False, "not_in_work_order"

    now = datetime.now().isoformat(timespec="seconds")
    con = _results_db()
    try:
        _ensure_claim_table(con)
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT * FROM interface_loop_sn_claims "
            "WHERE test_code=? AND device_sn=?", (code, ds)).fetchone()
        if row is None:
            con.execute(
                "INSERT INTO interface_loop_sn_claims"
                "(test_code,device_sn,task_id,status,seq,updated_at) "
                "VALUES(?,?,?,?,?,?)",
                (code, ds, task_id, "in_progress", 0, now))
            con.commit()
            return True, "claimed"
        if row["task_id"] == task_id and row["status"] in (
                "in_progress", "failed"):
            con.execute(
                "UPDATE interface_loop_sn_claims SET status='in_progress', "
                "updated_at=? WHERE test_code=? AND device_sn=?",
                (now, code, ds))
            con.commit()
            return True, "reused"
        status = str(row["status"] or "")
        if status == "passed":
            con.commit()
            return False, "already_passed"
        if status in ("in_progress", "burned"):
            con.commit()
            return False, "in_use"
        if status == "defective":
            con.commit()
            return False, "defective"
        if status == "failed":
            # 失败 SN 允许复测，但旧任务仍在跑时不能抢
            try:
                old = con.execute(
                    "SELECT status FROM interface_loop_tasks WHERE id=?",
                    (row["task_id"],)).fetchone()
            except Exception:
                old = None
            if old and str(old["status"] or "") in (
                    "running", "pausing", "paused"):
                con.commit()
                return False, "in_use"
            con.execute(
                "UPDATE interface_loop_sn_claims SET task_id=?, status='in_progress', "
                "updated_at=? WHERE test_code=? AND device_sn=?",
                (task_id, now, code, ds))
            con.commit()
            return True, "retry"
        con.commit()
        return False, "bad_status"
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def _ensure_claim_table(con) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS interface_loop_sn_claims(
            test_code TEXT NOT NULL,
            device_sn TEXT NOT NULL,
            task_id TEXT,
            status TEXT,
            seq INTEGER DEFAULT 0,
            updated_at TEXT,
            PRIMARY KEY(test_code, device_sn)
        )
    """)


def claim_next_work_order_sn(test_code: str, wo_no: str, task_id: str):
    """按工单顺序原子领取下一个 Device SN；同一任务未完成的 claim 会复用。"""
    code = normalize_test_code(test_code)
    if not code or not task_id:
        return None
    items = _work_order_claim_items(code, wo_no)
    if not items:
        return None
    now = datetime.now().isoformat(timespec="seconds")
    con = _results_db()
    try:
        _ensure_claim_table(con)
        con.execute("BEGIN IMMEDIATE")
        for seq, item in enumerate(items):
            ds = item["device_sn"]
            row = con.execute(
                "SELECT * FROM interface_loop_sn_claims "
                "WHERE test_code=? AND device_sn=?", (code, ds)).fetchone()
            if row is None:
                con.execute(
                    "INSERT INTO interface_loop_sn_claims"
                    "(test_code,device_sn,task_id,status,seq,updated_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (code, ds, task_id, "in_progress", seq, now))
                con.commit()
                return item
            if row["task_id"] == task_id and row["status"] in (
                    "in_progress", "failed", "burned"):
                # burned：OEM 已确认写入设备，恢复时继续测同一块板，不能换成下一个 SN。
                if row["status"] != "burned":
                    con.execute(
                        "UPDATE interface_loop_sn_claims SET status='in_progress', "
                        "updated_at=? WHERE test_code=? AND device_sn=?",
                        (now, code, ds))
                    con.commit()
                return item
        con.commit()
        return None
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def set_work_order_sn_claim(test_code: str, device_sn: str, task_id: str,
                            status: str) -> None:
    code = normalize_test_code(test_code)
    if not code or not device_sn:
        return
    con = _results_db()
    try:
        _ensure_claim_table(con)
        con.execute(
            "UPDATE interface_loop_sn_claims SET status=?, updated_at=? "
            "WHERE test_code=? AND device_sn=? AND task_id=?",
            (str(status), datetime.now().isoformat(timespec="seconds"),
             code, str(device_sn), task_id))
        con.commit()
    finally:
        con.close()


def get_work_order_sn_claim_status(test_code: str, device_sn: str,
                                   task_id: str = "") -> str:
    """返回 claim 状态；没有 claim 返回空串。"""
    code = normalize_test_code(test_code)
    ds = str(device_sn or "").strip()
    if not code or not ds:
        return ""
    con = _results_db()
    try:
        _ensure_claim_table(con)
        if task_id:
            row = con.execute(
                "SELECT status FROM interface_loop_sn_claims "
                "WHERE test_code=? AND device_sn=? AND task_id=?",
                (code, ds, task_id)).fetchone()
        else:
            row = con.execute(
                "SELECT status FROM interface_loop_sn_claims "
                "WHERE test_code=? AND device_sn=?",
                (code, ds)).fetchone()
        return str(row["status"] or "") if row else ""
    except Exception:
        return ""
    finally:
        con.close()


def force_release_work_order_sn_claim(test_code: str, device_sn: str,
                                      task_id: str) -> str:
    """人工确认后强制释放 claim（含 passed/burned），返回释放前状态。

    只允许在任务已停止/暂停时由 API 调用；审计在 API 层记录。
    """
    code = normalize_test_code(test_code)
    ds = str(device_sn or "").strip()
    if not code or not ds:
        return ""
    con = _results_db()
    try:
        _ensure_claim_table(con)
        row = con.execute(
            "SELECT status FROM interface_loop_sn_claims "
            "WHERE test_code=? AND device_sn=? AND task_id=?",
            (code, ds, task_id)).fetchone()
        prev = str(row["status"] or "") if row else ""
        con.execute(
            "DELETE FROM interface_loop_sn_claims "
            "WHERE test_code=? AND device_sn=? AND task_id=?",
            (code, ds, task_id))
        con.commit()
        return prev
    finally:
        con.close()


def release_work_order_sn_claim(test_code: str, device_sn: str,
                                task_id: str) -> None:
    """取消任务时释放未通过的 claim；已 passed/burned 的保留。"""
    code = normalize_test_code(test_code)
    if not code or not device_sn:
        return
    con = _results_db()
    try:
        _ensure_claim_table(con)
        con.execute(
            "DELETE FROM interface_loop_sn_claims WHERE test_code=? "
            "AND device_sn=? AND task_id=? AND status NOT IN ('passed','burned')",
            (code, str(device_sn), task_id))
        con.commit()
    finally:
        con.close()


def get_work_order_detail(test_code: str) -> dict:
    """工单快照 + 每个 SN 最近的生产 / 接口 / 老化结果。"""
    code = normalize_test_code(test_code)
    con = _results_db()
    try:
        _ensure_work_orders_table(con)
        _ensure_fill_history(con)
        row = con.execute(
            "SELECT * FROM idh_work_orders WHERE test_code=?", (code,)).fetchone()
        if not row:
            raise ValueError("没有该产测码的工单记录")
        try:
            data = json.loads(row["payload_json"] or "{}")
        except Exception:
            data = {}
        items = data.get("items") or []
        if not items:
            items = [{"sn": sn, "device_sn": sn, "sn_from_device": False}
                     for sn in (data.get("sn_list") or [])]
        identities = _device_identities(con)

        results = []
        for item in items:
            row_key = _item_key(item)
            device_sn = str(item.get("device_sn") or row_key).strip()
            test_key = _test_key(item)
            if not test_key:
                continue
            identity = identities.get(device_sn) or {}
            # SE13 只下发 Device SN；SN/MAC 以设备回读值为准，未回读时留空。
            # 旧快照里可能已把 SN 回填成 Device SN，同样按“未回读”处理。
            raw_sn = str(item.get("sn") or "").strip()
            if (raw_sn and raw_sn == device_sn and not item.get("sn_readback")
                    and (item.get("sn_from_device") or _order_is_se13(data))):
                raw_sn = ""
            sn = raw_sn or str(identity.get("sn") or "").strip()
            mac0 = str(item.get("mac0") or identity.get("mac0") or "").strip()
            mac1 = str(item.get("mac1") or identity.get("mac1") or "").strip()
            prod = _latest_record(con,
                "SELECT sn0,result,error,finished_at,test_id,device_ip "
                "FROM station_task_runs WHERE sn0=? ORDER BY id DESC LIMIT 1", (test_key,))
            if not prod:
                prod = _latest_record(con,
                    "SELECT sn0,status,error,finished_at,test_id "
                    "FROM production_runs WHERE sn0=? ORDER BY id DESC LIMIT 1", (test_key,))
            if prod:
                prod = {"state": _result_state(prod.get("status", ""), prod.get("result", "")),
                        "status": prod.get("status") or prod.get("result") or "",
                        "error": prod.get("error") or "",
                        "finished_at": prod.get("finished_at") or "",
                        "test_id": prod.get("test_id") or ""}

            iface = _latest_record(con,
                "SELECT test_id,test_type,status,passed,failed,duration_seconds,"
                "created_at,finished_at FROM web_test_records "
                "WHERE serial_number=? AND test_type NOT LIKE '%aging%' "
                "ORDER BY id DESC LIMIT 1", (test_key,))
            if iface:
                iface = {**iface,
                         "state": _result_state(iface.get("status", "")),
                         "time": iface.get("finished_at") or iface.get("created_at") or ""}
            else:
                fill_if = _latest_record(con,
                    "SELECT passed,fail_items,test_type,filled_at FROM idh_fill_history "
                    "WHERE test_code=? AND sn=? AND test_type!='aging' "
                    "ORDER BY id DESC LIMIT 1", (code, test_key))
                if fill_if:
                    try:
                        fi = json.loads(fill_if["fail_items"] or "[]")
                    except Exception:
                        fi = []
                    iface = {
                        "status": "completed" if fill_if["passed"] else "failed",
                        "state": "PASS" if fill_if["passed"] else "FAIL",
                        "test_type": fill_if["test_type"],
                        "time": fill_if["filled_at"] or "",
                        "fail_items": fi,
                        "source": "idh_fill",
                    }

            aging = _latest_record(con,
                "SELECT test_id,test_type,status,passed,failed,duration_seconds,"
                "created_at,finished_at FROM web_test_records "
                "WHERE serial_number=? AND test_type LIKE '%aging%' "
                "ORDER BY id DESC LIMIT 1", (test_key,))
            if aging:
                aging = {**aging,
                         "state": _result_state(aging.get("status", "")),
                         "time": aging.get("finished_at") or aging.get("created_at") or ""}
            else:
                fill_age = _latest_record(con,
                    "SELECT passed,fail_items,test_type,filled_at FROM idh_fill_history "
                    "WHERE test_code=? AND sn=? AND test_type='aging' "
                    "ORDER BY id DESC LIMIT 1", (code, test_key))
                if fill_age:
                    try:
                        fa = json.loads(fill_age["fail_items"] or "[]")
                    except Exception:
                        fa = []
                    aging = {
                        "status": "completed" if fill_age["passed"] else "failed",
                        "state": "PASS" if fill_age["passed"] else "FAIL",
                        "test_type": fill_age["test_type"],
                        "time": fill_age["filled_at"] or "",
                        "fail_items": fa,
                        "source": "idh_fill",
                    }

            results.append({
                "sn": sn,
                "device_sn": device_sn,
                "mac0": mac0,
                "mac1": mac1,
                "key": row_key,
                "test_key": test_key,
                "sn_from_device": bool(item.get("sn_from_device") or not raw_sn),
                "sn_readback": bool(identity.get("sn")),
                "identity_source": identity.get("source") or "",
                "identity_updated_at": identity.get("updated_at") or "",
                "production": prod,
                "interface": iface,
                "aging": aging,
            })

        return {
            "test_code": code,
            "wo_no": row["wo_no"] or "",
            "wo_id": row["wo_id"] or "",
            "product_model": row["product_model"] or "",
            "sn_count": row["sn_count"] or len(results),
            "updated_at": row["updated_at"] or "",
            "order": _display_order(data),
            "items": results,
        }
    finally:
        con.close()


def _normalize_order_data(data: dict, code: str, wo: str = "") -> dict:
    """把 3.0/3.1 接口返回统一成 items/sn_list/test_options，并保存工单测试选项。"""
    data["items"] = _canonical_items(data)
    # 内部任务/号段/回填按测试键（SN 优先）工作；界面展示仍用 items[].sn
    data["sn_list"] = [_test_key(i) for i in data["items"]]
    data["sn_count"] = len(data["items"])
    data["test_code"] = str(data.get("test_code") or code)
    data["wo_id"] = str(data.get("wo_id") or "")
    data["wo_no"] = str(data.get("wo_no") or wo or "")
    data["test_items"] = data.get("test_items") or []
    data["test_options"] = _canonical_test_options(
        data.get("test_items") or data.get("test_options"))
    data["batch_key"] = str(data.get("wo_no") or wo or code)
    try:
        save_batch_options(data["batch_key"], data["test_options"])
    except Exception as e:
        logger.warning(f"保存工单测试选项失败（忽略）: {e}")
    try:
        save_work_order(data)
    except Exception as e:
        logger.warning(f"保存历史工单失败（忽略）: {e}")
    return data


def fetch_work_order(wo_no: str = "", test_code: str = "") -> dict:
    """拉取工单信息 + 待测 SN 列表。

    - 只给产测码：GET /public/test/{test_code}（3.0 推荐）
    - 同时给工单号：GET /public/test/{wo_no}/{test_code}（旧接口兼容）
    """
    cfg = _load()
    wo = (wo_no or cfg.get("wo_no") or "").strip()
    code = normalize_test_code(test_code or cfg.get("test_code") or "")
    if not code:
        raise ValueError("产测码不能为空")
    path = (f"/public/test/{_quote(wo)}/{_quote(code)}" if wo
            else f"/public/test/{_quote(code)}")
    res = _request(cfg, "GET", path)
    if res.get("code") != 0:
        raise RuntimeError(res.get("message") or "拉取工单失败")
    data = _normalize_order_data(res.get("data") or {}, code, wo)
    # 已经回读过设备身份的工单，界面直接显示真实 SN/MAC
    return _apply_identity_overlay(data)


def create_test_task(test_code: str = "") -> dict:
    """3.0.1：凭产测码在 IDH 侧一键创建测试任务，返回快照配置。"""
    cfg = _load()
    code = normalize_test_code(test_code or cfg.get("test_code") or "")
    if not code:
        raise ValueError("产测码不能为空")
    res = _request(cfg, "POST", f"/public/test/{_quote(code)}/task", {})
    if res.get("code") != 0:
        raise RuntimeError(res.get("message") or "创建测试任务失败")
    data = _normalize_order_data(res.get("data") or {}, code, "")
    data["task_message"] = res.get("message") or ""
    return _apply_identity_overlay(data)


def _ensure_fill_history(con) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS idh_fill_history(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            test_code TEXT,
            wo_no TEXT,
            sn TEXT,
            passed INTEGER,
            fail_items TEXT,
            test_type TEXT,
            result_json TEXT,
            filled_at TEXT
        )
    """)
    con.execute("CREATE INDEX IF NOT EXISTS idx_idh_fill_sn "
                "ON idh_fill_history(test_code, sn, test_type)")


def _save_fill_history(con, code: str, wo: str, items: List[dict],
                       batch_type: str) -> None:
    """记录本机向 IDH 回填的结果，供工单历史在没有本地测试记录时兜底展示。"""
    now = datetime.now().isoformat(timespec="seconds")
    _ensure_fill_history(con)
    for item in items:
        con.execute(
            "INSERT INTO idh_fill_history(test_code,wo_no,sn,passed,fail_items,"
            "test_type,result_json,filled_at) VALUES(?,?,?,?,?,?,?,?)",
            (code, wo, item.get("sn", ""), 1 if item.get("passed") else 0,
             json.dumps(item.get("fail_items") or [], ensure_ascii=False),
             item.get("test_type") or batch_type or "interface",
             json.dumps(item.get("result") or {}, ensure_ascii=False), now))
    con.commit()


def _is_identity_conflict(error: object) -> bool:
    """平台明确拒绝改绑（SN/MAC 已属于另一个 Device SN）。

    这类错误重试多少次都不会成功，必须由平台管理员先解绑；不能悄悄降级成
    “只传 Device/MAC”或丢弃 SN，否则平台数据会半更新。
    """
    text = str(error or "")
    keys = (
        "SN 已存在", "SN已存在", "MAC 地址已存在", "MAC已存在",
        "MAC 已存在", "已绑定", "已被绑定", "不能改绑", "已关联",
    )
    return any(k in text for k in keys)


def upload_identity(items: List[dict], wo_no: str = "", test_code: str = "") -> dict:
    """3.0.3：按 Device SN 上传设备实际读取到的 SN/MAC。

    用于不预生成 SN/MAC、只下发 Device SN 的型号（如 SE13）。
    device_sn 必填；sn/mac0/mac1 可选，传了才更新。
    """
    cfg = _load()
    code = normalize_test_code(test_code or cfg.get("test_code") or "")
    if not code:
        raise ValueError("请先配置产测码")
    wo = (wo_no or cfg.get("wo_no") or "").strip()

    normalized = []
    for raw in items or []:
        ds = str(raw.get("device_sn") or raw.get("sn1") or "").strip()
        if not ds:
            continue
        item = {"device_sn": ds}
        for k in ("sn", "mac0", "mac1"):
            v = str(raw.get(k) or "").strip()
            if v:
                item[k] = v
        normalized.append(item)
    if not normalized:
        raise ValueError("没有有效的 Device SN")

    payload = {"items": normalized}
    path = (f"/public/test/{_quote(wo)}/{_quote(code)}/identity" if wo
            else f"/public/test/{_quote(code)}/identity")
    res = _request(cfg, "POST", path, payload)
    if res.get("code") != 0:
        raise RuntimeError(res.get("message") or "上传设备身份失败")
    # 平台回传成功后本地也留一份，工单详情直接展示设备回读值
    for item in normalized:
        record_device_identity(item["device_sn"], item.get("sn", ""),
                               item.get("mac0", ""), item.get("mac1", ""),
                               source="identity")
    d = res.get("data") or {}
    return {
        "updated": int(d.get("updated") or 0),
        "skipped": int(d.get("skipped") or 0),
        "items": d.get("items") or [],
        "message": res.get("message") or "上传成功",
        "wo_id": str(d.get("wo_id") or ""),
        "wo_no": str(d.get("wo_no") or wo),
        "test_code": str(d.get("test_code") or code),
    }


def upload_identity_from_device(device_ip: str, wo_no: str = "",
                                test_code: str = "") -> dict:
    """读取设备 OEM 区实际 SN/Device SN/MAC0/MAC1，再上传到 IDH。"""
    from .oem_service import get_oem_service

    if not str(device_ip or "").strip():
        raise ValueError("device_ip 不能为空")
    oem = get_oem_service().read_device_oem(device_ip)
    device_sn = str(oem.get("sn1") or oem.get("sn0") or "").strip()
    if not device_sn:
        raise ValueError("设备 OEM 区没有 DEVICE_SN")
    item = {"device_sn": device_sn}
    for k in ("sn0", "mac0", "mac1"):
        v = str(oem.get(k) or "").strip()
        if v:
            item["sn" if k == "sn0" else k] = v
    return upload_identity([item], wo_no, test_code)


def _identity_required(wo_no: str, test_code: str, line: str = "") -> bool:
    """判断工单是否需要设备身份回传（SE13 或 sn_required/mac_required=false）。"""
    if str(line or "").upper() == "SE13":
        return True
    code = normalize_test_code(test_code or "") if test_code else ""
    if not code:
        return False
    try:
        con = _results_db()
        try:
            row = con.execute(
                "SELECT payload_json FROM idh_work_orders WHERE test_code=?",
                (code,)).fetchone()
        finally:
            con.close()
        if not row:
            return False
        data = json.loads(row["payload_json"] or "{}")
        if data.get("sn_required") is False or data.get("mac_required") is False:
            return True
        # 兜底：items 里没有独立 SN/MAC，也视为需要设备身份回传
        for item in data.get("items") or []:
            sn = str(item.get("sn") or "").strip()
            ds = str(item.get("device_sn") or "").strip()
            if ds and (not sn or sn == ds) and not (item.get("mac0") or item.get("mac1")):
                return True
    except Exception:
        pass
    return False


def read_device_identity(device_ip: str) -> dict:
    """读取设备 OEM 实际 SN/DEVICE_SN/MAC0/MAC1，返回 identity 上传条目。"""
    from .oem_service import get_oem_service

    if not str(device_ip or "").strip():
        raise ValueError("device_ip 不能为空")
    oem = get_oem_service().read_device_oem(str(device_ip))
    device_sn = str(oem.get("sn1") or oem.get("sn0") or "").strip()
    if not device_sn:
        raise ValueError("设备 OEM 区没有 DEVICE_SN")
    item = {"device_sn": device_sn}
    for k in ("sn0", "mac0", "mac1"):
        v = str(oem.get(k) or "").strip()
        if v:
            item["sn" if k == "sn0" else k] = v
    return item


def upload_device_identity(device_ip: str, wo_no: str = "",
                           test_code: str = "", line: str = "") -> Optional[dict]:
    """读取并上传设备身份（SN/Device SN/MAC0/MAC1），失败入待回传队列。

    与 sync_device_identity 的区别：无论平台是否接受都返回结果字典，
    便于调用方（接口测试回填）把回读字段一并写进测试结果。
    """
    cfg = _load()
    if not (cfg.get("enabled") and cfg.get("base_url")):
        return None
    code = str(test_code or cfg.get("test_code") or "").strip()
    wo = str(wo_no or cfg.get("wo_no") or "").strip()
    if not code or not str(device_ip or "").strip():
        return None
    if not _identity_required(wo, code, line):
        return None

    item = None
    try:
        item = read_device_identity(device_ip)
        record_device_identity(item["device_sn"], item.get("sn", ""),
                               item.get("mac0", ""), item.get("mac1", ""),
                               source="test")
        res = upload_identity([item], wo, code)
        logger.info(f"IDH 身份回传完成: {item['device_sn']} {res.get('updated')}")
        return {**res, "ok": True, "item": item}
    except Exception as e:
        conflict = _is_identity_conflict(e)
        if conflict:
            logger.warning(
                f"IDH 身份回传冲突（不再自动重试，需平台解绑）: "
                f"Device SN={item.get('device_sn') if item else ''} "
                f"SN={item.get('sn') if item else ''} "
                f"MAC0={item.get('mac0') if item else ''}: {e}")
        else:
            logger.warning(f"IDH 身份回传失败，转入待回传队列: {e}")
        try:
            # 读不到设备时无法知道 device_sn，只能记日志；能读到但上传失败则入队
            if item is None:
                item = read_device_identity(device_ip)
                record_device_identity(item["device_sn"], item.get("sn", ""),
                                       item.get("mac0", ""), item.get("mac1", ""),
                                       source="test")
            _enqueue_identity([item], wo, code, str(e), blocked=conflict)
        except Exception as e2:
            logger.warning(f"身份回传入队失败: {e2}")
        return {"ok": False, "conflict": conflict, "error": str(e), "item": item}


def sync_device_identity(device_ip: str, wo_no: str = "", test_code: str = "",
                         line: str = "") -> Optional[dict]:
    """测试结束后读取设备实际身份并上传 IDH；失败进入待回传队列。"""
    res = upload_device_identity(device_ip, wo_no, test_code, line)
    if not res or not res.get("ok"):
        return None
    return {k: v for k, v in res.items() if k not in ("ok", "item")}


def fill_results(results: List[dict], wo_no: str = "", test_code: str = "",
                 test_type: str = "") -> dict:
    """回填 SN 测试结果（批量）。

    test_type: interface（默认，POST .../sn）| aging（POST .../aging）；
    每条结果也可自带 test_type 覆盖整批默认值。
    """
    if not results:
        raise ValueError("没有可回填的结果")
    cfg = _load()
    wo = (wo_no or cfg.get("wo_no") or "").strip()
    code = normalize_test_code(test_code or cfg.get("test_code") or "")
    if not code:
        raise ValueError("请先配置产测码")
    batch_type = str(test_type or "").strip().lower()

    items = []
    for r in results:
        sn = str(r.get("sn") or "").strip()
        if not sn:
            continue
        item = {"sn": sn, "passed": bool(r.get("passed", True)),
                "result": r.get("result") or {}}
        fails = [str(x).strip() for x in (r.get("fail_items") or []) if str(x).strip()]
        if fails:
            item["fail_items"] = fails
        item_type = str(r.get("test_type") or "").strip().lower()
        if item_type:
            item["test_type"] = item_type
        items.append(item)
    if not items:
        raise ValueError("结果中缺少有效 SN")

    payload = {"results": items}
    if batch_type:
        payload["test_type"] = batch_type
    suffix = "aging" if batch_type == "aging" else "sn"
    path = (f"/public/test/{_quote(wo)}/{_quote(code)}/{suffix}" if wo
            else f"/public/test/{_quote(code)}/{suffix}")
    res = _request(cfg, "POST", path, payload)
    if res.get("code") != 0:
        raise RuntimeError(res.get("message") or "回填失败")
    try:
        con = _results_db()
        try:
            _save_fill_history(con, code, wo or (res.get("data") or {}).get("wo_no", ""),
                               items, batch_type or "interface")
        finally:
            con.close()
    except Exception as e:
        logger.warning(f"保存回填历史失败（忽略）: {e}")
    d = res.get("data") or {}
    return {"updated": d.get("updated", len(items)),
            "wo_id": d.get("wo_id", ""), "wo_no": d.get("wo_no", ""),
            "test_code": d.get("test_code", ""),
            "message": res.get("message") or "回填成功"}


def import_work_order_sns(wo_no: str = "", test_code: str = "",
                          line: str = "") -> dict:
    """把工单的待测 SN 导入本地号池。

    号池按 SN0/SN1 成对使用：SN0 取工单的 sn；SN1（OEM 的 DEVICE_SN）优先取
    device_sn，工单只有 Device SN 时两者相同。MAC 仍由操作员在选号弹窗中从
    MAC 号池选择，或按平台下发的配对自动写入。

    开启「本机号段」时只导入本机那一段，其余 SN 留给其它盒子/后续拉取。
    """
    from .oem_service import get_oem_service

    data = fetch_work_order(wo_no, test_code)
    sn_list = data.get("sn_list") or []
    if not sn_list:
        return {"inserted": 0, "skipped": 0, "total": 0,
                "message": "该工单没有待测 SN"}

    cfg = _load()
    line = (line or cfg.get("line") or "SE13").strip()
    wo = (data.get("wo_no") or data.get("test_code") or wo_no
          or normalize_test_code(test_code or cfg.get("test_code") or ""))
    batch = f"IDH-{wo}"
    picked, slice_info = select_station_slice(
        sn_list, cfg["partition"], data.get("production_qty") or 0)
    if slice_info["enabled"] and not picked:
        return {"inserted": 0, "skipped": 0, "total": 0, "batch": batch, "line": line,
                "wo_no": wo, "slice": slice_info,
                "message": f"本机号段（第 {slice_info['index']}/{slice_info['total']} 台）"
                           f"当前没有待测 SN"}

    # 导入记录里带上号段，便于事后核对哪台盒子领了哪一段
    if slice_info["enabled"]:
        rng = slice_info.get("range")
        label = (f"IDH:{wo}:S{rng[0]}-{rng[1]}" if rng
                 else f"IDH:{wo}:M{slice_info['index']}of{slice_info['total']}")
    else:
        label = f"IDH:{wo}"

    svc = get_oem_service()
    svc.ensure_tables()
    con = svc._db()
    inserted, skipped, errors = 0, 0, []
    mac_inserted, mac_skipped = 0, 0
    items = data.get("items") or [{"sn": s} for s in sn_list]
    item_by_test_key = {_test_key(i): i for i in items}
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS idh_pairs(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                line TEXT, sn0 TEXT, mac0 TEXT, mac1 TEXT, batch TEXT,
                UNIQUE(line, sn0)
            )
        """)
        for key in picked:
            # SE13 等 Device SN-only 工单：SN1（OEM 的 DEVICE_SN）必须取平台下发的
            # device_sn，而不是拿 SN0 顶上；工单同时给 SN 和 Device SN 时两者不同。
            item = item_by_test_key.get(key) or {}
            device_sn = str(item.get("device_sn") or "").strip() or key
            sn0 = str(item.get("sn") or "").strip() or device_sn
            # 与 CSV 导入同一套跨产品线判定：他线已用/占用中的号不能再进本线，
            # 否则同一 SN 会被两台设备各烧一次
            action, detail = svc._pool_conflict(con, "oem_sn_pool", "sn0", line, sn0)
            if action != "ok":
                skipped += 1
                if len(errors) < 50:
                    errors.append({"sn": sn0, "reason": f"SN {detail}"})
                continue
            try:
                con.execute(
                    "INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) VALUES(?,?,?,'unused',?)",
                    (line, sn0, device_sn, batch))
                inserted += 1
            except sqlite3.IntegrityError:
                # 唯一约束冲突 = 该 SN 已在本线号池
                skipped += 1
                continue

            # 平台下发的 MAC：写入 MAC 号池，并记录 SN↔MAC 配对（循环任务按配对取号）
            m0_raw = str(item.get("mac0") or "").strip()
            if not m0_raw:
                continue
            try:
                m0 = svc._normalize_mac(m0_raw)
                m1 = svc._normalize_mac(str(item.get("mac1") or m0_raw))
            except Exception as e:
                mac_skipped += 1
                if len(errors) < 50:
                    errors.append({"sn": sn0, "reason": f"MAC 非法: {e}"})
                continue
            if not re.fullmatch(r"[0-9A-F]{12}", m0) or not re.fullmatch(r"[0-9A-F]{12}", m1):
                mac_skipped += 1
                if len(errors) < 50:
                    errors.append({"sn": sn0, "reason": f"MAC 需 12 位十六进制: {m0}/{m1}"})
                continue
            existing = con.execute(
                "SELECT status FROM oem_mac_pool WHERE line=? AND mac0=?",
                (line, m0)).fetchone()
            if existing:
                if existing["status"] != "unused":
                    mac_skipped += 1
                    if len(errors) < 50:
                        errors.append({"sn": sn0, "reason": f"MAC {m0} 已被使用"})
                    continue
            else:
                ma, md = svc._pool_conflict(con, "oem_mac_pool", "mac0", line, m0)
                if ma != "ok":
                    mac_skipped += 1
                    if len(errors) < 50:
                        errors.append({"sn": sn0, "reason": f"MAC {md}"})
                    continue
                try:
                    con.execute(
                        "INSERT INTO oem_mac_pool(line,mac0,mac1,status,batch) "
                        "VALUES(?,?,?,'unused',?)", (line, m0, m1, batch))
                    mac_inserted += 1
                except sqlite3.IntegrityError:
                    mac_skipped += 1
                    continue
            con.execute(
                "INSERT OR REPLACE INTO idh_pairs(line,sn0,mac0,mac1,batch) VALUES(?,?,?,?,?)",
                (line, sn0, m0, m1, batch))
        con.execute(
            "INSERT INTO oem_imports(line,kind,filename,md5,inserted,skipped,batch,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (line, "sn", label, "", inserted, skipped,
             batch, datetime.now().isoformat(timespec="seconds")))
        con.commit()
    finally:
        con.close()
    msg = f"导入 {inserted} 个 SN（跳过 {skipped} 个）"
    if mac_inserted or mac_skipped:
        msg += f"，MAC {mac_inserted} 个（跳过 {mac_skipped} 个）"
    if slice_info["enabled"]:
        rng = slice_info.get("range")
        where = f"尾号 {rng[0]}~{rng[1]}" if rng else f"哈希分片 {slice_info['index']}/{slice_info['total']}"
        msg += f"；本机第 {slice_info['index']}/{slice_info['total']} 台，{where}"
    return {"inserted": inserted, "skipped": skipped, "total": len(picked),
            "mac_inserted": mac_inserted, "mac_skipped": mac_skipped,
            "pending_total": len(sn_list),
            "batch": batch, "line": line, "wo_no": wo,
            "errors": errors, "slice": slice_info,
            "message": msg}


def preview_station_slice(wo_no: str = "", test_code: str = "") -> dict:
    """预览本机号段（只读：拉取 + 切分 + 比对本地号池，不写任何表）。"""
    from .oem_service import get_oem_service

    cfg = _load()
    data = fetch_work_order(wo_no, test_code)
    sn_list = data.get("sn_list") or []
    picked, slice_info = select_station_slice(
        sn_list, cfg["partition"], data.get("production_qty") or 0)

    in_pool = 0
    if picked:
        line = cfg.get("line") or "SE13"
        svc = get_oem_service()
        svc.ensure_tables()
        con = svc._db()
        try:
            # 号池规模不大，整线取出在内存里求交集，避开 SQL 变量上限
            have = {r["sn0"] for r in con.execute(
                "SELECT sn0 FROM oem_sn_pool WHERE line=?", (line,))}
            in_pool = sum(1 for s in picked if s in have)
        finally:
            con.close()

    return {"wo_no": data.get("wo_no") or wo_no,
            "production_qty": data.get("production_qty") or 0,
            "pending_total": len(sn_list),
            "slice": slice_info,
            "in_pool": in_pool,
            "sample": picked[:_MAX_SAMPLE]}


def release_work_order_pool(wo_no: str = "", dry_run: bool = True,
                            line: str = "") -> dict:
    """释放本机「本工单 + 未使用」的号：只删 oem_sn_pool 的 unused 行。

    已用/失败行与 oem_bindings 全部保留（绑定记录是追溯依据）；
    删除前先落一份 CSV，出问题能查删了哪些号。
    """
    from .oem_service import get_oem_service

    cfg = _load()
    wo = (wo_no or cfg.get("wo_no") or "").strip()
    if not wo:
        raise ValueError("工单号不能为空")
    line = (line or cfg.get("line") or "SE13").strip()
    batch = f"IDH-{wo}"

    svc = get_oem_service()
    svc.ensure_tables()
    con = svc._db()
    try:
        rows = con.execute(
            "SELECT sn0, sn1 FROM oem_sn_pool WHERE line=? AND batch=? AND status='unused' "
            "ORDER BY id", (line, batch)).fetchall()
        counts = {r["status"]: r["c"] for r in con.execute(
            "SELECT status, COUNT(*) c FROM oem_sn_pool WHERE line=? AND batch=? GROUP BY status",
            (line, batch))}
        result = {"wo_no": wo, "line": line, "batch": batch, "dry_run": bool(dry_run),
                  "to_release": len(rows), "released": 0,
                  "kept_used": counts.get("used", 0),
                  "kept_other": sum(counts.get(k, 0) for k in ("reserved", "burning", "failed")),
                  "counts": counts, "csv": "",
                  "sample": [r["sn0"] for r in rows[:_MAX_SAMPLE]]}
        if dry_run or not rows:
            return result

        # 先落审计 CSV，再删；落盘失败就不删，宁可留着也不能丢审计
        import csv as _csv
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_dir = svc._line_dir(line) / "released"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{wo}_{ts}.csv"
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = _csv.writer(f)
            w.writerow(["sn0", "sn1", "batch", "status"])
            for r in rows:
                w.writerow([r["sn0"], r["sn1"], batch, "unused"])
        cur = con.execute(
            "DELETE FROM oem_sn_pool WHERE line=? AND batch=? AND status='unused'",
            (line, batch))
        con.commit()
        result["released"] = cur.rowcount
        result["csv"] = str(path)
        logger.info(f"释放本机号段: {wo} line={line} released={cur.rowcount} csv={path}")
        return result
    finally:
        con.close()


def maybe_auto_release(wo_no: str = "", trigger: str = "batch_fill") -> Optional[dict]:
    """回填成功后的自动释放。

    只在本机号段启用时才做——没开号段就释放会把刚导入、还没测的号全删掉。
    trigger="single_fill"（单台自动回填）默认不释放，避免测到一半池子被清空。
    """
    try:
        cfg = _load()
        part = cfg["partition"]
        if not part.get("enabled"):
            return None
        if trigger == "batch_fill" and not part.get("auto_release"):
            return None
        if trigger == "single_fill" and not part.get("release_on_single_fill"):
            return None
        return release_work_order_pool(wo_no, dry_run=False)
    except Exception as e:
        logger.warning(f"自动释放本机号段失败（忽略，不影响回填）: {e}")
        return None


def build_result_payload(test_id: str, sn: str, passed: bool, detail: dict) -> dict:
    return {"sn": sn, "passed": passed, "result": detail or {}}


# ---------------------------------------------------------------------------
# 本机号段：多台盒子同时生产时，各自只领工单的一段，避免抢同一个 SN
#
# sn_list 只含 pending（已回填的会从列表消失），所以**不能按列表下标切**——
# 位置会随回填漂移。归属一律按 SN 自身判定：
#   tail 模式：取 SN 末尾连续数字，落在本机区间才算（如 00008 → 8）
#   mod  模式：md5(sn) % 共几台 == 本机第几台 - 1（尾号非数字的工单兜底）
# ---------------------------------------------------------------------------

def _tail_digits(part: dict, production_qty: int = 0) -> int:
    """SN 末尾取几位作为序号。

    不能直接取「末尾连续数字」——像 BCCC8F26120600008 会把日期 261206 也吞进去。
    工单生产数量决定位数：400 台 → 取末 3 位（00008→8、00100→100）。
    """
    explicit = int(part.get("tail_digits") or 0)
    if explicit > 0:
        return explicit
    qty = int(production_qty or 0)
    if qty > 0:
        return len(str(qty))
    return 5


def sn_partition_key(sn: str, digits: int = 0) -> Optional[int]:
    """SN 末尾数字按指定位数取值（digits=0 时取全部末尾数字）；不是数字结尾返回 None。"""
    m = _TAIL_RE.search(str(sn or "").strip())
    if not m:
        return None
    tail = m.group(1)
    if digits and len(tail) >= digits:
        tail = tail[-digits:]
    return int(tail)


def _mod_bucket(sn: str, total: int) -> int:
    digest = hashlib.md5(str(sn).encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % max(1, total)


def segment_range(part: dict, production_qty: int = 0,
                  sn_list: Optional[List[str]] = None, digits: int = 0) -> tuple:
    """返回 (start, end, size, source)；无法推算时 start/end 为 None。

    段长优先用手填的 segment_size；没填则 ceil(production_qty / total)，
    工单没给生产数量时退化为 ceil(最大尾号 / total)。
    """
    total = max(1, int(part.get("total") or 1))
    index = min(max(1, int(part.get("index") or 1)), total)
    size = int(part.get("segment_size") or 0)
    source = "manual"
    if size <= 0:
        base = int(production_qty or 0)
        if base <= 0 and sn_list:
            tails = [k for k in (sn_partition_key(s, digits) for s in sn_list) if k is not None]
            base = max(tails) if tails else 0
        if base <= 0:
            return None, None, 0, ""
        size = math.ceil(base / total)
        source = "production_qty" if production_qty else "max_tail"
    return (index - 1) * size + 1, index * size, size, source


def select_station_slice(sn_list: List[str], part: dict,
                         production_qty: int = 0) -> tuple:
    """按本机号段筛 SN，返回 (本段列表, 统计)。未启用号段时原样返回。"""
    sn_list = [str(s).strip() for s in (sn_list or []) if str(s).strip()]
    digits = _tail_digits(part, production_qty)
    stats = {
        "enabled": bool(part.get("enabled")),
        "index": int(part.get("index") or 1),
        "total": int(part.get("total") or 1),
        "mode": "off", "tail_digits": digits,
        "range": None, "range_source": "",
        "matched": len(sn_list), "pending_total": len(sn_list),
        "skipped_no_tail": 0,
    }
    if not stats["enabled"]:
        return sn_list, stats

    # auto：整个列表的 SN 都以数字结尾才用 tail，否则用 mod（不会静默丢号）
    mode = str(part.get("mode") or "auto")
    keys = [sn_partition_key(s, digits) for s in sn_list]
    if mode == "auto":
        mode = "tail" if sn_list and all(k is not None for k in keys) else "mod"
    stats["mode"] = mode

    if mode == "tail":
        start, end, size, source = segment_range(part, production_qty, sn_list, digits)
        stats.update({"range": [start, end] if start else None,
                      "range_source": source, "segment_size": size})
        if start is None:
            # 连最大尾号都推不出来（列表为空或全非数字）：不猜，交回全部由操作员判断
            stats["matched"] = len(sn_list)
            return sn_list, stats
        picked = [s for s, k in zip(sn_list, keys) if k is not None and start <= k <= end]
        stats["skipped_no_tail"] = sum(1 for k in keys if k is None)
        stats["matched"] = len(picked)
        return picked, stats

    bucket = stats["index"] - 1
    picked = [s for s in sn_list if _mod_bucket(s, stats["total"]) == bucket]
    stats["matched"] = len(picked)
    return picked, stats


def _sn_in_interface_claims(sn: str, test_code: str) -> bool:
    """接口循环按工单顺序认领的 SN 也视为本工单有效 SN（无 OEM 绑定记录）。"""
    code = normalize_test_code(test_code or "")
    if not code or not sn:
        return False
    con = _results_db()
    try:
        row = con.execute(
            "SELECT 1 FROM interface_loop_sn_claims "
            "WHERE test_code=? AND device_sn=? LIMIT 1", (code, sn)).fetchone()
        return bool(row)
    except Exception:
        return False
    finally:
        con.close()


def _sn_in_work_order(sn: str, cfg: dict, wo: str = "") -> bool:
    """判断 SN 是否属于当前工单批次且烧录成功（用于自动回填前置校验）。"""
    import sqlite3
    wo = (wo or cfg.get("wo_no") or cfg.get("test_code") or "").strip()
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
        if row:
            return True
        # SE13 / 只有 Device SN 的工单不会产生 oem_bindings；接口测试仍应回填。
        # 该 SN 在本工单 items 里即视为有效（成功/失败都上报）。
        try:
            order = con.execute(
                "SELECT payload_json FROM idh_work_orders "
                "WHERE wo_no=? OR test_code=? LIMIT 1", (wo, wo)).fetchone()
            data = json.loads((order[0] if order else "") or "{}")
            if (data.get("sn_required") is False
                    or data.get("mac_required") is False):
                for item in data.get("items") or []:
                    if sn in (str(item.get("device_sn") or "").strip(),
                              str(item.get("sn") or "").strip()):
                        return True
        except Exception:
            pass
        return False
    except Exception:
        return False
    finally:
        con.close()


def format_fail_item(label: str, msg: str) -> str:
    """把步骤名/消息整理成不重复的失败项，例如「以太网检测」。"""
    def clean(s: str) -> str:
        s = re.sub(r"^\s*步骤\s*", "", str(s or "").strip())
        s = re.sub(r"\s*(失败|通过|跳过)\s*$", "", s).strip()
        return s

    left, right = clean(label), clean(msg)
    if not left:
        return right
    if not right or left == right:
        return left
    # 消息只是步骤名的重复（如「步骤 以太网检测 失败」）时只保留步骤名
    if left in right and len(right) <= len(left) + 10:
        return left
    if right in left:
        return left
    return f"{left}: {right}"


def _task_fail_items(task: dict) -> List[str]:
    """从测试记录中提取失败项（步骤名 + 消息），供 IDH 展示具体失败事项。"""
    items: List[str] = []
    for raw in task.get("fail_items") or []:
        text = str(raw or "").strip()
        if text:
            items.append(text)
    for step in task.get("steps") or []:
        if str(step.get("result") or "").lower() not in ("fail", "failed"):
            continue
        label = str(step.get("step_label") or step.get("step_name") or "").strip()
        msg = str(step.get("message") or "").strip()
        text = format_fail_item(label, msg)
        if text and text not in items:
            items.append(text)
    if not items:
        err = str(task.get("error_message") or "").strip()
        if err:
            items.append(err)
    return items


def _looks_like_timeout(task: dict) -> bool:
    """老化日志监控/步骤超时：用于把上传原因标记成 timeout。"""
    parts = [str(task.get("error_message") or ""), str(task.get("message") or "")]
    for step in task.get("steps") or []:
        if isinstance(step, dict):
            parts.append(str(step.get("message") or ""))
            parts.append(str(step.get("step_name") or ""))
    text = " ".join(parts).lower()
    return ("超时" in text) or ("timeout" in text) or ("timed out" in text)


def upload_test_log(task: dict, test_type: str = "interface",
                    reason: str = "", cfg: Optional[dict] = None) -> str:
    """把测试日志上传到 IDH /public/test/.../log，返回 log_url。

    - aging：aging_<test_id>.log + syslog_<test_id>.log
    - interface：syslog_<test_id>.log + run_<test_id>.jsonl
    - 只上传一次；失败保留本地日志，不单独重传（结果回填的 outbox 会保留
      已成功拿到的 log_url）。
    """
    cfg = cfg or _load()
    if not (cfg.get("enabled") and cfg.get("base_url")):
        return ""
    p = task.get("params") or {}
    wo = str(task.get("wo_no") or p.get("wo_no") or cfg.get("wo_no") or "").strip()
    code = str(task.get("test_code") or p.get("test_code")
               or cfg.get("test_code") or "").strip()
    if not code:
        return ""
    try:
        code = normalize_test_code(code)
    except ValueError:
        return ""
    sn = str(task.get("serial_number") or task.get("board_sn") or "").strip()
    test_id = str(task.get("test_id") or "").strip()
    if not sn or not test_id:
        return ""

    if test_type == "aging":
        names = (("aging", f"aging_{test_id}.log"),
                 ("syslog", f"syslog_{test_id}.log"))
    else:
        names = (("syslog", f"syslog_{test_id}.log"),
                 ("run", f"run_{test_id}.jsonl"))

    chunks = []
    for label, name in names:
        path = Config.LOG_DIR / name
        try:
            if path.is_file() and path.stat().st_size > 0:
                data = path.read_bytes().replace(b"\x00", b"")
                if data:
                    chunks.append((label, name, data))
        except Exception as e:
            logger.warning(f"读取 {label} 日志失败（忽略）: {e}")
    if not chunks:
        logger.info(f"{test_type} 日志不存在，跳过上传: test_id={test_id}")
        return ""

    blob = b"".join(
        f"===== {label} ({name}) =====\n".encode("utf-8") + data + b"\n"
        for label, name, data in chunks)
    blob = blob.replace(b"\x00", b"")
    limit = 20 * 1024 * 1024
    if len(blob) > limit:
        note = f"[日志超过 {limit} 字节，已截断，只保留最后 {limit} 字节]\n".encode()
        blob = note + blob[-(limit - len(note)):]

    path = (f"/public/test/{_quote(wo)}/{_quote(code)}/log" if wo
            else f"/public/test/{_quote(code)}/log")
    url = (cfg.get("base_url") or "").rstrip("/") + path
    filename = f"{sn}_{test_id}_{reason or 'log'}.txt"
    try:
        _throttle()
        timeout = max(60.0, float(cfg.get("timeout") or 15))
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(
                url,
                files={"file": (filename, blob, "text/plain")},
                data={"sn": sn, "test_id": test_id,
                      "reason": reason or "", "test_type": test_type})
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        payload = resp.json()
        if payload.get("code") not in (0, None):
            raise RuntimeError(str(payload.get("message") or payload)[:200])
        log_url = str((payload.get("data") or {}).get("url") or "")
        if log_url:
            logger.info(f"{test_type} 日志已上传: {log_url} ({len(blob)}B)")
        return log_url
    except Exception as e:
        logger.warning(f"{test_type} 日志上传失败（保留本地日志，不重传）: {e}")
        return ""


def upload_aging_log(task: dict, reason: str = "",
                     cfg: Optional[dict] = None) -> str:
    """兼容旧调用：老化日志上传。"""
    return upload_test_log(task, "aging", reason, cfg)

def auto_fill_on_complete(task: dict) -> Optional[dict]:
    """测试完成时的自动回填入口（失败只记日志，不影响测试主流程）。

    只回填「本工单批次烧录成功」的 SN，避免工程调试的测试被当作正式结果上报。
    test_type 含 aging 的走老化接口，其余走接口测试接口。
    """
    log_url = ""
    try:
        cfg = _load()
        _p = task.get("params") or {}
        wo = str(task.get("wo_no") or _p.get("wo_no") or cfg.get("wo_no") or "").strip()
        code = str(task.get("test_code") or _p.get("test_code")
                   or cfg.get("test_code") or "").strip()
        if cfg.get("enabled") and cfg.get("base_url") and code:
            # 设备身份回传与结果回填开关独立：即使 auto_fill 关闭也应补身份
            identity_item = None
            try:
                identity_res = upload_device_identity(
                    str(task.get("device_ip") or _p.get("device_ip") or ""),
                    wo, code,
                    str(task.get("product_model") or _p.get("line") or _p.get("product") or ""))
                identity_item = (identity_res or {}).get("item")
            except Exception as _e:
                logger.warning(f"IDH 身份回传异常（忽略）: {_e}")
        else:
            identity_item = None
        if not (cfg.get("enabled") and cfg.get("auto_fill")):
            return None
        if not (cfg.get("base_url") and code):
            return None
        status = task.get("status")
        if status not in ("completed", "failed"):
            logger.info(f"IDH 自动回填跳过：测试状态为 {status}")
            return None
        sn = (task.get("serial_number") or task.get("board_sn") or "").strip()
        if not sn:
            logger.info("IDH 自动回填跳过：测试记录中无 SN")
            return None
        if (not _sn_in_work_order(sn, cfg, wo or code)
                and not _sn_in_interface_claims(sn, code)):
            logger.info(f"IDH 自动回填跳过：SN {sn} 不属于工单 {wo or code} 的烧录批次")
            return None
        passed = (status == "completed")
        is_aging = "aging" in str(task.get("test_type") or "").lower()
        test_type = "aging" if is_aging else "interface"
        fail_items = [] if passed else _task_fail_items(task)
        # 测试结束/失败/超时：先把日志传到 IDH，URL 随后写进结果。
        # interface 也走 /public/test/.../log，test_type=interface。
        reason = ("completed" if status == "completed"
                  else ("timeout" if _looks_like_timeout(task) else "failed"))
        try:
            log_url = upload_test_log(
                task, "aging" if is_aging else "interface", reason, cfg=cfg)
        except Exception as _e:
            logger.warning(f"测试日志上传异常（忽略）: {_e}")
        detail = {
            "test_id": task.get("test_id", ""),
            "product_model": task.get("product_model", ""),
            "test_type": test_type,
            "total_steps": task.get("total_steps", 0),
            "passed": task.get("passed", 0),
            "failed": task.get("failed", 0),
            "duration_seconds": task.get("duration_seconds", 0),
        }
        if log_url:
            detail["log_url"] = log_url
        # SE13 / Device-SN-only 工单：把设备回读的 SN/Device SN/MAC0/MAC1
        # 一并随测试结果上报，成功和失败都带。
        if identity_item:
            for key in ("sn", "device_sn", "mac0", "mac1"):
                val = str(identity_item.get(key) or "").strip()
                if val:
                    detail[key] = val
        if fail_items:
            detail["fail_items"] = fail_items
        res = fill_results([{"sn": sn, "passed": passed, "result": detail,
                             "fail_items": fail_items, "test_type": test_type}],
                           wo, code, test_type=test_type)
        # 直连成功：作废该 SN 在队列里的旧报文体，避免补传时用旧结果覆盖新结果
        supersede_pending(sn)
        logger.info(f"IDH 自动回填完成: sn={sn} passed={passed} {res}")
        # 单台回填默认不释放（会把还没测的号一起删掉），仅在显式开启时执行
        maybe_auto_release(wo or code or "", trigger="single_fill")
        return res
    except Exception as e:
        # 产线断网/IDH 不可达时不丢结果：落本地待回传队列，后台自动补传
        logger.warning(f"IDH 自动回填失败，转入待回传队列: {e}")
        try:
            cfg = _load()
            _p = task.get("params") or {}
            q_wo = str(task.get("wo_no") or _p.get("wo_no")
                       or cfg.get("wo_no") or "").strip()
            q_code = str(task.get("test_code") or _p.get("test_code")
                         or cfg.get("test_code") or "").strip()
            q_type = ("aging" if "aging" in str(task.get("test_type") or "").lower()
                      else "interface")
            q_fails = ([] if task.get("status") == "completed"
                       else _task_fail_items(task))
            _enqueue(
                test_id=str(task.get("test_id", "")),
                sn=(task.get("serial_number") or task.get("board_sn") or "").strip(),
                passed=(task.get("status") == "completed"),
                detail={
                    "test_id": task.get("test_id", ""),
                    "product_model": task.get("product_model", ""),
                    "test_type": q_type,
                    "total_steps": task.get("total_steps", 0),
                    "passed": task.get("passed", 0),
                    "failed": task.get("failed", 0),
                    "duration_seconds": task.get("duration_seconds", 0),
                    **({"fail_items": q_fails} if q_fails else {}),
                    **({"log_url": log_url} if log_url else {}),
                },
                wo_no=q_wo,
                test_code=q_code,
                fail_items=q_fails,
                test_type=q_type,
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
             wo_no: str, test_code: str, error: str = "",
             fail_items: Optional[List[str]] = None,
             test_type: str = "",
             identity_items: Optional[List[dict]] = None) -> int:
    """写入待回传记录；同一 test_id+sn 只保留一条（更新报文体）。

    主库正忙（database is locked）时重试几次，仍失败则把报文体落盘，
    绝不能因为入队失败把这条结果彻底丢掉。identity_items 非空表示身份回传。
    """
    if identity_items is not None:
        item = {"kind": "identity", "items": list(identity_items),
                "wo_no": wo_no, "test_code": test_code}
    else:
        item = {"sn": sn, "passed": bool(passed), "result": detail or {},
                "wo_no": wo_no, "test_code": test_code}
        if fail_items:
            item["fail_items"] = list(fail_items)
        if test_type:
            item["test_type"] = test_type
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
        blocked = con.execute(
            "SELECT COUNT(*) FROM idh_outbox WHERE status='blocked'").fetchone()[0]
        return {"pending": pending, "sent": sent, "dead": dead, "blocked": blocked,
                "items": [dict(r) for r in rows]}
    finally:
        con.close()




def _mark_outbox_blocked(outbox_id: int, error: str) -> None:
    if not outbox_id:
        return
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    con = sqlite3.connect(str(_outbox_db()), timeout=10)
    try:
        _ensure_outbox(con)
        con.execute(
            "UPDATE idh_outbox SET status='blocked', last_error=?, updated_at=? WHERE id=?",
            (str(error)[:500], now, outbox_id))
        con.commit()
    finally:
        con.close()


def _enqueue_identity(items: List[dict], wo_no: str, test_code: str,
                      error: str = "", blocked: bool = False) -> int:
    ds = str((items[0] if items else {}).get("device_sn") or "unknown")
    outbox_id = _enqueue(test_id=f"identity:{test_code}:{ds}", sn=ds, passed=True,
                         detail={}, wo_no=wo_no, test_code=test_code, error=error,
                         identity_items=items)
    if blocked:
        _mark_outbox_blocked(outbox_id, error)
    return outbox_id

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
                    "SELECT * FROM idh_outbox WHERE status IN ('pending','blocked') "
                    "ORDER BY id ASC"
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
                    "WHERE id=? AND status IN ('pending','blocked')", (now, row["id"]))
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
                    if item.get("kind") == "identity":
                        upload_identity(item.get("items") or [],
                                        item.get("wo_no", ""), item.get("test_code", ""))
                    else:
                        fill_results(
                            [{"sn": item.get("sn", ""), "passed": bool(item.get("passed", False)),
                              "result": item.get("result") or {},
                              "fail_items": item.get("fail_items") or [],
                              "test_type": item.get("test_type") or ""}],
                            wo_no=item.get("wo_no", ""), test_code=item.get("test_code", ""),
                            test_type=item.get("test_type") or "",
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
                    # 身份冲突是平台侧绑定问题，重试不会成功；直接 blocked，
                    # 管理员解绑后点“立即补传”(force) 会重新处理 blocked 行。
                    if (item is not None and item.get("kind") == "identity"
                            and _is_identity_conflict(last_error)):
                        status = "blocked"
                    else:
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



def upload_aging_history(test_id: str, full: bool = False) -> Optional[dict]:
    """把一次老化历史（元数据 + summary/full 归档）上传到 IDH。

    接口约定见 docs/aging-history-idh-api.md：
      POST /public/test/{wo}/{code}/aging/history        元数据
      POST /public/test/{code}/aging/history/{id}/file   归档 zip（kind=summary|full）
    """
    cfg = _load()
    if not (cfg.get("enabled") and cfg.get("base_url")):
        return None
    try:
        from .result_service import ResultService
        from . import aging_archive
        detail = ResultService().get_test_detail(test_id)
    except Exception as e:
        logger.warning(f"读取老化历史失败 [{test_id}]: {e}")
        return None
    if not detail:
        return None
    code = str(detail.get("test_code") or cfg.get("test_code") or "").strip()
    if not code:
        return None
    try:
        code = normalize_test_code(code)
    except ValueError:
        return None
    wo = str(detail.get("wo_no") or cfg.get("wo_no") or "").strip()
    status = str(detail.get("status") or "")
    result = "pass" if status == "completed" else "fail"

    body = {
        "test_id": test_id,
        "sn": detail.get("serial_number") or "",
        "device_sn": detail.get("device_sn") or "",
        "wo_no": wo,
        "product_model": detail.get("product_model") or "",
        "status": status,
        "result": result,
        "aging_time": detail.get("aging_time") or 0,
        "loop": detail.get("loop") or 0,
        "reboot": detail.get("reboot") or 0,
        "max_temp": detail.get("max_temp"),
        "avg_temp": detail.get("avg_temp"),
        "module_summary": detail.get("module_summary") or {},
        "fail_items": detail.get("fail_items") or [],
        "ai_level": detail.get("ai_level") or "",
        "started_at": detail.get("created_at") or "",
        "finished_at": detail.get("finished_at") or "",
    }
    path = f"/public/test/{_quote(code)}/aging/history"
    try:
        res = _request(cfg, "POST", path, body)
        data = res.get("data") or {}
        history_id = str(data.get("history_id") or "")
        if not history_id:
            raise RuntimeError(res.get("message") or "IDH 未返回 history_id")
    except Exception as e:
        logger.warning(f"老化历史上传失败（元数据）[{test_id}]: {e}")
        _update_history_sync(test_id, "meta_failed", "")
        outbox_add(test_id, full, f"元数据: {e}")
        return {"ok": False, "error": str(e)}

    # 归档 zip（summary/full 由归档目录内容决定）
    zip_path = None
    try:
        zip_path = aging_archive.zip_archive(test_id)
    except Exception as e:
        logger.warning(f"打包老化归档失败 [{test_id}]: {e}")
    if not zip_path or not zip_path.is_file():
        _update_history_sync(test_id, "file_missing", "")
        outbox_add(test_id, full, "归档 zip 不存在")
        return {"ok": False, "history_id": history_id, "error": "archive zip missing"}

    url = (cfg.get("base_url") or "").rstrip("/") + \
        f"/public/test/{_quote(code)}/aging/history/{_quote(history_id)}/file"
    try:
        _throttle()
        timeout = max(120.0, float(cfg.get("timeout") or 15) * 10)
        with httpx.Client(timeout=timeout) as client, open(zip_path, "rb") as f:
            resp = client.post(
                url,
                files={"file": (zip_path.name, f, "application/zip")},
                data={"kind": "full" if full else "summary"},
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        payload = resp.json()
        file_url = str(((payload.get("data") or {}).get("url")) or "")
        _update_history_sync(test_id, "ok", file_url)
        logger.info(f"老化历史已上传 IDH: {test_id} kind={'full' if full else 'summary'} {file_url}")
        return {"ok": True, "history_id": history_id, "url": file_url}
    except Exception as e:
        logger.warning(f"老化历史上传失败（文件）[{test_id}]: {e}")
        _update_history_sync(test_id, "file_failed", "")
        outbox_add(test_id, full, f"文件: {e}")
        return {"ok": False, "history_id": history_id, "error": str(e)}
    finally:
        try:
            if zip_path and zip_path.exists():
                zip_path.unlink()
        except Exception:
            pass


def _update_history_sync(test_id: str, status: str, url: str) -> None:
    import sqlite3
    try:
        con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=10)
        try:
            con.execute(
                "UPDATE web_test_records SET idh_sync_status=?, idh_log_url=? "
                "WHERE test_id=?", (status, url, test_id))
            con.commit()
        finally:
            con.close()
    except Exception as e:
        logger.warning(f"保存 IDH 同步状态失败 [{test_id}]: {e}")


# ---------------- 老化历史 IDH 上传 outbox ----------------
_OUTBOX_LOCK = threading.Lock()
_OUTBOX_STARTED = False
_OUTBOX_FILE = "aging_idh_outbox.json"


def _outbox_path():
    return Path(Config.DATA_DIR) / _OUTBOX_FILE


def _outbox_read() -> list:
    p = _outbox_path()
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _outbox_write(items: list) -> None:
    p = _outbox_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def outbox_add(test_id: str, full: bool, error: str = "") -> None:
    now = time.time()
    with _OUTBOX_LOCK:
        items = [i for i in _outbox_read() if i.get("test_id") != test_id]
        items.append({"test_id": test_id, "full": bool(full),
                      "attempts": 0, "next_at": now + 300,
                      "last_error": error[:300]})
        _outbox_write(items)


def _outbox_update(test_id: str, **fields) -> None:
    with _OUTBOX_LOCK:
        items = _outbox_read()
        for it in items:
            if it.get("test_id") == test_id:
                it.update(fields)
        _outbox_write(items)


def _outbox_remove(test_id: str) -> None:
    with _OUTBOX_LOCK:
        items = [i for i in _outbox_read() if i.get("test_id") != test_id]
        _outbox_write(items)


def retry_aging_outbox(limit: int = 5) -> list:
    """重试待补传的老化历史；返回本轮结果。"""
    cfg = _load()
    if not (cfg.get("enabled") and cfg.get("base_url")):
        return []
    now = time.time()
    due = [i for i in _outbox_read() if float(i.get("next_at") or 0) <= now]
    results = []
    for item in due[:limit]:
        test_id = str(item.get("test_id") or "")
        if not test_id:
            _outbox_remove(test_id)
            continue
        try:
            res = upload_aging_history(test_id, bool(item.get("full")))
        except Exception as e:
            res = {"ok": False, "error": str(e)}
        if res and res.get("ok"):
            _outbox_remove(test_id)
            results.append({"test_id": test_id, "ok": True})
        else:
            attempts = int(item.get("attempts") or 0) + 1
            delay = min(6 * 3600, 300 * (2 ** min(attempts, 7)))
            _outbox_update(test_id, attempts=attempts, next_at=time.time() + delay,
                           last_error=str((res or {}).get("error") or "")[:300])
            results.append({"test_id": test_id, "ok": False, "attempts": attempts})
    return results


def outbox_status() -> list:
    return _outbox_read()


def _outbox_loop() -> None:
    while True:
        try:
            retry_aging_outbox()
        except Exception as e:
            logger.warning(f"老化历史 outbox 重试异常: {e}")
        time.sleep(600)


def ensure_aging_outbox_scheduler() -> None:
    global _OUTBOX_STARTED
    with _OUTBOX_LOCK:
        if _OUTBOX_STARTED:
            return
        _OUTBOX_STARTED = True
    threading.Thread(target=_outbox_loop, name="aging-idh-outbox",
                     daemon=True).start()
