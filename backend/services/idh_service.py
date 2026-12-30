"""IDH 协同平台对接

对接总管理平台（IDH）的公开产测接口：
  GET  /public/test/{wo_no}/{test_code}        拉取工单生产信息 + 待测 SN
  POST /public/test/{wo_no}/{test_code}/sn     回填 SN 测试结果

设计要点：
- 工单号/产测码保存在平台配置（cfg/idh_config.json），不写入日志、不返回前端明文
- 拉取的待测 SN 可直接导入本地号池（按工单批次），沿用现有选号烧录流程
- 测试完成后可按 SN 回填结果；支持手动回填与自动回填开关
- 限流：按平台地址分桶（默认 25 次/60s，可在 rate_limit 配置），窗口满时
  有界等待；平台 429 按 Retry-After 标记冷却并转入 outbox 延后重传，
  不直接抛异常丢日志/结果（多工位、多产测平台并发场景）
"""
import hashlib
import json
import logging
import math
import random
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import List, Optional

import httpx

from ..config import Config

logger = logging.getLogger(__name__)

CONFIG_PATH = Config.CFG_DIR / "idh_config.json"

# 板端 /usr/sbin/read_oem.sh 按 count=17 读 DEVICE_SN；返工 reburn 的
# new_device_sn 超过 17 字节会被截断，平台侧在创建/认领时先拒绝。
DEVICE_SN_MAX_BYTES = 17

# 本进程内的令牌窗口限流：默认每 60 秒最多 25 次（平台上限 30，留余量）。
# 4 个平台/多工位场景下可在 cfg/idh_config.json 的 rate_limit 调整；
# 限流不再直接抛异常给调用方丢失日志/结果，而是有界等待，超过等待时间后
# 抛 IdhRateLimitedError，由 outbox 延后重试（不计失败次数）。
_RATE_WINDOW = 60.0
_RATE_MAX = 25
_RATE_MAX_WAIT = 5.0


class IdhRateLimitedError(RuntimeError):
    """IDH 平台限流（本地令牌窗口或服务端 429）。可延后重试，不应算作失败。"""

    def __init__(self, message: str, retry_after: float = 0.0):
        super().__init__(message)
        self.retry_after = max(0.0, float(retry_after or 0.0))


ORDER_CANCELLED_MESSAGE = "工单已取消，产测码已失效"
ORDER_NOT_FOUND_MESSAGE = "工单不存在，产测码无效"


class IdhHttpError(RuntimeError):
    """IDH HTTP 非 2xx 错误；status_code 供调用方区分 409 幂等 / 400 非重试。"""

    def __init__(self, message: str, status_code: int = 0):
        super().__init__(message)
        self.status_code = int(status_code or 0)


class _RateState:
    def __init__(self):
        self.lock = threading.Lock()
        self.calls: List[float] = []
        self.blocked_until = 0.0


_rate_states = {}
_rate_states_lock = threading.Lock()
# flush_outbox 等后台补传不阻塞等待本地限流，没令牌就立刻抛给上层延后重试
_rate_local = threading.local()


def _rate_state(cfg: Optional[dict]) -> _RateState:
    base = str((cfg or {}).get("base_url") or "").rstrip("/").lower()
    key = base or "_default"
    with _rate_states_lock:
        st = _rate_states.get(key)
        if st is None:
            st = _RateState()
            _rate_states[key] = st
        return st


def _rate_params(cfg: Optional[dict]) -> tuple:
    rl = (cfg or {}).get("rate_limit") or {}
    try:
        max_req = int(rl.get("max_requests", _RATE_MAX))
    except (TypeError, ValueError):
        max_req = _RATE_MAX
    try:
        window = float(rl.get("window_seconds", _RATE_WINDOW))
    except (TypeError, ValueError):
        window = _RATE_WINDOW
    try:
        max_wait = float(rl.get("max_wait_seconds", _RATE_MAX_WAIT))
    except (TypeError, ValueError):
        max_wait = _RATE_MAX_WAIT
    return max(1, max_req), max(0.1, window), max(0.0, max_wait)


def _effective_max_wait(cfg: Optional[dict]) -> float:
    override = getattr(_rate_local, "max_wait", None)
    if override is not None:
        return max(0.0, float(override))
    return _rate_params(cfg)[2]


def _retry_after_seconds(headers, default: float = 5.0) -> float:
    """解析 Retry-After（秒数或 HTTP 日期），失败返回默认值。"""
    try:
        raw = headers.get("Retry-After") if headers is not None else None
    except Exception:
        raw = None
    raw = str(raw or "").strip()
    if not raw:
        return float(default)
    try:
        return max(0.5, float(raw))
    except (TypeError, ValueError):
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            now = datetime.now(dt.tzinfo) if dt.tzinfo else datetime.now()
            return max(0.5, (dt - now).total_seconds())
    except Exception:
        pass
    return float(default)


def _mark_rate_limited(cfg: Optional[dict], retry_after: float) -> None:
    state = _rate_state(cfg)
    # 多产测平台同时收到同一个 429 时加一点抖动，避免整批在同一秒重试
    jitter = random.uniform(0.0, min(2.0, max(0.0, retry_after) * 0.1))
    until = time.monotonic() + max(0.5, float(retry_after or 0.0)) + jitter
    with state.lock:
        state.blocked_until = max(state.blocked_until, until)


def _reset_rate_limit() -> None:
    """测试/配置切换用：清空本进程限流状态。"""
    with _rate_states_lock:
        _rate_states.clear()


DEFAULTS = {
    "enabled": False,
    "base_url": "",            # 形如 http://10.80.40.x:8080
    "wo_no": "",
    "test_code": "",           # 8 位产测码，不回显
    "auto_fill": True,         # 测试完成后自动回填
    "timeout": 15,
    # IDH 单文件上限（MB）。nginx 已提到 520m，留 20MB multipart 余量。
    # 历史配置 max_archive_mb 继续兼容。
    "idh_file_max_mb": 500,
    "max_archive_mb": 512,
    "line": "SE13",            # 导入号池时的产品线
    # 按平台地址限流：多工位/多平台共享 IDH 配额时可调低，避免平台 429
    "rate_limit": {
        "max_requests": 25,     # 每个窗口内最多请求数
        "window_seconds": 60,   # 窗口长度（秒）
        "max_wait_seconds": 5,  # 本地限流时最多等待多久，超时交给 outbox 延后
    },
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


class _RequestBudget:
    """线程内临时覆盖 IDH HTTP 超时/本地限流等待（停止/恢复后台清理用）。

    不改全局 cfg，也不改变各接口函数签名，避免破坏已有调用方和测试 mock。
    """

    def __init__(self, timeout: Optional[float] = None,
                 max_wait: Optional[float] = None):
        self.timeout = timeout
        self.max_wait = max_wait
        self._old_timeout = None
        self._old_timeout_set = False
        self._old_max_wait = None
        self._old_max_wait_set = False

    def __enter__(self):
        if self.timeout is not None:
            self._old_timeout = getattr(_rate_local, "timeout", None)
            self._old_timeout_set = hasattr(_rate_local, "timeout")
            _rate_local.timeout = float(self.timeout)
        if self.max_wait is not None:
            self._old_max_wait = getattr(_rate_local, "max_wait", None)
            self._old_max_wait_set = hasattr(_rate_local, "max_wait")
            _rate_local.max_wait = max(0.0, float(self.max_wait))
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.timeout is not None:
            if self._old_timeout_set:
                _rate_local.timeout = self._old_timeout
            else:
                try:
                    del _rate_local.timeout
                except AttributeError:
                    pass
        if self.max_wait is not None:
            if self._old_max_wait_set:
                _rate_local.max_wait = self._old_max_wait
            else:
                try:
                    del _rate_local.max_wait
                except AttributeError:
                    pass
        return False


def request_budget(timeout: Optional[float] = None,
                   max_wait: Optional[float] = None) -> _RequestBudget:
    """后台清理/恢复路径的 IDH 请求预算：HTTP 超时上限 + 可选限流等待上限。"""
    return _RequestBudget(timeout=timeout, max_wait=max_wait)


def _load() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
    except Exception:
        data = {}
    cfg = dict(DEFAULTS)
    cfg["partition"] = dict(DEFAULTS["partition"])   # 深拷贝，避免改到模块级默认值
    cfg["rate_limit"] = dict(DEFAULTS["rate_limit"])
    cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
    # partition/rate_limit 是嵌套 dict，整体覆盖会丢默认键，这里逐键合并
    part = data.get("partition")
    if isinstance(part, dict):
        cfg["partition"].update({k: v for k, v in part.items() if k in DEFAULTS["partition"]})
    rl = data.get("rate_limit")
    if isinstance(rl, dict):
        cfg["rate_limit"].update({k: v for k, v in rl.items() if k in DEFAULTS["rate_limit"]})
    return cfg


def _norm_rate_limit(rl: dict, base: Optional[dict] = None) -> dict:
    """校验限流配置：只允许正数，避免写坏后完全发不出去或无限等待。"""
    out = dict(DEFAULTS["rate_limit"])
    if isinstance(base, dict):
        out.update({k: base[k] for k in out if k in base})
    if not isinstance(rl, dict):
        return out
    for key in ("max_requests", "window_seconds", "max_wait_seconds"):
        if key in rl and rl[key] not in (None, ""):
            try:
                val = float(rl[key])
            except (TypeError, ValueError):
                raise ValueError(f"限流参数 {key} 必须是数字")
            if key == "max_requests":
                if val < 1:
                    raise ValueError("限流 max_requests 必须 ≥ 1")
                out[key] = int(val)
            elif key == "window_seconds":
                if val < 1:
                    raise ValueError("限流 window_seconds 必须 ≥ 1")
                out[key] = val
            else:
                if val < 0:
                    raise ValueError("限流 max_wait_seconds 不能为负")
                out[key] = val
    return out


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


def _apply_throttle(cfg: Optional[dict]) -> None:
    """以指定 cfg 调用 _throttle；保持 _throttle() 无参签名兼容测试 mock。"""
    _rate_local.cfg = cfg
    try:
        _throttle()
    finally:
        try:
            del _rate_local.cfg
        except AttributeError:
            pass


def _throttle(cfg: Optional[dict] = None) -> None:
    """按平台地址限流：先等有令牌，再发请求，不再直接抛异常丢日志。

    多工位/多平台时，如果本地窗口满了，最多等待 max_wait_seconds；
    仍轮不到就抛 IdhRateLimitedError，由 outbox 按 retry_after 延后重试
    （不计入 MAX_ATTEMPTS，避免短时限流把结果打成 dead）。
    """
    if cfg is None:
        cfg = getattr(_rate_local, "cfg", None)
    if cfg is None:
        try:
            cfg = _load()
        except Exception:
            cfg = {}
    state = _rate_state(cfg)
    max_req, window, max_wait = _rate_params(cfg)
    max_wait = _effective_max_wait(cfg)
    deadline = time.monotonic() + max_wait
    while True:
        now = time.monotonic()
        with state.lock:
            state.calls[:] = [t for t in state.calls if now - t < window]
            if now < state.blocked_until:
                wait = state.blocked_until - now
            elif len(state.calls) >= max_req:
                wait = window - (now - state.calls[0]) + 0.01
            else:
                state.calls.append(now)
                return
        if time.monotonic() + wait > deadline:
            raise IdhRateLimitedError(
                f"IDH 请求过于频繁，已延后重试（约 {max(1, int(wait))}s 后）",
                retry_after=wait)
        time.sleep(min(max(0.05, wait), 0.5))


_VERSION_CACHE: dict[str, str] = {}


def client_version() -> str:
    """当前平台版本（发给 IDH 做旧客户端门禁）。"""
    if "v" in _VERSION_CACHE:
        return _VERSION_CACHE["v"]
    ver = ""
    for rel in ("VERSION", "../VERSION"):
        try:
            from pathlib import Path
            pth = Path(__file__).resolve().parent.parent.parent / rel
            ver = pth.read_text(encoding="utf-8").strip().splitlines()[0].strip()
            if ver:
                break
        except Exception:
            continue
    _VERSION_CACHE["v"] = ver or "unknown"
    return _VERSION_CACHE["v"]


def platform_id() -> str:
    """平台标识（默认主机名；多盒子共用同一 IDH 时用于区分归属）。"""
    try:
        cfg = _load()
        pid = str(cfg.get("platform_id") or "").strip()
        if pid:
            return pid
    except Exception:
        pass
    try:
        import socket
        return socket.gethostname() or "product-test"
    except Exception:
        return "product-test"


class SnPoolExhausted(RuntimeError):
    """工单已无 pending SN：任务应暂停，绝不回绕。"""

    def __init__(self, pool: dict | None = None, message: str = ""):
        self.pool = pool or {}
        super().__init__(message or "工单 SN 已用完：无 pending（未测）SN，不允许回绕")


def _sn_pool_call(method: str, path: str, body: dict | None = None) -> dict:
    cfg = _load()
    res = _request(cfg, method, path, body)
    if res.get("code") != 0:
        raise RuntimeError(res.get("message") or "SN 池接口失败")
    return res.get("data") or {}


def sn_pool_claim(test_code: str, station_no: str = "", task_id: str = "",
                  test_type: str = "interface") -> dict:
    """向 IDH 原子领号。exhausted 抛 SnPoolExhausted；IDH 不可达直接抛错（不回退快照）。"""
    code = normalize_test_code(test_code)
    if not code:
        raise ValueError("产测码不能为空")
    data = _sn_pool_call("POST", f"/public/test/{_quote(code)}/sn/reserve", {
        "station_no": str(station_no or ""),
        "platform_id": platform_id(),
        "task_id": str(task_id or ""),
        "test_type": test_type,
    })
    if str(data.get("status") or "") == "exhausted":
        raise SnPoolExhausted(data.get("pool") or {}, str(data.get("message") or ""))
    return data


def sn_pool_borrow(test_code: str, device_sn: str, task_id: str = "",
                   platform_id_override: str = "") -> dict:
    """老化借号：只借指定这块板的 SN，不改变它的 used/unused 状态。"""
    code = normalize_test_code(test_code)
    if not code:
        raise ValueError("产测码不能为空")
    data = _sn_pool_call("POST", f"/public/test/{_quote(code)}/sn/reserve", {
        "station_no": "",
        "platform_id": platform_id_override or platform_id(),
        "task_id": str(task_id or ""),
        "test_type": "aging",
        "device_sn": str(device_sn or ""),
    })
    return data


def sn_pool_renew(test_code: str, device_sn: str, reserve_token: str,
                  test_type: str = "interface") -> dict:
    code = normalize_test_code(test_code)
    return _sn_pool_call("POST", f"/public/test/{_quote(code)}/sn/renew", {
        "device_sn": device_sn, "reserve_token": reserve_token,
        "test_type": test_type})


def sn_pool_result(test_code: str, device_sn: str, reserve_token: str, *,
                   passed: bool, test_id: str = "", status: str = "",
                   result: dict | None = None,
                   test_type: str = "interface") -> dict:
    code = normalize_test_code(test_code)
    return _sn_pool_call("POST", f"/public/test/{_quote(code)}/sn/result", {
        "device_sn": device_sn, "reserve_token": reserve_token,
        "passed": bool(passed), "test_id": test_id, "status": status,
        "result": result or {}, "test_type": test_type})


def sn_pool_release(test_code: str, device_sn: str, reserve_token: str,
                    reason: str = "cancel",
                    test_type: str = "interface") -> dict:
    code = normalize_test_code(test_code)
    return _sn_pool_call("POST", f"/public/test/{_quote(code)}/sn/release", {
        "device_sn": device_sn, "reserve_token": reserve_token,
        "reason": reason, "test_type": test_type})


def sn_pool_summary(test_code: str) -> dict:
    code = normalize_test_code(test_code)
    return _sn_pool_call("GET", f"/public/test/{_quote(code)}/sn/summary")


def _request(cfg: dict, method: str, path: str, body: Optional[dict] = None) -> dict:
    if not cfg.get("enabled"):
        raise ValueError("IDH 对接未启用，请先在「IDH 工单」页打开「启用对接」")
    base = (cfg.get("base_url") or "").rstrip("/")
    if not base:
        raise ValueError("未配置 IDH 平台地址")
    url = f"{base}{path}"
    data = None
    headers = {"Accept": "application/json",
               "X-Client-Version": client_version(),
               "X-Platform-Id": platform_id()}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    _apply_throttle(cfg)
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    override = getattr(_rate_local, "timeout", None)
    timeout = float(override if override is not None
                    else (cfg.get("timeout") or 15))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="ignore")
        if e.code == 429:
            retry_after = _retry_after_seconds(getattr(e, "headers", None))
            _mark_rate_limited(cfg, retry_after)
            raise IdhRateLimitedError(
                f"IDH 平台限流（HTTP 429），约 {max(1, int(retry_after))}s 后重试",
                retry_after=retry_after)
        if e.code == 410:
            raise IdhHttpError(ORDER_CANCELLED_MESSAGE, status_code=410)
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
        raise IdhHttpError(f"IDH 返回错误：{msg}", status_code=e.code)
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
        "rate_limit": cfg.get("rate_limit", DEFAULTS["rate_limit"]),
    }


def normalize_test_code(code) -> str:
    """产测码归一化：4–32 位字母数字，去掉空格/连字符并转大写。

    生产码为 8 位；返工码为 `<原码>RW<n>`（无连字符，通常 10–12 位，
    如 AATEKHP8RW1）。长度范围与 IDH 保持一致。
    """
    raw = str(code or "").strip()
    if not raw:
        return ""
    clean = re.sub(r"[\s\-]", "", raw).upper()
    if not re.fullmatch(r"[0-9A-Z]{4,32}", clean):
        raise ValueError("产测码为 4-32 位字母数字")
    return clean


def update_config(payload: dict) -> dict:
    cfg = _load()
    for key in ("enabled", "base_url", "wo_no", "auto_fill", "line"):
        if key in payload and payload[key] is not None:
            cfg[key] = payload[key]
    if "partition" in payload and payload["partition"] is not None:
        cfg["partition"] = _norm_partition(payload["partition"], cfg["partition"])
    if "rate_limit" in payload and payload["rate_limit"] is not None:
        cfg["rate_limit"] = _norm_rate_limit(
            payload["rate_limit"], cfg.get("rate_limit"))
    if cfg.get("line") not in ("A2", "SE9", "SE13", "SM13"):
        raise ValueError(f"产品线取值非法: {cfg.get('line')!r}")
    # 产测码：留空表示保持不变；4–32 位字母数字（生产 8 位，返工 9–16 位）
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
    is_rework = str(data.get("order_type") or "").strip().lower() == "rework"
    if is_rework:
        # 返工：SE13 / sn_required=false 才是 device-only；SM13 返工虽
        # mac_required=false，但仍按 SN0（模组标签）处理，不能清空 sn。
        device_only_order = (_order_is_se13(data)
                             or data.get("sn_required") is False)
    else:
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
            # 返工单透传：来源/策略/新号/条目状态（旧生产单没有这些字段，保持原样）
            for k in ("source_wo_no", "source_wo_id", "source_status",
                      "identity_policy", "action", "new_device_sn",
                      "identity_key", "claim_identity",
                      "status", "reason", "replaced_by"):
                if k in x:
                    item[k] = str(x.get(k) or "").strip()
            if "allow_retest" in x:
                item["allow_retest"] = bool(x.get("allow_retest"))
        else:
            continue
        # 老数据只有 SN 时，用 SN 当 Device SN 兜底（identity 接口要求 device_sn）；
        # 返工 SM13（清单给 SN0，DEVICE_SN 等板端回读）保留空 device_sn。
        had_device_sn = bool(device_sn)
        if not device_sn and not (is_rework and sn_raw and not device_only_order):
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


def get_work_order_snapshot(test_code: str, wo_no: str = "") -> dict:
    """读取本地工单快照 payload（test_code 优先，其次 wo_no）；没有返回 {}。"""
    try:
        code = normalize_test_code(test_code or "") if test_code else ""
    except Exception:
        code = ""
    if not code and not wo_no:
        return {}
    con = _results_db()
    try:
        _ensure_work_orders_table(con)
        row = None
        if code:
            row = con.execute(
                "SELECT payload_json FROM idh_work_orders WHERE test_code=?",
                (code,)).fetchone()
        if not row and wo_no:
            row = con.execute(
                "SELECT payload_json FROM idh_work_orders WHERE wo_no=? "
                "ORDER BY updated_at DESC LIMIT 1", (str(wo_no).strip(),)).fetchone()
        if not row:
            return {}
        return json.loads(row["payload_json"] or "{}")
    except Exception:
        return {}
    finally:
        con.close()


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
        row = {
            "device_sn": ds,
            "sn": str(item.get("sn") or ds).strip(),
            "mac0": str(item.get("mac0") or "").strip(),
            "mac1": str(item.get("mac1") or "").strip(),
        }
        # 返工条目附加字段：供 claim_rework_item / 接口循环按策略识别
        for k in ("new_device_sn", "source_wo_no", "source_status",
                  "identity_policy", "action", "status", "reason",
                  "identity_key", "claim_identity", "replaced_by"):
            if k in item:
                row[k] = str(item.get(k) or "").strip()
        out.append(row)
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


def _claim_item_keys(item: dict) -> set[str]:
    """工单行可用于认领的身份键：DEVICE_SN + SN（SM13 的 SN0）。

    返工 SM13 清单只给 SN0、DEVICE_SN 可空；SE13 device-only 的 sn 为空，
    只有 device_sn 参与匹配。
    """
    keys = set()
    for k in ("device_sn", "sn"):
        v = str(item.get(k) or "").strip()
        if v:
            keys.add(v)
    return keys


def claim_work_order_sn_value(test_code: str, wo_no: str, device_sn: str,
                              task_id: str,
                              allow_retest: bool = False,
                              match_sn: bool = False,
                              claim_key: str = "") -> tuple[bool, str]:
    """按设备实际 DEVICE_SN 认领工单 SN（集群/手动测试用）。

    与顺序 claim 不同：这里必须认领板上已经存在的 SN，不能随意换号。
    allow_retest=True（返工单）时，已有 passed 记录的 SN 允许重测并转回
    in_progress；默认 False 保持生产路径语义（passed 仍拒绝）。
    match_sn=True（返工 SM13 按 SN0 认领）时同时用 items[].sn 匹配。
    claim_key：认领表（interface_loop_sn_claims.device_sn）的落库键；返工
    reburn 传 claim_identity（新号），成员校验仍用传入的旧 identity_key；
    默认空串表示与 device_sn 相同（生产路径行为不变）。
    返回 (ok, reason)；reason=not_in_work_order/already_passed/in_use/defective 等。
    """
    code = normalize_test_code(test_code)
    ds = str(device_sn or "").strip()
    if not code or not ds or not task_id:
        return False, "missing_args"
    items = _work_order_claim_items(code, wo_no)
    if match_sn:
        hit = any(ds in _claim_item_keys(x) for x in items)
    else:
        hit = any(str(x.get("device_sn") or "").strip() == ds for x in items)
    if not hit:
        return False, "not_in_work_order"

    # 认领表键：返工 reburn 用 claim_identity（新号），成员校验仍用旧 identity_key
    ds = str(claim_key or ds).strip()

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
        reusable = ("in_progress", "failed")
        if allow_retest:
            reusable = reusable + ("passed",)
        if row["task_id"] == task_id and row["status"] in reusable:
            con.execute(
                "UPDATE interface_loop_sn_claims SET status='in_progress', "
                "updated_at=? WHERE test_code=? AND device_sn=?",
                (now, code, ds))
            con.commit()
            return True, "reused"
        status = str(row["status"] or "")
        if status == "passed":
            if not allow_retest:
                con.commit()
                return False, "already_passed"
            # 返工允许已 PASS 重测：仅当旧任务仍在跑时拒绝抢占
            old = _old_claim_task_status(con, row["task_id"])
            if old in ("running", "pausing", "paused"):
                con.commit()
                return False, "in_use"
            con.execute(
                "UPDATE interface_loop_sn_claims SET task_id=?, status='in_progress', "
                "updated_at=? WHERE test_code=? AND device_sn=?",
                (task_id, now, code, ds))
            con.commit()
            return True, "retest"
        if status in ("in_progress", "burned"):
            con.commit()
            return False, "in_use"
        if status == "defective":
            con.commit()
            return False, "defective"
        if status == "failed" or allow_retest:
            # 失败 SN 允许复测，但旧任务仍在跑时不能抢；
            # 返工单对 stopped/unknown 等非占用状态同样允许重测。
            old = _old_claim_task_status(con, row["task_id"])
            if old in ("running", "pausing", "paused"):
                con.commit()
                return False, "in_use"
            con.execute(
                "UPDATE interface_loop_sn_claims SET task_id=?, status='in_progress', "
                "updated_at=? WHERE test_code=? AND device_sn=?",
                (task_id, now, code, ds))
            con.commit()
            return True, ("retry" if status == "failed" else "retest")
        con.commit()
        return False, "bad_status"
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def _old_claim_task_status(con, old_task_id: str) -> str:
    try:
        old = con.execute(
            "SELECT status FROM interface_loop_tasks WHERE id=?",
            (old_task_id,)).fetchone()
    except Exception:
        old = None
    return str(old["status"] or "") if old else ""


def _is_rework_test_code(test_code: str) -> bool:
    """本地工单快照是否返工单（用于跨返工单 claim 冲突判定）。"""
    code = normalize_test_code(test_code) if test_code else ""
    if not code:
        return False
    try:
        con = _results_db()
        try:
            _ensure_work_orders_table(con)
            row = con.execute(
                "SELECT payload_json FROM idh_work_orders WHERE test_code=?",
                (code,)).fetchone()
        finally:
            con.close()
        if not row:
            return False
        data = json.loads(row["payload_json"] or "{}")
        return str(data.get("order_type") or "").strip().lower() == "rework"
    except Exception:
        return False


def _rework_claim_identity_aliases(test_code: str, claimed_sn: str) -> set[str]:
    """把返工单 claim 行的键映射回该条目的全部身份键（跨返工单冲突用）。

    claim 表按 claim_identity 落库：reburn 条目的键是新号，keep 是旧号；
    为兼容旧数据同时接受 identity_key/device_sn/sn/new_device_sn。
    """
    aliases = {str(claimed_sn or "").strip()}
    aliases.discard("")
    try:
        snap = get_work_order_snapshot(test_code, "")
    except Exception:
        snap = {}
    for it in (snap.get("items") or []):
        if not isinstance(it, dict):
            continue
        item_keys = set()
        for k in ("device_sn", "sn", "identity_key", "claim_identity",
                  "new_device_sn"):
            v = str(it.get(k) or "").strip()
            if v:
                item_keys.add(v)
        ik = (str(it.get("identity_key") or "").strip()
              or str(it.get("device_sn") or "").strip()
              or str(it.get("sn") or "").strip())
        if not ik:
            continue
        item_keys.add(ik)
        ci = (str(it.get("claim_identity") or "").strip()
              or str(it.get("new_device_sn") or "").strip() or ik)
        item_keys.add(ci)
        if aliases & item_keys:
            aliases |= item_keys
    return aliases


def claim_rework_item(test_code: str, wo_no: str, line: str,
                      device_sn: str, sn0: str = "", task_id: str = "",
                      allow_retest: bool = True) -> tuple[bool, str]:
    """返工专用认领：按产品线解析匹配键后复用 claim_work_order_sn_value。

    - SE13：只按 DEVICE_SN（sn1）匹配清单；
    - SM13/其它：SN0 优先命中清单，DEVICE_SN 兜底。
    - 同名 SN 已在其他返工单 claim → 拒绝（in_use）。
    """
    code = normalize_test_code(test_code)
    ds = str(device_sn or "").strip()
    s0 = str(sn0 or "").strip()
    if not code or not task_id or not (ds or s0):
        return False, "missing_args"
    items = _work_order_claim_items(code, wo_no)
    keys_by_item = [(x, _claim_item_keys(x)) for x in items]
    for _it in items:
        _new = str(_it.get("new_device_sn") or "").strip()
        if (_new and len(_new.encode("utf-8")) > DEVICE_SN_MAX_BYTES):
            return False, "DEVICE_SN 最长 17 字节"

    def _reburn_old_key(val: str) -> str:
        """reburn 写后回读：板端已是 new_device_sn，仍按清单旧键 claim。"""
        if not val:
            return ""
        for x, _keys in keys_by_item:
            if str(x.get("new_device_sn") or "").strip() == val:
                return (str(x.get("device_sn") or "").strip()
                        or str(x.get("sn") or "").strip())
        return ""

    key = ""
    if str(line or "").upper() == "SE13":
        if ds and any(ds in keys for _x, keys in keys_by_item):
            key = ds
        elif _reburn_old_key(ds):
            key = _reburn_old_key(ds)
    else:
        if s0 and any(s0 in keys for _x, keys in keys_by_item):
            key = s0
        elif ds and any(ds in keys for _x, keys in keys_by_item):
            key = ds
        elif _reburn_old_key(ds):
            key = _reburn_old_key(ds)
        elif s0:
            key = s0
    if not key:
        return False, "not_in_work_order"

    # 匹配用旧号 identity_key；claim/burn 用 claim_identity（reburn=新号）
    matched = None
    for _x, _keys in keys_by_item:
        if (key in _keys
                or str(_x.get("new_device_sn") or "").strip() == key):
            matched = _x
            break
    identity_key = str((matched or {}).get("identity_key") or key).strip()
    claim_identity = str((matched or {}).get("claim_identity") or "").strip()
    if not claim_identity:
        claim_identity = (str((matched or {}).get("new_device_sn") or "").strip()
                          or identity_key)

    # 跨返工单冲突：其他返工单的 claim 行可能按 claim_identity(新号)落库，
    # 需按各自快照映射回该条目的全部身份键（旧号/新号），再与本次
    # identity_key/claim_identity 比对（含 reburn 新号被另一单当旧号的链式场景）。
    probes = {v for v in (identity_key, claim_identity) if v}
    try:
        con = _results_db()
        try:
            _ensure_claim_table(con)
            rows = con.execute(
                "SELECT test_code,device_sn FROM interface_loop_sn_claims "
                "WHERE test_code<>? AND status IN "
                "('in_progress','burned','passed')", (code,)).fetchall()
        finally:
            con.close()
        for other in rows:
            other_code = str(other["test_code"] or "")
            if not _is_rework_test_code(other_code):
                continue
            other_claim = str(other["device_sn"] or "").strip()
            if not other_claim:
                continue
            if probes & _rework_claim_identity_aliases(other_code, other_claim):
                return False, "in_use"
    except Exception:
        pass
    # SE13 只按 DEVICE_SN 匹配；SM13 可能用 SN0 命中（item.device_sn 与 SN0 不同）
    is_se13 = str(line or "").upper() == "SE13"
    return claim_work_order_sn_value(code, wo_no, key, task_id,
                                     allow_retest=allow_retest,
                                     match_sn=not is_se13,
                                     claim_key=claim_identity)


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


def _rework_keys(item: dict, test_key: str) -> list[str]:
    """返工条目反查候选键：旧测试键优先，其次新号/身份键。"""
    keys = [test_key] + [str(item.get(k) or "").strip() for k in
                         ("new_device_sn", "claim_identity", "identity_key")]
    return list(dict.fromkeys(k for k in keys if k))


def _rework_lookup(con, code: str, keys: list[str], test_key: str,
                   aging: bool) -> tuple:
    """返工条目查结果：先候选键 / 同产测码 ref_sn，再回退同单旧号 test_key。

    reburn 测试记录的 serial_number 是新 DEVICE_SN，旧号记录可能属于生产单
    或其它返工单；查询统一限定 test_code=code，避免旧号遮蔽/跨单串单。
    旧 fill_history 可能 sn 为空，用 result_json 的 device_sn/ref_sn 兜底。
    """
    marks = ",".join("?" * len(keys))
    new_keys = [k for k in keys if k != test_key] or [test_key]
    new_marks = ",".join("?" * len(new_keys))
    web_kind = "LIKE '%aging%'" if aging else "NOT LIKE '%aging%'"
    fill_kind = "= 'aging'" if aging else "!= 'aging'"
    web = _latest_record(con,
        "SELECT test_id,test_type,status,passed,failed,skipped,duration_seconds,"
        "created_at,finished_at FROM web_test_records "
        f"WHERE test_code=? AND test_type {web_kind} AND "
        f"(serial_number IN ({new_marks}) OR "
        "CASE WHEN json_valid(params) "
        f"THEN json_extract(params,'$.ref_sn') END IN ({marks})) "
        "ORDER BY id DESC LIMIT 1", (code, *new_keys, *keys))
    if not web:
        web = _latest_record(con,
            "SELECT test_id,test_type,status,passed,failed,skipped,duration_seconds,"
            "created_at,finished_at FROM web_test_records "
            f"WHERE test_code=? AND serial_number=? AND test_type {web_kind} "
            "ORDER BY id DESC LIMIT 1", (code, test_key))
    if web:
        return web, None
    fill = _latest_record(con,
        "SELECT passed,fail_items,test_type,filled_at FROM idh_fill_history "
        f"WHERE test_code=? AND test_type {fill_kind} AND (sn IN ({new_marks}) OR "
        "CASE WHEN json_valid(result_json) THEN json_extract(result_json,'$.device_sn') END IN ("
        f"{marks}) OR "
        "CASE WHEN json_valid(result_json) THEN json_extract(result_json,'$.ref_sn') END IN ("
        f"{marks})) ORDER BY id DESC LIMIT 1", (code, *new_keys, *keys, *keys))
    if not fill:
        fill = _latest_record(con,
            "SELECT passed,fail_items,test_type,filled_at FROM idh_fill_history "
            f"WHERE test_code=? AND sn=? AND test_type {fill_kind} "
            "ORDER BY id DESC LIMIT 1", (code, test_key))
    return None, fill


def get_work_order_detail(test_code: str) -> dict:
    """工单快照 + 每个 SN 最近的生产 / 接口 / 老化结果。

    返工条目：reburn 测试记录的 serial_number 是新 DEVICE_SN，而清单 test_key
    是旧号；查不到时按候选键（new_device_sn/claim_identity/identity_key）与
    params.ref_sn 回退，并增补 new_device_sn/claim_identity 字段。
    """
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

            # 返工条目：候选键 + 同产测码 params.ref_sn 优先，旧号回退也限定
            # test_code=code（仅 order_type=='rework'，生产单零影响）。
            rework = str(data.get("order_type") or "").strip().lower() == "rework"
            keys = _rework_keys(item, test_key) if rework else []
            iface = None
            fill_if = None
            if rework:
                iface, fill_if = _rework_lookup(con, code, keys, test_key, aging=False)
            else:
                iface = _latest_record(con,
                    "SELECT test_id,test_type,status,passed,failed,skipped,duration_seconds,"
                    "created_at,finished_at FROM web_test_records "
                    "WHERE serial_number=? AND test_type NOT LIKE '%aging%' "
                    "ORDER BY id DESC LIMIT 1", (test_key,))
            if iface:
                iface = {**iface,
                         "state": _result_state(iface.get("status", "")),
                         "time": iface.get("finished_at") or iface.get("created_at") or ""}
            else:
                if not rework:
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

            aging = None
            fill_age = None
            if rework:
                aging, fill_age = _rework_lookup(con, code, keys, test_key, aging=True)
            else:
                aging = _latest_record(con,
                    "SELECT test_id,test_type,status,passed,failed,skipped,duration_seconds,"
                    "created_at,finished_at FROM web_test_records "
                    "WHERE serial_number=? AND test_type LIKE '%aging%' "
                    "ORDER BY id DESC LIMIT 1", (test_key,))
            if aging:
                aging = {**aging,
                         "state": _result_state(aging.get("status", "")),
                         "time": aging.get("finished_at") or aging.get("created_at") or ""}
            else:
                if not rework:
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
                "new_device_sn": str(item.get("new_device_sn") or "").strip(),
                "claim_identity": str(item.get("claim_identity") or "").strip(),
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
    # 返工单字段透传（旧生产单没有这些字段时按生产单兼容）
    order_type = str(data.get("order_type") or "").strip().lower()
    if order_type not in ("production", "rework"):
        # 兼容未升级的 IDH：有返工特征时按返工处理，其余按生产单
        has_rework_marker = (
            bool(str(data.get("rework_of_test_code") or "").strip())
            or bool(data.get("origin_wo_nos"))
            or bool(str(data.get("origin_wo_no") or "").strip())
            or any(str(i.get("new_device_sn") or "").strip()
                   for i in (data.get("items") or []) if isinstance(i, dict))
        )
        order_type = "rework" if has_rework_marker else "production"
    data["order_type"] = order_type
    if order_type == "rework":
        # 返工单缺省允许已 PASS 重测；显式 false 才关闭
        _retest = data.get("allow_retest")
        data["allow_retest"] = True if _retest is None else bool(_retest)
    else:
        data["allow_retest"] = False
    origin = data.get("origin_wo_nos")
    if isinstance(origin, str):
        origin = [origin]
    if not isinstance(origin, list):
        origin = [data.get("origin_wo_no")] if data.get("origin_wo_no") else []
    data["origin_wo_nos"] = [
        s for s in dict.fromkeys(str(x).strip() for x in origin if str(x or "").strip())
    ]
    # rework_of_test_code 仅作展示/追溯，可空；不参与认领/回填逻辑
    data["rework_of_test_code"] = str(data.get("rework_of_test_code") or "").strip()
    data["inherited_from_wo_no"] = str(data.get("inherited_from_wo_no") or "").strip()
    for key in ("sn_required", "mac_required"):
        if key in data and data[key] is not None:
            data[key] = bool(data[key])
    # 返工单 readiness：ready=false（如 rework_sn_not_assigned）必须透传到创建接口
    if "ready" in data and data.get("ready") is not None:
        data["ready"] = bool(data.get("ready"))
    elif order_type == "rework":
        data["ready"] = bool(data["items"])
    data["reason"] = str(data.get("reason") or "").strip()
    if "blocked_count" in data:
        try:
            data["blocked_count"] = int(data.get("blocked_count") or 0)
        except (TypeError, ValueError):
            data["blocked_count"] = 0
    # 内部任务/号段/回填按测试键（SN 优先）工作；界面展示仍用 items[].sn
    data["sn_list"] = [_test_key(i) for i in data["items"]]
    data["sn_count"] = len(data["items"])
    data["test_code"] = str(data.get("test_code") or code)
    data["wo_id"] = str(data.get("wo_id") or "")
    data["wo_no"] = str(data.get("wo_no") or wo or "")
    data["test_items"] = data.get("test_items") or []
    # 平台下发口径：
    # - 显式 test_options 是“已勾选结果”，优先级最高；
    # - test_items 只有条目带 enabled/value 时才是勾选结果，否则是可用目录；
    # - 生产单沿用历史口径（目录即默认全量）；
    # - 返工单的目录不能默认全选，否则接口循环会跑全部测试项
    #   （I-09 keep 首轮 stopped 的根因）。
    raw_opts = data.get("test_options")
    catalog = data["test_items"]
    if raw_opts:
        opts_source = raw_opts
    elif any(isinstance(i, dict) and ("enabled" in i or "value" in i)
             for i in catalog):
        opts_source = catalog
    elif order_type == "production":
        opts_source = catalog
    else:
        opts_source = {}
    data["test_options"] = _canonical_test_options(opts_source)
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


def _is_rework_order(con, code: str, wo: str = "") -> bool:
    """本地工单快照是否为返工单（查不到/异常按生产单处理）。"""
    try:
        _ensure_work_orders_table(con)
        row = con.execute(
            "SELECT payload_json FROM idh_work_orders WHERE test_code=?",
            (code,)).fetchone()
        if not row and wo:
            row = con.execute(
                "SELECT payload_json FROM idh_work_orders WHERE wo_no=? "
                "ORDER BY updated_at DESC LIMIT 1", (wo,)).fetchone()
        if not row:
            return False
        data = json.loads(row["payload_json"] or "{}")
        return str(data.get("order_type") or "").strip().lower() == "rework"
    except Exception:
        return False


def _save_fill_history(con, code: str, wo: str, items: List[dict],
                       batch_type: str) -> None:
    """记录本机向 IDH 回填的结果，供工单历史在没有本地测试记录时兜底展示。"""
    now = datetime.now().isoformat(timespec="seconds")
    _ensure_fill_history(con)
    rework = _is_rework_order(con, code, wo)
    for item in items:
        if rework:
            # 返工 SE13 省略 sn：用 ref_sn/device_sn 兜底，供工单历史按旧号反查
            _sn = str(item.get("sn") or item.get("ref_sn")
                      or item.get("device_sn") or "").strip()
        else:
            # 生产单保持原口径：不兜底
            _sn = item.get("sn", "")
        con.execute(
            "INSERT INTO idh_fill_history(test_code,wo_no,sn,passed,fail_items,"
            "test_type,result_json,filled_at) VALUES(?,?,?,?,?,?,?,?)",
            (code, wo, _sn, 1 if item.get("passed") else 0,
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


def _device_sn_only_order(wo_no: str = "", test_code: str = "",
                          line: str = "") -> bool:
    """工单是否只需要 Device SN（SE13 / sn_required=false）。

    这种工单不能回传 sn：SE13 板端 SN0 可能是从 SM13 借的号，IDH 里已存在，
    带上就会被判「SN 已存在」并整条 blocked。
    """
    if str(line or "").upper() == "SE13":
        return True
    code = normalize_test_code(test_code or "") if test_code else ""
    if not code:
        return False
    try:
        con = _results_db()
        try:
            row = con.execute(
                "SELECT payload_json, product_model FROM idh_work_orders "
                "WHERE test_code=?", (code,)).fetchone()
        finally:
            con.close()
        if not row:
            return False
        pm = str(row["product_model"] or "").upper()
        if "SE13" in pm:
            return True
        data = json.loads(row["payload_json"] or "{}")
        if data.get("sn_required") is False or data.get("mac_required") is False:
            return True
        for item in data.get("items") or []:
            sn = str(item.get("sn") or "").strip()
            ds = str(item.get("device_sn") or "").strip()
            if ds and (not sn or sn == ds) and not (item.get("mac0") or item.get("mac1")):
                return True
    except Exception:
        pass
    return False


def retry_blocked_identity(device_sn: str = "", test_code: str = "") -> dict:
    """把 blocked 的身份回传行改回 pending 并立即补传一次。

    典型场景：SE13 之前带 sn 上传被 IDH 判「SN 已存在」，修好 payload 后
    用同一 device_sn 重传即可（不需要重新烧录/测试）。
    """
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # outbox 表没有 kind 列：身份回传行的 test_id 固定为 identity:<code>:<device_sn>
    where = ["test_id LIKE 'identity:%'", "status='blocked'"]
    args: list = []
    if device_sn:
        where.append("sn=?")
        args.append(str(device_sn).strip())
    if test_code:
        where.append("test_id LIKE ?")
        args.append(f"identity:{normalize_test_code(test_code)}:%")
    con = sqlite3.connect(str(_outbox_db()), timeout=10)
    try:
        cur = con.execute(
            f"UPDATE idh_outbox SET status='pending', attempts=0, "
            f"next_retry_at=NULL, updated_at=? WHERE {' AND '.join(where)}",
            [now] + args)
        con.commit()
        reset = cur.rowcount or 0
    finally:
        con.close()
    flushed = flush_outbox(force=True) if reset else {}
    return {"reset": reset, "flush": flushed}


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

    # SE13 / sn_required=false 的工单只认 Device SN：板端 SN0 可能是借号，
    # 带上会被 IDH 判「SN 已存在」→ 整条 blocked。
    sn_only = _device_sn_only_order(wo, code)
    normalized = []
    # 本地留档用（板端实际 sn/mac 一律保留，不受 IDH 回传字段裁剪影响）
    local_items = []
    for raw in items or []:
        ds = str(raw.get("device_sn") or raw.get("sn1") or "").strip()
        if not ds:
            continue
        item = {"device_sn": ds}
        local = {"device_sn": ds}
        for k in ("sn", "mac0", "mac1"):
            v = str(raw.get(k) or "").strip()
            if not v:
                continue
            local[k] = v
            # SE13 的 MAC 是 SM13 组装时继承的：同一物理 MAC 会同时出现在
            # SM13 与 SE13 工单里，IDH 的「MAC 全局唯一」必然判冲突。这类
            # device-SN-only 工单只回传 device_sn（板端 sn/mac 由
            # record_device_identity 在本地留档，不丢）。
            if sn_only and k in ("sn", "mac0", "mac1"):
                continue
            item[k] = v
        normalized.append(item)
        local_items.append(local)
    if not normalized:
        raise ValueError("没有有效的 Device SN")

    payload = {"items": normalized}
    path = (f"/public/test/{_quote(wo)}/{_quote(code)}/identity" if wo
            else f"/public/test/{_quote(code)}/identity")
    res = _request(cfg, "POST", path, payload)
    if res.get("code") != 0:
        raise RuntimeError(res.get("message") or "上传设备身份失败")
    # 平台回传成功后本地也留一份（用裁剪前的板端实际值），工单详情直接展示
    for item in (local_items or normalized):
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


def _fill_omits_sn(wo: str, code: str) -> bool:
    """回填时是否省略 sn 键（SE13 返工单 device-only）。

    SE13 返工清单只给 DEVICE_SN，SN0 可能是借用号，带上 sn 会触发 IDH
    「SN 已存在」/归属校验失败。仅返工单生效，生产路径行为不变。
    """
    try:
        con = _results_db()
        try:
            _ensure_work_orders_table(con)
            row = con.execute(
                "SELECT payload_json FROM idh_work_orders WHERE test_code=?",
                (code,)).fetchone()
            if not row and wo:
                row = con.execute(
                    "SELECT payload_json FROM idh_work_orders WHERE wo_no=? "
                    "ORDER BY updated_at DESC LIMIT 1", (wo,)).fetchone()
        finally:
            con.close()
        if not row:
            return False
        data = json.loads(row["payload_json"] or "{}")
        if str(data.get("order_type") or "").lower() != "rework":
            return False
        if data.get("sn_required") is False:
            return True
        return "SE13" in str(data.get("product_model") or "").upper()
    except Exception:
        return False


def fill_results(results: List[dict], wo_no: str = "", test_code: str = "",
                 test_type: str = "") -> dict:
    """回填 SN 测试结果（批量）。

    test_type: interface（默认，POST .../sn）| aging（POST .../aging）；
    每条结果也可自带 test_type 覆盖整批默认值。
    返工单支持 device-only 结果：sn 为空时只带 device_sn/ref_sn。
    """
    if not results:
        raise ValueError("没有可回填的结果")
    cfg = _load()
    wo = (wo_no or cfg.get("wo_no") or "").strip()
    code = normalize_test_code(test_code or cfg.get("test_code") or "")
    if not code:
        raise ValueError("请先配置产测码")
    batch_type = str(test_type or "").strip().lower()
    omit_sn = _fill_omits_sn(wo, code)

    items = []
    for r in results:
        sn = str(r.get("sn") or "").strip()
        device_sn = str(r.get("device_sn") or "").strip()
        if not sn and not device_sn:
            continue
        item = {"passed": bool(r.get("passed", True)),
                "result": r.get("result") or {}}
        if sn and not omit_sn:
            item["sn"] = sn
        if device_sn or omit_sn:
            ds = device_sn or sn
            if ds:
                item["device_sn"] = ds
                item["ref_sn"] = str(r.get("ref_sn") or "").strip() or ds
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
    try:
        res = _request(cfg, "POST", path, payload)
    except IdhHttpError as e:
        if getattr(e, "status_code", 0) == 409:
            # 幂等键重复：平台已有同一结果，视为成功，不抛异常、不重试
            return {"updated": 0, "duplicate": True, "message": "已回填（幂等）"}
        raise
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
            "deduped": int(d.get("deduped") or 0),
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
        err = str(task.get("error_message") or task.get("error") or "").strip()
        if err:
            items.append(err)
    return items


def _task_skip_items(task: dict) -> List[dict]:
    """提取跳过项（未验证），供 IDH 结果页/AI 汇总点名展示。"""
    raw = task.get("skipped_items")
    if isinstance(raw, list) and raw:
        return [dict(x) for x in raw if isinstance(x, dict)]
    items: List[dict] = []
    for step in task.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if str(step.get("result") or "").lower() != "skip":
            continue
        items.append({
            "step_name": str(step.get("step_name") or ""),
            "step_label": str(step.get("step_label") or step.get("step_name") or ""),
            "message": str(step.get("message") or ""),
        })
    return items


def _looks_like_timeout(task: dict) -> bool:
    """老化日志监控/步骤超时：用于把上传原因标记成 timeout。"""
    if str(task.get("stop_reason") or "").lower() == "timeout":
        return True
    parts = [str(task.get("error_message") or ""), str(task.get("error") or ""),
             str(task.get("message") or "")]
    for step in task.get("steps") or []:
        if isinstance(step, dict):
            parts.append(str(step.get("message") or ""))
            parts.append(str(step.get("step_name") or ""))
    text = " ".join(parts).lower()
    return ("超时" in text) or ("timeout" in text) or ("timed out" in text)


def _upload_test_log_once(task: dict, test_type: str, reason: str,
                          cfg: dict) -> str:
    """上传一次日志；网络/HTTP 错误向上抛出，由调用方决定入 outbox 或返回空。"""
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
    _apply_throttle(cfg)
    timeout = max(60.0, float(cfg.get("timeout") or 15))
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(
            url,
            files={"file": (filename, blob, "text/plain")},
            data={"sn": sn, "test_id": test_id,
                  "reason": reason or "", "test_type": test_type})
    if resp.status_code == 429:
        retry_after = _retry_after_seconds(getattr(resp, "headers", None))
        _mark_rate_limited(cfg, retry_after)
        raise IdhRateLimitedError(
            f"IDH 平台限流（HTTP 429），约 {max(1, int(retry_after))}s 后重试",
            retry_after=retry_after)
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
    payload = resp.json()
    if payload.get("code") not in (0, None):
        raise RuntimeError(str(payload.get("message") or payload)[:200])
    log_url = str((payload.get("data") or {}).get("url") or "")
    if log_url:
        logger.info(f"{test_type} 日志已上传: {log_url} ({len(blob)}B)")
    return log_url


def _enqueue_log(task: dict, test_type: str, reason: str,
                 error: str = "") -> int:
    """日志上传失败/限流时入 outbox 后台补传，避免 10 工位并发时日志丢失。"""
    test_id = str(task.get("test_id") or "").strip()
    sn = str(task.get("serial_number") or task.get("board_sn") or "").strip()
    if not test_id or not sn:
        return 0
    p = task.get("params") or {}
    wo = str(task.get("wo_no") or p.get("wo_no") or "").strip()
    code = str(task.get("test_code") or p.get("test_code") or "").strip()
    item = {
        "kind": "log",
        "test_id": test_id,
        "sn": sn,
        "test_type": test_type,
        "reason": reason or "",
        "wo_no": wo,
        "test_code": code,
    }
    return _enqueue(
        test_id=f"log:{test_id}:{test_type}:{reason or ''}",
        sn=sn, passed=False, detail={}, wo_no=wo, test_code=code,
        error=error, test_type=test_type, raw_item=item,
    )


def upload_test_log(task: dict, test_type: str = "interface",
                    reason: str = "", cfg: Optional[dict] = None,
                    queue_on_fail: bool = True) -> str:
    """把测试日志上传到 IDH /public/test/.../log，返回 log_url。

    - aging：aging_<test_id>.log + syslog_<test_id>.log
    - interface：syslog_<test_id>.log + run_<test_id>.jsonl
    - 上传失败（含限流/断网）时把日志任务写入 outbox 后台补传，不再直接丢弃；
      queue_on_fail=False 用于 outbox 自身重试，避免递归入队。
    """
    cfg = cfg or _load()
    try:
        return _upload_test_log_once(task, test_type, reason, cfg)
    except Exception as e:
        logger.warning(f"{test_type} 日志上传失败（转入待补传队列）: {e}")
        if queue_on_fail:
            try:
                _enqueue_log(task, test_type, reason, error=str(e))
            except Exception as e2:
                logger.warning(f"日志入待补传队列失败: {e2}")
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
    id_sn = ""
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
        # SM13 的 sn 应是设备回读的 SN0；reburn 后 serial_number 已是新 DEVICE_SN
        id_sn = str((identity_item or {}).get("sn") or "").strip()
        if not (cfg.get("enabled") and cfg.get("auto_fill")):
            return None
        if not (cfg.get("base_url") and code):
            return None
        status = task.get("status")
        if status not in ("completed", "failed", "stopped"):
            logger.info(f"IDH 自动回填跳过：测试状态为 {status}")
            return None
        sn = (task.get("serial_number") or task.get("board_sn") or "").strip()
        if not sn:
            logger.info("IDH 自动回填跳过：测试记录中无 SN")
            return None
        _p0 = task.get("params") or {}
        ref_sn0 = str(task.get("ref_sn") or _p0.get("ref_sn") or "").strip()
        claim_key0 = str(task.get("claim_key") or _p0.get("claim_key") or "").strip()
        rework_new_sn_ok = False
        if ref_sn0 and ref_sn0 != sn:
            # 返工 reburn：测试用的是 new_device_sn，工单清单里只有旧号，
            # 必须按 (旧号 -> 新号) 的替换关系放行回填。
            snap0 = get_work_order_snapshot(code, wo)
            for _it in (snap0.get("items") or []):
                if not isinstance(_it, dict):
                    continue
                if (str(_it.get("new_device_sn") or "").strip() == sn
                        and ref_sn0 in (str(_it.get("device_sn") or "").strip(),
                                        str(_it.get("sn") or "").strip())):
                    rework_new_sn_ok = True
                    break
            # keep：板端 DEVICE_SN 可能与清单 SN0 不同，用旧号 claim/identity 放行
            if not rework_new_sn_ok and (
                    _sn_in_interface_claims(ref_sn0, code)
                    or _sn_in_work_order(ref_sn0, cfg, wo or code)):
                rework_new_sn_ok = True
        if (not rework_new_sn_ok and claim_key0
                and (_sn_in_interface_claims(claim_key0, code)
                     or _sn_in_work_order(claim_key0, cfg, wo or code))):
            # 接口循环把 claim_key（reburn=新号 / keep=旧号）随 params 带下来；
            # 认领行属于本工单即放行（防止 keep 时板端 DEVICE_SN != SN0 被跳过）。
            rework_new_sn_ok = True
        if (not rework_new_sn_ok
                and not _sn_in_work_order(sn, cfg, wo or code)
                and not _sn_in_interface_claims(sn, code)):
            logger.info(f"IDH 自动回填跳过：SN {sn} 不属于工单 {wo or code} 的烧录批次")
            return None
        passed = (status == "completed")
        is_aging = "aging" in str(task.get("test_type") or "").lower()
        test_type = "aging" if is_aging else "interface"
        fail_items = [] if passed else _task_fail_items(task)
        stop_reason = str(task.get("stop_reason") or "").strip()
        # 人工停止没有失败步骤（例如接口循环被操作员停止），IDH 只看到
        # failed + 空 fail_items 无法追溯原因，补一条明确说明。
        if not passed and not fail_items and stop_reason == "aborted":
            fail_items = ["测试被人工停止，未完成"]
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
            "status": status,
            "total_steps": task.get("total_steps", 0),
            "passed": task.get("passed", 0),
            "failed": task.get("failed", 0),
            "skipped": task.get("skipped", 0),
            "duration_seconds": task.get("duration_seconds", 0),
            "error": str(task.get("error") or task.get("error_message") or ""),
            "error_message": str(task.get("error_message")
                                 or task.get("error") or ""),
        }
        if stop_reason:
            detail["stop_reason"] = stop_reason
        finished_at = task.get("finished_at")
        if isinstance(finished_at, datetime):
            detail["finished_at"] = finished_at.isoformat()
        elif finished_at:
            detail["finished_at"] = str(finished_at)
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
        skip_items = _task_skip_items(task)
        if skip_items:
            detail["skipped_items"] = skip_items
        if is_aging:
            # 老化结果上报时附带 AI 结论/归档状态，IDH 结果历史可直接展示。
            try:
                from .result_service import ResultService
                persisted = ResultService().get_test_detail(
                    str(task.get("test_id") or "")) or {}
                for key in ("ai_level", "archive_state"):
                    val = task.get(key) or persisted.get(key)
                    if val:
                        detail[key] = val
            except Exception:
                pass
        rework = _is_rework_test_code(code)
        fill_item = {"sn": sn, "passed": passed, "result": detail,
                     "fail_items": fail_items, "test_type": test_type}
        dev_sn = str(_p.get("device_sn")
                     or (identity_item or {}).get("device_sn") or "").strip()
        ref_sn = str(task.get("ref_sn") or _p.get("ref_sn") or "").strip()
        if rework and not id_sn:
            # 身份回传可能因工单类型被跳过；从工单快照取 SM13 的 SN0
            try:
                _snap = get_work_order_snapshot(code, wo)
                for _it in (_snap.get("items") or []):
                    if not isinstance(_it, dict):
                        continue
                    _new = str(_it.get("new_device_sn") or "").strip()
                    _keys = {str(_it.get(k) or "").strip()
                             for k in ("device_sn", "identity_key", "sn")}
                    if ((sn and _new and _new == sn)
                            or (ref_sn and ref_sn in _keys)):
                        id_sn = str(_it.get("sn") or "").strip()
                        break
            except Exception:
                pass
        if rework or ref_sn:
            # 返工回填：SE13 device-only 由 fill_results 省略 sn；SM13 带 sn/device_sn/ref_sn
            if id_sn:
                fill_item["sn"] = id_sn
            fill_item["device_sn"] = dev_sn or sn
            fill_item["ref_sn"] = ref_sn or sn
        reserve_token = str(_p.get("reserve_token") or "").strip()
        if reserve_token and not rework:
            # 新流程：按 reserve_token 回填到 SN 池（pass→passed；fail 保持 reserved）
            res = sn_pool_result(
                code, dev_sn or sn, reserve_token, passed=passed,
                test_id=str(task.get("test_id") or ""),
                status=str(task.get("status") or ""), result=detail)
            supersede_pending(id_sn or sn, test_id=task.get("test_id", ""),
                              test_type=test_type, wo_no=wo, test_code=code)
            logger.info(f"IDH SN 池回填完成: sn={sn} passed={passed} "
                        f"status={res.get('status')} {res.get('pool')}")
            maybe_auto_release(wo or code or "", trigger="single_fill")
            return res
        res = fill_results([fill_item], wo, code, test_type=test_type)
        # 直连成功：只作废同一测试任务的旧结果，不能按 SN 无差别作废。
        # 同一 SN 可能先有 identity（绑定冲突/重试）或其它 test_type（interface/aging）
        # 的待回传记录，那些仍需要补传；同时也要保留别的 test_id 的记录。
        supersede_pending(id_sn or sn, test_id=task.get("test_id", ""),
                          test_type=test_type, wo_no=wo, test_code=code)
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
            q_sn = (id_sn or task.get("serial_number")
                    or task.get("board_sn") or "").strip()
            q_dev = str(_p.get("device_sn") or q_sn).strip()
            q_rework = _is_rework_test_code(q_code)
            q_ref = str(task.get("ref_sn") or _p.get("ref_sn") or "").strip()
            if q_rework and not q_ref:
                q_ref = q_dev or q_sn
            _enqueue(
                test_id=str(task.get("test_id", "")),
                sn=q_sn,
                passed=(task.get("status") == "completed"),
                detail={
                    "test_id": task.get("test_id", ""),
                    "product_model": task.get("product_model", ""),
                    "test_type": q_type,
                    "status": task.get("status", ""),
                    "total_steps": task.get("total_steps", 0),
                    "passed": task.get("passed", 0),
                    "failed": task.get("failed", 0),
                    "skipped": task.get("skipped", 0),
                    "duration_seconds": task.get("duration_seconds", 0),
                    "error": str(task.get("error")
                                 or task.get("error_message") or ""),
                    "error_message": str(task.get("error_message")
                                         or task.get("error") or ""),
                    **({"finished_at": task["finished_at"].isoformat()}
                       if isinstance(task.get("finished_at"), datetime)
                       else ({"finished_at": str(task["finished_at"])}
                             if task.get("finished_at") else {})),
                    **({"fail_items": q_fails} if q_fails else {}),
                    **({"skipped_items": _task_skip_items(task)}
                       if _task_skip_items(task) else {}),
                    **({"log_url": log_url} if log_url else {}),
                },
                wo_no=q_wo,
                test_code=q_code,
                fail_items=q_fails,
                test_type=q_type,
                error=str(e),
                device_sn=q_dev if _is_rework_test_code(q_code) else "",
                ref_sn=q_ref,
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
SENDING_STALE_SECONDS = 600       # sending 超过 10 分钟视为进程崩溃残留，回收 pending
DEAD_RETRY_SECONDS = 1800         # dead 行冷却 30 分钟后后台再试一次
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
             identity_items: Optional[List[dict]] = None,
             raw_item: Optional[dict] = None,
             device_sn: str = "", ref_sn: str = "") -> int:
    """写入待回传记录；同一 test_id+sn 只保留一条（更新报文体）。

    主库正忙（database is locked）时重试几次，仍失败则把报文体落盘，
    绝不能因为入队失败把这条结果彻底丢掉。identity_items 非空表示身份回传；
    raw_item 用于日志补传等自定义 kind。返工结果额外带 device_sn/ref_sn。
    """
    if raw_item is not None:
        item = dict(raw_item)
    elif identity_items is not None:
        item = {"kind": "identity", "items": list(identity_items),
                "wo_no": wo_no, "test_code": test_code}
    else:
        item = {"sn": sn, "passed": bool(passed), "result": detail or {},
                "wo_no": wo_no, "test_code": test_code}
        if fail_items:
            item["fail_items"] = list(fail_items)
        if test_type:
            item["test_type"] = test_type
        if device_sn:
            item["device_sn"] = device_sn
        if ref_sn:
            item["ref_sn"] = ref_sn
    # 老化结果入 outbox 时也带上 AI 结论/归档状态，IDH 补传后仍能展示。
    if test_type == "aging" and isinstance(item.get("result"), dict):
        result_detail = item["result"]
        missing = [k for k in ("ai_level", "archive_state")
                   if not result_detail.get(k)]
        if missing:
            try:
                from .result_service import ResultService
                persisted = ResultService().get_test_detail(test_id) or {}
                for key in missing:
                    val = persisted.get(key)
                    if val:
                        result_detail[key] = val
            except Exception:
                pass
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
        # 列表页只做幂等回收；后台 flush 自己也会调用 _recover_outbox_rows。
        _recover_outbox_rows(con)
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
        discarded = con.execute(
            "SELECT COUNT(*) FROM idh_outbox WHERE status='discarded'").fetchone()[0]
        return {"pending": pending, "sent": sent, "dead": dead, "blocked": blocked,
                "discarded": discarded,
                "items": [dict(r) for r in rows]}
    finally:
        con.close()


def discard_outbox(ids: Optional[List[int]] = None, status: str = "blocked",
                   test_id: str = "", sn: str = "") -> dict:
    """人工丢弃 outbox 行（P1-3：清理 blocked/dead 等永久不会成功的记录）。

    - 只允许丢弃 blocked / dead / superseded（pending/sending 仍会自动重试，
      不在这里丢，避免误删断网期间待补传的结果；确实要丢请先 stop 自动重试）；
    - 按 ids 精确指定，或按 status + test_id/sn 批量匹配；
    - 状态改 `discarded`（终态，不删除，保留 last_error 便于审计）；
    - 典型场景：旧工单 SN 冲突（blocked=11），管理员在 IDH 解绑后若不再需要
      补传，可直接丢弃；仍要补传则先解绑再点「立即补传」。
    """
    status = str(status or "blocked").strip().lower()
    if status not in ("blocked", "dead", "superseded", "pending"):
        raise ValueError("只能丢弃 blocked / dead / superseded / pending 状态的记录")
    id_list = [int(x) for x in (ids or []) if str(x).strip().isdigit()]
    if status == "pending" and not id_list:
        # 断网期间 pending 是待补传的合法结果；只允许按 id 精确丢弃确认无用的行
        raise ValueError("丢弃 pending 记录必须显式指定 ids，避免误删待补传结果")
    con = sqlite3.connect(str(_outbox_db()), timeout=10)
    try:
        _ensure_outbox(con)
        _recover_outbox_rows(con)
        conds = ["status=?"]
        args: List = [status]
        if id_list:
            conds.append("id IN (%s)" % ",".join("?" for _ in id_list))
            args.extend(id_list)
        if str(test_id or "").strip():
            conds.append("test_id LIKE ?")
            args.append(f"%{str(test_id).strip()}%")
        if str(sn or "").strip():
            conds.append("sn=?")
            args.append(str(sn).strip())
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur = con.execute(
            f"UPDATE idh_outbox SET status='discarded', updated_at=? "
            f"WHERE {' AND '.join(conds)}", [now, *args])
        con.commit()
        return {"discarded": cur.rowcount or 0, "status": status,
                "ids": id_list}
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

def _recover_outbox_rows(con, now: str = "") -> int:
    """后台自动恢复卡住/放弃的行，不依赖有人打开 outbox 列表页。

    - sending 超时：进程崩溃/被杀导致认领后没写回结果，回收为 pending；
    - dead 冷却到期：平台短时故障/限流造成的 dead，重新排队重试；
    - blocked 需要管理员解绑后人工 force，不做自动恢复。
    """
    now = now or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    stale = (datetime.now() - timedelta(
        seconds=SENDING_STALE_SECONDS)).strftime("%Y-%m-%d %H:%M:%S")
    cur = con.execute(
        "UPDATE idh_outbox SET status='pending', updated_at=? "
        "WHERE status='sending' AND (updated_at IS NULL OR updated_at < ?)",
        (now, stale))
    recovered = cur.rowcount or 0
    # dead 行重置尝试次数并排到当前时间，下次 flush 可重新认领；
    # 同时限制只恢复冷却到期的行，避免平台持续故障时每轮都打满。
    dead_before = (datetime.now() - timedelta(
        seconds=DEAD_RETRY_SECONDS)).strftime("%Y-%m-%d %H:%M:%S")
    cur = con.execute(
        "UPDATE idh_outbox SET status='pending', attempts=0, next_retry_at=?, "
        "updated_at=? WHERE status='dead' "
        "AND (updated_at IS NULL OR updated_at <= ?)",
        (now, now, dead_before))
    recovered += cur.rowcount or 0
    if recovered:
        con.commit()
    return recovered


def flush_outbox(force: bool = False) -> dict:
    """补传待回传记录。

    force=False 只处理 next_retry_at 到期的记录（后台定时调用），
    并自动回收卡在 sending 的残留行、冷却到期的 dead 行；
    force=True 忽略退避（人工点「立即补传」）。
    后台循环与人工重试同时触发也不会重复回填。
    """
    cfg = _load()
    if not (cfg.get("enabled") and cfg.get("base_url")):
        return {"ok": False, "message": "IDH 未启用或未配置地址", "sent": 0, "failed": 0}

    if not _flush_lock.acquire(blocking=False):
        return {"ok": True, "sent": 0, "failed": 0, "message": "已有补传任务在执行，请稍后刷新"}

    sent = failed = deferred = 0
    try:
        # 后台补传不阻塞等本地令牌：没令牌立刻抛出 IdhRateLimitedError，
        # 把该行按 retry_after 延后，避免一个工位卡住整个队列。
        _rate_local.max_wait = 0.0
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        con = sqlite3.connect(str(_outbox_db()), timeout=10)
        try:
            _ensure_outbox(con)
            # 每次 flush 先自愈：sending 残留回收、dead 冷却重排；
            # 不能只依赖 list_outbox() 的副作用，否则后台循环永远看不到这些行。
            _recover_outbox_rows(con, now)
            con.row_factory = sqlite3.Row
            if force:
                rows = con.execute(
                    "SELECT * FROM idh_outbox WHERE status IN ('pending','blocked','dead') "
                    "ORDER BY id ASC"
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM idh_outbox WHERE status='pending' "
                    "AND (next_retry_at IS NULL OR next_retry_at <= ?) ORDER BY id ASC",
                    (now,)).fetchall()
        finally:
            con.close()

        claim_states = ("pending", "blocked", "dead") if force else ("pending", "blocked")
        claim_marks = ",".join("?" for _ in claim_states)
        for row in rows:
            # 认领：只有把 pending/blocked 改成 sending 成功的那一方才发，避免重复回填。
            # force 允许人工重放 dead（平台短时故障导致的放弃行）。
            con = sqlite3.connect(str(_outbox_db()), timeout=10)
            try:
                cur = con.execute(
                    f"UPDATE idh_outbox SET status='sending', updated_at=? "
                    f"WHERE id=? AND status IN ({claim_marks})",
                    (now, row["id"], *claim_states))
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

            rate_limited = False
            retry_after = 0.0
            if item is not None:
                try:
                    if item.get("kind") == "identity":
                        upload_identity(item.get("items") or [],
                                        item.get("wo_no", ""), item.get("test_code", ""))
                    elif item.get("kind") == "log":
                        task = {
                            "test_id": item.get("test_id", ""),
                            "serial_number": item.get("sn", ""),
                            "wo_no": item.get("wo_no", ""),
                            "test_code": item.get("test_code", ""),
                            "params": {"wo_no": item.get("wo_no", ""),
                                       "test_code": item.get("test_code", "")},
                        }
                        url = _upload_test_log_once(
                            task, item.get("test_type") or "interface",
                            item.get("reason") or "", cfg)
                        if not url:
                            # 本地日志已不存在：无需再补传，记成功避免死循环
                            logger.info(
                                f"日志补传跳过（本地日志不存在）: "
                                f"test_id={item.get('test_id', '')}")
                    else:
                        fill_results(
                            [{"sn": item.get("sn", ""), "passed": bool(item.get("passed", False)),
                              "result": item.get("result") or {},
                              "fail_items": item.get("fail_items") or [],
                              "test_type": item.get("test_type") or "",
                              **({"device_sn": item.get("device_sn")}
                                 if item.get("device_sn") else {}),
                              **({"ref_sn": item.get("ref_sn")}
                                 if item.get("ref_sn") else {})}],
                            wo_no=item.get("wo_no", ""), test_code=item.get("test_code", ""),
                            test_type=item.get("test_type") or "",
                        )
                    last_error = ""
                except IdhRateLimitedError as e:
                    last_error = str(e)
                    rate_limited = True
                    retry_after = max(1.0, float(getattr(e, "retry_after", 0.0) or 0.0))
                except Exception as e:
                    last_error = str(e)

            con = sqlite3.connect(str(_outbox_db()), timeout=10)
            try:
                if not last_error:
                    con.execute(
                        "UPDATE idh_outbox SET status='sent', attempts=attempts+1, "
                        "last_error='', updated_at=? WHERE id=?", (now, row["id"]))
                    sent += 1
                elif rate_limited:
                    # 限流不是结果本身失败：不累加 attempts，按 retry_after 延后，
                    # 避免短时高频把正常结果打进 dead。
                    nxt = datetime.now().timestamp() + retry_after
                    nxt_s = datetime.fromtimestamp(nxt).strftime("%Y-%m-%d %H:%M:%S")
                    con.execute(
                        "UPDATE idh_outbox SET status='pending', last_error=?, "
                        "next_retry_at=?, updated_at=? WHERE id=?",
                        (last_error[:500], nxt_s, now, row["id"]))
                    deferred += 1
                else:
                    attempts = int(row["attempts"] or 0) + 1
                    # 身份冲突是平台侧绑定问题，重试不会成功；直接 blocked，
                    # 管理员解绑后点“立即补传”(force) 会重新处理 blocked 行。
                    if (item is not None and item.get("kind") == "identity"
                            and _is_identity_conflict(last_error)):
                        status = "blocked"
                    else:
                        # 连续失败先标 dead（冷却后后台自动重排重试，见
                        # _recover_outbox_rows / DEAD_RETRY_SECONDS）；
                        # 人工「立即补传」也可强制重放 dead 行。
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
            if rate_limited:
                # 平台当前已限流，本轮不再继续打后面的行，交给下一轮补传
                break
    finally:
        try:
            del _rate_local.max_wait
        except AttributeError:
            pass
        _flush_lock.release()

    if sent or failed or deferred:
        logger.info(f"IDH 待回传补传: 成功 {sent}，失败 {failed}，限流延后 {deferred}")
    return {"ok": True, "sent": sent, "failed": failed, "deferred": deferred,
            "message": f"补传完成：成功 {sent}，失败 {failed}"
                       + (f"，限流延后 {deferred}" if deferred else "")}


def _split_wo_code(wo_no: str = "", test_code: str = "") -> tuple:
    """统一 (wo_no, test_code) 便于比较两条 outbox 是否属于同一工单。"""
    wo = str(wo_no or "").strip()
    if wo.startswith("IDH-"):
        wo = wo[4:]
    code = ""
    try:
        code = normalize_test_code(test_code)
    except Exception:
        code = str(test_code or "").strip().upper()
    return wo, code


def supersede_pending(sn: str, test_id: str = "", test_type: str = "",
                      wo_no: str = "", test_code: str = "") -> int:
    """直连回填成功后，仅作废与本次结果匹配的旧待回传记录。

    旧实现按 SN 无差别把 status='pending' 全部改成 superseded，会把同一 SN
    下其它工单/其它 test_type（interface vs aging）/其它 test_id 的待补传结果
    以及 identity 记录一起作废，导致断网期间积压的结果永久丢失。

    匹配规则：
      - 只处理 pending（sending/sent/blocked/dead 不动），identity/log 永远不动；
      - 传了 test_type 时只作废相同 test_type 的记录，避免 interface 回填
        把同 SN 的 aging 待回传结果作废；
      - 传了工单/产测码时只作废属于同一工单的记录，避免跨工单误作废；
      - 同一工单、同一 test_type、同一 SN 的旧待回传（即使 test_id 不同，
        比如上一轮失败入队、这一轮重测直连成功）仍应作废，否则旧结果补传
        会覆盖新结果；信息不足以确认同工单时，仅 test_id 相同才作废。
    """
    if not sn:
        return 0
    test_id = str(test_id or "").strip()
    test_type = str(test_type or "").strip().lower()
    want_wo, want_code = _split_wo_code(wo_no, test_code)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    con = sqlite3.connect(str(_outbox_db()), timeout=10)
    try:
        _ensure_outbox(con)
        rows = con.execute(
            "SELECT id, test_id, payload_json FROM idh_outbox "
            "WHERE sn=? AND status='pending'", (sn,)).fetchall()
        ids = []
        for row_id, row_test_id, payload_json in rows:
            try:
                item = json.loads(payload_json or "{}")
            except Exception:
                continue
            # identity/log 记录是设备身份/日志回传，不是本次测试结果，不能顺手作废
            if item.get("kind") in ("identity", "log"):
                continue
            item_test_id = str(item.get("test_id") or row_test_id or "").strip()
            same_id = bool(test_id and item_test_id == test_id)
            item_type = str(item.get("test_type") or "").strip().lower()
            if test_type and item_type and item_type != test_type:
                continue
            item_wo, item_code = _split_wo_code(
                item.get("wo_no"), item.get("test_code"))
            wo_match = True
            if want_wo and item_wo and item_wo != want_wo:
                wo_match = False
            if want_code and item_code and item_code != want_code:
                wo_match = False
            if not wo_match:
                continue
            if not same_id:
                # 不同 test_id：必须能确认同一 test_type 且同一工单，
                # 否则可能是其它工单/老化/旧格式记录，保守不做废。
                if not test_type or not item_type:
                    continue
                if not ((want_wo and item_wo) or (want_code and item_code)):
                    continue
            ids.append(row_id)
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        cur = con.execute(
            f"UPDATE idh_outbox SET status='superseded', updated_at=? "
            f"WHERE id IN ({marks}) AND status='pending'",
            [now, *ids])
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



def _normalize_archive_state(value: str) -> str:
    state = str(value or "").strip().lower()
    return state if state in ("none", "complete", "partial", "disabled") else "none"


def _aging_ai_summary(test_id: str) -> str:
    """取 aging_analysis 的 hints 前 3 条，最多 500 字；取不到返回空串。"""
    try:
        from .aging_analysis import analyze_aging
        res = analyze_aging(test_id) or {}
        hints = [str(x).strip() for x in (res.get("hints") or [])
                 if str(x or "").strip()]
        return "；".join(hints[:3])[:500]
    except Exception as e:
        logger.warning(f"读取老化 AI 摘要失败 [{test_id}]: {e}")
        return ""


def _zip_aging_fallback(archive_dir: str, test_id: str) -> Optional[Path]:
    """精简包：只含 meta.json + aging_log.log.gz + syslog.log.gz。"""
    src = Path(archive_dir) if archive_dir else None
    if not src or not src.is_dir():
        return None
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(test_id or "unknown"))
    out = Path("/tmp") / f"aging_{safe}_fallback.zip"
    names = ("meta.json", "aging_log.log.gz", "syslog.log.gz")
    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in names:
            p = src / name
            if p.is_file():
                zf.write(p, name)
                count += 1
    if not count:
        try:
            out.unlink()
        except Exception:
            pass
        return None
    return out


_TERMINAL_STATUSES = {"completed", "failed", "stopped", "interrupted"}


def _record_status(test_id: str) -> str:
    try:
        con = _results_db()
        try:
            row = con.execute(
                "SELECT status FROM web_test_records WHERE test_id=?",
                (test_id,)).fetchone()
            return str(row[0] or "") if row else ""
        finally:
            con.close()
    except Exception:
        return ""


def _wait_terminal_status(test_id: str, timeout: float = 120.0,
                          interval: float = 2.0) -> str:
    """等测试进入终态再上传，避免 IDH 收到 status=running/空 module_summary。"""
    import time as _time
    deadline = _time.time() + max(0.0, float(timeout))
    while True:
        status = _record_status(test_id)
        if not status or status in _TERMINAL_STATUSES:
            return status
        if _time.time() >= deadline:
            return status
        _time.sleep(max(0.05, float(interval)))


def upload_aging_history(test_id: str, full: bool = False) -> Optional[dict]:
    """把一次老化历史（元数据 + summary/full 归档）上传到 IDH。

    接口约定见 docs/aging-history-idh-api.md：
      POST /public/test/{wo}/{code}/aging/history        元数据
      POST /public/test/{code}/aging/history/{id}/file   归档 zip（kind=summary|full）
    """
    cfg = _load()
    if not (cfg.get("enabled") and cfg.get("base_url")):
        return None
    # 归档可能在终态落库前触发；先等 completed/failed/stopped/interrupted
    _wait_terminal_status(test_id)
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
    ai_level = str(detail.get("ai_level") or "").strip().upper()
    # 与 IDH 侧结果归一化保持一致：风险/不确定不能当 PASS，也不能当 FAIL。
    if ai_level in ("PASS_WITH_RISK", "INCONCLUSIVE"):
        result = "risk"
    elif ai_level == "FAIL":
        result = "fail"
    elif status == "completed":
        result = "pass"
    else:
        result = "fail"
    archive_state = _normalize_archive_state(detail.get("archive_state") or "none")
    # 老化 AI 摘要按契约：aging_analysis.hints 前 3 条，≤500 字；取不到为空。
    ai_summary = _aging_ai_summary(test_id)

    # 文件上限按 idh_file_max_mb（旧配置 max_archive_mb 兼容）。
    # 超限先回退 meta+日志精简包；精简包仍超限则跳文件，不写 outbox。
    upload_full = bool(full)
    zip_path = None
    zip_error = ""
    fallback_used = False
    skipped_size = False
    skipped_mb = 0.0
    limit_mb = float(cfg.get("idh_file_max_mb")
                     or cfg.get("max_archive_mb") or 200)
    limit_bytes = max(1, int(limit_mb * 1024 * 1024))
    try:
        zip_path = aging_archive.zip_archive(
            test_id, summary_only=not upload_full)
        if zip_path and zip_path.is_file() and zip_path.stat().st_size > limit_bytes:
            size_mb = zip_path.stat().st_size / 1024 / 1024
            logger.warning(f"老化归档 {test_id} 超 IDH 上限：{size_mb:.1f}MB > "
                           f"{limit_mb:.0f}MB，回退精简包")
            try:
                zip_path.unlink()
            except Exception:
                pass
            fallback = _zip_aging_fallback(
                str(detail.get("archive_dir") or ""), test_id)
            if fallback and fallback.is_file():
                fallback_mb = fallback.stat().st_size / 1024 / 1024
                if fallback_mb > limit_mb:
                    skipped_size = True
                    skipped_mb = fallback_mb
                    try:
                        fallback.unlink()
                    except Exception:
                        pass
                    zip_path = None
                    archive_state = "partial"
                    try:
                        aging_archive._update_record(test_id, archive_state="partial")
                    except Exception:
                        pass
                    logger.warning(
                        f"老化精简包仍超 IDH 上限：{fallback_mb:.1f}MB > "
                        f"{limit_mb:.0f}MB，跳过文件上传")
                else:
                    zip_path = fallback
                    fallback_used = True
                    archive_state = "partial"
                    try:
                        aging_archive._update_record(test_id, archive_state="partial")
                    except Exception:
                        pass
            else:
                zip_path = None
                zip_error = "无法生成 meta+日志精简包"
    except Exception as e:
        zip_error = str(e)
        logger.warning(f"打包老化归档失败 [{test_id}]: {e}")

    module_summary = dict(detail.get("module_summary") or {})
    # Phase 1：metrics 摘要并入现有 module_summary（不改 IDH 表结构）；
    # 无 metrics 文件/解析失败时跳过，不影响既有上传。
    try:
        from .aging_metrics import metrics_summary_for_idh
        m_sum = metrics_summary_for_idh(
            test_id, archive_dir=str(detail.get("archive_dir") or ""))
        if m_sum:
            module_summary["metrics"] = m_sum
    except Exception as e:
        logger.warning(f"汇总老化指标摘要失败（忽略）[{test_id}]: {e}")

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
        "module_summary": module_summary,
        "fail_items": detail.get("fail_items") or [],
        "ai_level": detail.get("ai_level") or "",
        "archive_state": archive_state,
        "ai_summary": ai_summary[:500],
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
        outbox_add(test_id, upload_full, f"元数据: {e}")
        return {"ok": False, "error": str(e)}

    # 归档 zip 已在元数据前准备好（超限时回退精简包）
    if zip_error:
        logger.warning(f"打包老化归档失败 [{test_id}]: {zip_error}")
    if skipped_size:
        _update_history_sync(test_id, "file_skipped_size", "")
        logger.warning(f"老化归档 {test_id} 文件跳过：精简包 "
                       f"{skipped_mb:.1f}MB 仍超过 {limit_mb:.0f}MB")
        return {"ok": False, "history_id": history_id, "skipped": True,
                "reason": "file_skipped_size", "size_mb": round(skipped_mb, 1)}
    if not zip_path or not zip_path.is_file():
        _update_history_sync(test_id, "file_missing", "")
        outbox_add(test_id, upload_full, "归档 zip 不存在")
        return {"ok": False, "history_id": history_id, "error": "archive zip missing"}

    url = (cfg.get("base_url") or "").rstrip("/") + \
        f"/public/test/{_quote(code)}/aging/history/{_quote(history_id)}/file"
    try:
        _apply_throttle(cfg)
        timeout = max(120.0, float(cfg.get("timeout") or 15) * 10)
        with httpx.Client(timeout=timeout) as client, open(zip_path, "rb") as f:
            resp = client.post(
                url,
                files={"file": (zip_path.name, f, "application/zip")},
                data={"kind": "full" if upload_full else "summary"},
            )
        if resp.status_code == 429:
            retry_after = _retry_after_seconds(getattr(resp, "headers", None))
            _mark_rate_limited(cfg, retry_after)
            raise IdhRateLimitedError(
                f"IDH 平台限流（HTTP 429），约 {max(1, int(retry_after))}s 后重试",
                retry_after=retry_after)
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        payload = resp.json()
        file_url = str(((payload.get("data") or {}).get("url")) or "")
        _update_history_sync(
            test_id, "file_summary_fallback" if fallback_used else "ok", file_url)
        logger.info(
            f"老化历史已上传 IDH: {test_id} "
            f"kind={'full' if upload_full else 'summary'}"
            f"{'（精简包）' if fallback_used else ''} {file_url}")
        return {"ok": True, "history_id": history_id, "url": file_url,
                "fallback": fallback_used}
    except Exception as e:
        logger.warning(f"老化历史上传失败（文件）[{test_id}]: {e}")
        _update_history_sync(test_id, "file_failed", "")
        outbox_add(test_id, upload_full, f"文件: {e}")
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
