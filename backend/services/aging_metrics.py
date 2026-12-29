"""老化多指标采集（Phase 1，设计见 docs/aging-metrics-collection-design-20261229.md）。

- MetricsSampler：daemon thread，随 aging task 启停；每 5s 一次 SSH 批处理读取
  sysfs/proc 指标写 log/aging_metrics_<test_id>.jsonl；每 10s 额外用 bm-smi
  快照解析 TPU 利用率（失败降级 null，不阻塞 aging）。
- 解析函数（vpuinfo / jpuinfo / bm-smi / /proc/stat 差分）均为纯函数，便于单测。
- query_metrics()：给 GET /api/v1/tests/{test_id}/metrics 返回 data+summary+count。
- 所有指标取不到写 null 并记录在 sample["missing"] 中；SSH 失败跳过本轮。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from ..config import Config

logger = logging.getLogger(__name__)

# SSH 批处理分段标记（单次连接一次读完 sysfs + /proc）
MARK_THERMAL = "__AGING_M_THERMAL__"
MARK_FAN = "__AGING_M_FAN__"
MARK_CPUF = "__AGING_M_CPUF__"
MARK_TPUF = "__AGING_M_TPUF__"
MARK_VOLT = "__AGING_M_VOLT__"
MARK_STAT = "__AGING_M_STAT__"
MARK_VPU = "__AGING_M_VPU__"
MARK_JPU = "__AGING_M_JPU__"
MARK_END = "__AGING_M_END__"

_THERMAL_PATHS = [
    "/sys/class/thermal/thermal_zone0/temp",
    "/sys/class/thermal/thermal_zone1/temp",
    "/sys/class/thermal/thermal_zone2/temp",
]

BATCH_CMD = (
    f"echo {MARK_THERMAL}; "
    + " ".join(f"cat {p} 2>/dev/null || true;" for p in _THERMAL_PATHS)
    + f" echo {MARK_FAN}; cat /sys/class/hwmon/hwmon0/fan1_input 2>/dev/null || true;"
    + f" echo {MARK_CPUF}; cat /sys/devices/platform/cv84x2-dvfs/cpu_freq_mhz 2>/dev/null || true;"
    + f" echo {MARK_TPUF}; cat /sys/devices/platform/cv84x2-dvfs/tpu_freq_mhz 2>/dev/null || true;"
    + f" echo {MARK_VOLT}; cat /sys/devices/platform/cv84x2-dvfs/cpu_volt_mv 2>/dev/null || true;"
    + f" echo {MARK_STAT}; head -1 /proc/stat 2>/dev/null || true;"
    + f" echo {MARK_VPU}; cat /proc/soph/vpuinfo 2>/dev/null || true;"
    + f" echo {MARK_JPU}; cat /proc/soph/jpuinfo 2>/dev/null || true;"
    + f" echo {MARK_END}"
)


def metrics_path(test_id: str, log_dir: Optional[Path] = None) -> Path:
    base = Path(log_dir) if log_dir is not None else Config.LOG_DIR
    return base / f"aging_metrics_{test_id}.jsonl"


# ---------------------------------------------------------------------------
# 解析工具
# ---------------------------------------------------------------------------
def _first_number(text: str) -> Optional[float]:
    m = re.search(r"-?\d+(?:\.\d+)?", str(text or ""))
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _first_int(text: str) -> Optional[int]:
    v = _first_number(text)
    return int(round(v)) if v is not None else None


def _section_map(text: str) -> dict[str, str]:
    """把 batch 输出按 marker 切成 {marker: body}。"""
    out: dict[str, str] = {}
    cur = None
    buf: list[str] = []
    markers = {MARK_THERMAL, MARK_FAN, MARK_CPUF, MARK_TPUF, MARK_VOLT,
               MARK_STAT, MARK_VPU, MARK_JPU, MARK_END}
    for line in str(text or "").splitlines():
        s = line.strip()
        if s in markers:
            if cur is not None:
                out[cur] = "\n".join(buf).strip()
            cur = s
            buf = []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        out[cur] = "\n".join(buf).strip()
    return out


def parse_thermal(text: str) -> list[Optional[float]]:
    """thermal_zone0..2 temp（毫摄氏度）→ ℃（1 位小数）；缺失为 None。"""
    vals: list[Optional[float]] = []
    for raw in str(text or "").split():
        v = _first_number(raw)
        if v is None:
            vals.append(None)
        else:
            # Linux thermal_zone 标准单位为毫摄氏度
            vals.append(round(v / 1000.0, 1))
    while len(vals) < 3:
        vals.append(None)
    return vals[:3]


_VPU_FPS_RE = re.compile(r'"fps"\s*:\s*(\d+(?:\.\d+)?)')
_VPU_USAGE_RE = re.compile(r'usage\(instant\|long\)"\s*:\s*"?(\d+(?:\.\d+)?)%')
_VPU_US_RE = re.compile(r'"hw_time_per_frame_avg"\s*:\s*(\d+(?:\.\d+)?)')
_VPU_VENC_RE = re.compile(r'"venc_coreid"\s*:\s*(\d+)')
_VPU_VDEC_RE = re.compile(r'"vdec_coreid"\s*:\s*(\d+)')


def parse_vpuinfo(text: str) -> tuple[Optional[dict], Optional[list]]:
    """解析 /proc/soph/vpuinfo。

    返回 (venc, vdec)。每行实际是带未加引号字段的类 JSON（如
    ``"usage(instant|long)":0%|0%``、``"status:IDLE"``），不能用 json.loads，
    用正则逐字段提取；无对应行返回 None。
    """
    venc = None
    vdec: list[dict] = []
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if _VPU_VENC_RE.search(line) and venc is None:
            fps = _VPU_FPS_RE.search(line)
            usage = _VPU_USAGE_RE.search(line)
            hw = _VPU_US_RE.search(line)
            venc = {
                "fps": int(float(fps.group(1))) if fps else None,
                "usage": int(float(usage.group(1))) if usage else None,
                "hw_us": int(float(hw.group(1))) if hw else None,
            }
        elif _VPU_VDEC_RE.search(line):
            core = _VPU_VDEC_RE.search(line)
            fps = _VPU_FPS_RE.search(line)
            usage = _VPU_USAGE_RE.search(line)
            hw = _VPU_US_RE.search(line)
            vdec.append({
                "core": int(core.group(1)),
                "fps": int(float(fps.group(1))) if fps else None,
                "usage": int(float(usage.group(1))) if usage else None,
                "hw_us": int(float(hw.group(1))) if hw else None,
            })
    return venc, (vdec or None)


_JPU_CORE_RE = re.compile(r'"jpu_coreid"\s*:\s*(\d+)')
_JPU_INST_COUNT_RE = re.compile(r'"instance_count"\s*:\s*(\d+)')
_JPU_INSTANCE_RE = re.compile(r'"instance_id"\s*:\s*(\d+)')
_JPU_STATUS_RE = re.compile(r'"status"\s*:\s*"?([A-Za-z_]+)')
_JPU_DEC_NR_RE = re.compile(r'"dec_nr"\s*:\s*(\d+)')
_JPU_FPS_RE = re.compile(r'"fps"\s*:\s*(\d+(?:\.\d+)?)')
_JPU_USAGE_RE = re.compile(r'usage\(instant\|long\)"\s*:\s*"?(\d+(?:\.\d+)?)%')


def parse_jpuinfo(text: str) -> Optional[dict]:
    """解析 /proc/soph/jpuinfo。

    - core 行（jpu_coreid）：usage/instance_count；
    - 实例行（instance_id）：status/dec_nr/fps，仅统计非 IDLE 实例，
      fps 按实例求和；无活跃实例时 fps=0, instances=0。
    """
    raw = str(text or "")
    if not raw.strip():
        return None
    core_usages: list[float] = []
    core_instances = 0
    active_fps = 0.0
    active_dec = 0
    active_count = 0
    saw_any = False
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if _JPU_CORE_RE.search(line):
            saw_any = True
            m = _JPU_USAGE_RE.search(line)
            if m:
                core_usages.append(float(m.group(1)))
            c = _JPU_INST_COUNT_RE.search(line)
            if c:
                core_instances += int(c.group(1))
        elif _JPU_INSTANCE_RE.search(line):
            saw_any = True
            st = _JPU_STATUS_RE.search(line)
            status = (st.group(1) if st else "").upper()
            if status and status != "IDLE":
                active_count += 1
                f = _JPU_FPS_RE.search(line)
                if f:
                    active_fps += float(f.group(1))
                d = _JPU_DEC_NR_RE.search(line)
                if d:
                    active_dec += int(d.group(1))
    if not saw_any:
        return None
    usage = int(round(max(core_usages))) if core_usages else 0
    if active_count == 0 and core_instances == 0:
        usage = 0
    return {
        "fps": int(round(active_fps)),
        "dec_nr": int(active_dec),
        "usage": int(usage),
        "instances": int(active_count),
    }


_BM_UTIL_RE = re.compile(r"\|\s*\d+\s+.*?\|\s*\d+\s+.*?(\d+(?:\.\d+)?)%\s*\|\s*$", re.M)
_BM_ROWS_RE = re.compile(r"^\|\s*\d+\s+\S+.*\|\s*\d+\s+\S+.*\|\s*$", re.M)
_BM_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)%")
_BM_CURRCLK_RE = re.compile(r"Active\s+(\d+)M")


def parse_bm_smi(text: str) -> dict:
    """解析 bm-smi --file 快照，取最后一次快照的 Tpu-Util / Currclk。

    真实输出形如：
      | 0   84X6-SOC ... | 0   N/A ... N/A          0% |
      |   N/A ...         | N/A  Active   1900M ...    |
    多快照（时间戳分隔）只取最后一个。解析失败返回 {"tpu_util": None, ...}。
    """
    raw = str(text or "")
    tpu_util = None
    currclk = None
    lines = raw.splitlines()
    last_hdr = -1
    for i, line in enumerate(lines):
        if "Tpu-Util" in line:
            last_hdr = i
    search = lines[last_hdr:] if last_hdr >= 0 else lines
    # 数据行：包含 `| 0  <name>... | 0 ... <util>% |`
    for line in search:
        if "|" not in line or "Tpu-Util" in line:
            continue
        m = _BM_UTIL_RE.search(line + "\n")
        if not m:
            # 兜底：卡片行形如 `| 0  84X6-SOC ... | ... 0% |`
            if re.match(r"^\|\s*\d+\s+\S+.*\|", line) and line.rstrip().endswith("% |"):
                pm = _BM_PERCENT_RE.findall(line)
                if pm:
                    tpu_util = float(pm[-1])
                    break
            continue
        tpu_util = float(m.group(1))
        break
    for line in search:
        cm = _BM_CURRCLK_RE.search(line)
        if cm:
            currclk = int(cm.group(1))
    if tpu_util is not None and float(tpu_util).is_integer():
        tpu_util = int(tpu_util)
    return {"tpu_util": tpu_util, "currclk_mhz": currclk}


def parse_proc_stat(text: str) -> Optional[dict]:
    """解析 /proc/stat 第一行 cpu：返回 {"total":..,"idle":..}（idle+iowait）。"""
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line.startswith("cpu "):
            continue
        parts = line.split()
        try:
            nums = [int(x) for x in parts[1:]]
        except ValueError:
            return None
        if len(nums) < 4:
            return None
        total = sum(nums[:8]) if len(nums) >= 8 else sum(nums)
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        return {"total": total, "idle": idle}
    return None


def cpu_util_from_stat(prev: Optional[dict], cur: Optional[dict]) -> Optional[float]:
    if not prev or not cur:
        return None
    dt = (cur.get("total") or 0) - (prev.get("total") or 0)
    di = (cur.get("idle") or 0) - (prev.get("idle") or 0)
    if dt <= 0:
        return None
    busy = dt - di
    pct = max(0.0, min(100.0, busy * 100.0 / dt))
    return round(pct, 1)


def parse_voltage_mv(text: str) -> Optional[int]:
    """解析 cpu_volt_mv（形如 ``930 mV (pmic=JWH63782)``）。"""
    return _first_int(text)


def build_sample_from_batch(text: str, elapsed_s: int = 0,
                            prev_stat: Optional[dict] = None,
                            tpu_util: Optional[float] = None,
                            ts: Optional[str] = None,
                            ) -> tuple[dict, Optional[dict]]:
    """把 BATCH_CMD 输出解析为一条 sample，返回 (sample, cur_stat)。"""
    sec = _section_map(text)

    thermal = parse_thermal(sec.get(MARK_THERMAL, ""))
    fan_rpm = _first_int(sec.get(MARK_FAN, ""))
    cpu_mhz = _first_int(sec.get(MARK_CPUF, ""))
    tpu_mhz = _first_int(sec.get(MARK_TPUF, ""))
    cpu_mv = parse_voltage_mv(sec.get(MARK_VOLT, ""))
    tpu_mv = cpu_mv  # 硬件为 CPU/TPU 共享轨

    cur_stat = parse_proc_stat(sec.get(MARK_STAT, ""))
    cpu_util = cpu_util_from_stat(prev_stat, cur_stat)

    venc, vdec = parse_vpuinfo(sec.get(MARK_VPU, ""))
    jpu = parse_jpuinfo(sec.get(MARK_JPU, ""))

    missing: list[str] = []
    if all(v is None for v in thermal):
        missing.append("thermal_c")
    elif any(v is None for v in thermal):
        missing.append("thermal_c")
    if fan_rpm is None:
        missing.append("fan_rpm")
    if cpu_mhz is None:
        missing.append("cpu_mhz")
    if tpu_mhz is None:
        missing.append("tpu_mhz")
    if cpu_mv is None:
        missing.append("cpu_mv")
        missing.append("tpu_mv")
    if cpu_util is None:
        missing.append("cpu_util")
    if tpu_util is None:
        missing.append("tpu_util")
    if venc is None:
        missing.append("venc")
    if vdec is None:
        missing.append("vdec")
    if jpu is None:
        missing.append("jpu")

    sample = {
        "ts": ts or datetime.now().astimezone().isoformat(timespec="seconds"),
        "elapsed_s": int(elapsed_s),
        "thermal_c": thermal,
        "fan_rpm": fan_rpm,
        "cpu_mhz": cpu_mhz,
        "tpu_mhz": tpu_mhz,
        "cpu_mv": cpu_mv,
        "tpu_mv": tpu_mv,
        "cpu_util": cpu_util,
        "tpu_util": tpu_util,
        "venc": venc,
        "vdec": vdec,
        "jpu": jpu,
        "missing": missing,
    }
    return sample, cur_stat


# ---------------------------------------------------------------------------
# 采样器
# ---------------------------------------------------------------------------
_BM_SMI_CMD = (
    "BM=$(ls /opt/sophon/libsophon-*/bin/bm-smi 2>/dev/null | head -1); "
    "[ -n \"$BM\" ] || BM=/opt/sophon/libsophon-0.4.16/bin/bm-smi; "
    "F=/tmp/aging_bm_smi_$$; rm -f $F; "
    "timeout 2 \"$BM\" --file=$F --lms=500 >/dev/null 2>&1 || true; "
    "cat $F 2>/dev/null || true; rm -f $F 2>/dev/null || true"
)


class MetricsSampler:
    """老化多指标采样线程（daemon）；随 aging task 启停。"""

    def __init__(self, test_id: str, ssh=None,
                 ssh_getter=None,
                 log_dir: Optional[Path] = None,
                 interval: float = 5.0,
                 bm_smi_interval: float = 10.0,
                 sudo_password: str = "linaro",
                 on_log=None,
                 ):
        self.test_id = test_id
        self.ssh = ssh
        self._ssh_getter = ssh_getter
        self.log_dir = Path(log_dir) if log_dir is not None else Config.LOG_DIR
        self.path = metrics_path(test_id, self.log_dir)
        self.interval = max(0.5, float(interval))
        self.bm_smi_interval = max(1.0, float(bm_smi_interval))
        self.sudo_password = sudo_password
        self.on_log = on_log
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._start_time = 0.0
        self._prev_stat: Optional[dict] = None
        self._last_bm = 0.0
        self._last_tpu: Optional[float] = None
        self._bm_fail_warned = 0.0
        self._sample_count = 0
        self._lock = threading.Lock()

    # -- 生命周期 --
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._start_time = time.time()
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        self._thread = threading.Thread(
            target=self._run, daemon=True,
            name=f"aging-metrics-{self.test_id}")
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=timeout)
        self.flush()

    def flush(self) -> None:
        # 每条样本写入即 flush；这里仅做存在性检查（保留接口）
        return None

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _get_ssh(self):
        if self._ssh_getter is not None:
            try:
                return self._ssh_getter()
            except Exception:
                return None
        return self.ssh

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.sample_once()
            except Exception as e:
                logger.warning(f"老化指标采样异常（忽略）[{self.test_id}]: {e}")
            if self._stop.wait(self.interval):
                break

    def sample_once(self) -> Optional[dict]:
        """采一条样本并写 JSONL；SSH 不可用/失败时跳过本轮返回 None。"""
        ssh = self._get_ssh()
        if ssh is None:
            return None
        now = time.time()
        try:
            stdout, _stderr, _code = ssh.exec_cmd(BATCH_CMD, timeout=5)
        except Exception as e:
            logger.debug(f"老化指标 SSH 失败，跳过本轮 [{self.test_id}]: {e}")
            return None
        if not stdout or MARK_END not in stdout:
            # SSH 超时/断线/无输出：跳过本轮，绝不抛出影响 aging
            return None

        tpu_util = self._last_tpu
        if now - self._last_bm >= self.bm_smi_interval:
            self._last_bm = now
            tpu_util = self._sample_tpu_util(ssh)
            self._last_tpu = tpu_util

        elapsed = int(max(0.0, now - self._start_time)) if self._start_time else 0
        sample, cur_stat = build_sample_from_batch(
            stdout, elapsed_s=elapsed, prev_stat=self._prev_stat,
            tpu_util=tpu_util)
        if cur_stat:
            self._prev_stat = cur_stat
        self._write_sample(sample)
        self._sample_count += 1
        if self.on_log and (self._sample_count == 1 or self._sample_count % 12 == 0):
            try:
                self.on_log(
                    self.test_id, "INFO", "metrics",
                    f"老化指标样本 #{self._sample_count}: "
                    f"temp={sample.get('thermal_c')} fan={sample.get('fan_rpm')} "
                    f"cpu={sample.get('cpu_mhz')}MHz tpu={sample.get('tpu_mhz')}MHz "
                    f"cpu_util={sample.get('cpu_util')} tpu_util={sample.get('tpu_util')}")
            except Exception:
                pass
        return sample

    def _sample_tpu_util(self, ssh) -> Optional[float]:
        try:
            out, _err, _code = ssh.exec_cmd(
                _BM_SMI_CMD, timeout=5, sudo=True,
                sudo_password=self.sudo_password)
        except Exception as e:
            self._warn_bm_fail(f"bm-smi 执行失败: {e}")
            return None
        if not out:
            self._warn_bm_fail("bm-smi 无输出")
            return None
        parsed = parse_bm_smi(out)
        val = parsed.get("tpu_util")
        if val is None:
            self._warn_bm_fail("bm-smi 解析不到 Tpu-Util")
        return val

    def _warn_bm_fail(self, msg: str) -> None:
        now = time.time()
        if now - self._bm_fail_warned >= 300:
            self._bm_fail_warned = now
            logger.warning(f"老化指标降级（tpu_util=null）[{self.test_id}]: {msg}")

    def _write_sample(self, sample: dict) -> None:
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            line = json.dumps(sample, ensure_ascii=False) + "\n"
            with self._lock:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
        except Exception as e:
            logger.warning(f"写老化指标失败（忽略）[{self.test_id}]: {e}")


# ---------------------------------------------------------------------------
# 读取 / 汇总 / API
# ---------------------------------------------------------------------------
def load_samples(test_id: str, log_dir: Optional[Path] = None) -> list[dict]:
    path = metrics_path(test_id, log_dir)
    if not path.is_file():
        return []
    samples: list[dict] = []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if isinstance(row, dict):
                    samples.append(row)
    except Exception as e:
        logger.warning(f"读取老化指标失败 [{test_id}]: {e}")
        return []
    return samples


def _num_vals(samples: list[dict], key: str) -> list[float]:
    out = []
    for s in samples:
        v = s.get(key)
        if isinstance(v, (int, float)):
            out.append(float(v))
    return out


def _flatten_thermal(samples: list[dict]) -> list[float]:
    out: list[float] = []
    for s in samples:
        tc = s.get("thermal_c")
        if isinstance(tc, list):
            out.extend(float(x) for x in tc if isinstance(x, (int, float)))
    return out


def _vdec_fps(s: dict) -> Optional[float]:
    vdec = s.get("vdec")
    if not isinstance(vdec, list) or not vdec:
        return None
    vals = [float(c.get("fps")) for c in vdec
            if isinstance(c, dict) and isinstance(c.get("fps"), (int, float))]
    return round(sum(vals), 1) if vals else None


def _venc_fps(s: dict) -> Optional[float]:
    v = s.get("venc")
    if isinstance(v, dict) and isinstance(v.get("fps"), (int, float)):
        return float(v["fps"])
    return None


def _jpu_fps(s: dict) -> Optional[float]:
    v = s.get("jpu")
    if isinstance(v, dict) and isinstance(v.get("fps"), (int, float)):
        return float(v["fps"])
    return None


def _stats(vals: list[float], keys: tuple[str, ...]) -> dict:
    if not vals:
        return {k: None for k in keys}
    out = {}
    mn, mx = min(vals), max(vals)
    avg = sum(vals) / len(vals)
    for k in keys:
        if k == "min":
            out[k] = round(mn, 1)
        elif k == "max":
            out[k] = round(mx, 1)
        elif k == "avg":
            out[k] = round(avg, 1)
    return out


def summarize_samples(samples: list[dict]) -> dict:
    """生成 API summary（字段与设计文档一致）。"""
    temps = _flatten_thermal(samples)
    temp_last = None
    for s in reversed(samples):
        tc = s.get("thermal_c")
        if isinstance(tc, list):
            vals = [float(x) for x in tc if isinstance(x, (int, float))]
            if vals:
                temp_last = round(max(vals), 1)
                break
    temp = _stats(temps, ("min", "max", "avg"))
    temp["last"] = temp_last
    fan = _stats(_num_vals(samples, "fan_rpm"), ("min", "max", "avg"))
    cpu_mhz = _stats(_num_vals(samples, "cpu_mhz"), ("min", "max"))
    tpu_mhz = _stats(_num_vals(samples, "tpu_mhz"), ("min", "max"))
    cpu_util = _stats(_num_vals(samples, "cpu_util"), ("max", "avg"))
    tpu_util = _stats(_num_vals(samples, "tpu_util"), ("max", "avg"))
    venc = [x for x in (_venc_fps(s) for s in samples) if x is not None]
    vdec = [x for x in (_vdec_fps(s) for s in samples) if x is not None]
    jpu = [x for x in (_jpu_fps(s) for s in samples) if x is not None]
    return {
        "temp": temp,
        "fan": fan,
        "cpu_mhz": cpu_mhz,
        "tpu_mhz": tpu_mhz,
        "cpu_util": cpu_util,
        "tpu_util": tpu_util,
        "venc_fps": _stats(venc, ("max",)),
        "vdec_fps": _stats(vdec, ("max",)),
        "jpu_fps": _stats(jpu, ("max",)),
    }


def _to_epoch(value) -> Optional[float]:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    try:
        return float(s)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _row_epoch(s: dict) -> Optional[float]:
    return _to_epoch(s.get("ts"))


def _downsample(samples: list[dict], step: Optional[float],
                max_points: int = 1000) -> list[dict]:
    rows = samples
    if step and step > 0:
        buckets: dict[int, dict] = {}
        base = None
        for s in rows:
            ep = _row_epoch(s)
            if ep is None:
                continue
            if base is None:
                base = ep
            idx = int((ep - base) // step)
            buckets[idx] = s
        rows = [buckets[k] for k in sorted(buckets)]
    if len(rows) > max_points:
        stride = (len(rows) + max_points - 1) // max_points
        picked = rows[::stride]
        if picked and picked[-1] is not rows[-1]:
            picked = picked[:max_points - 1] + [rows[-1]]
        rows = picked[:max_points]
    return rows


def query_metrics(test_id: str, log_dir: Optional[Path] = None,
                  from_: str = "", to: str = "",
                  step: Optional[float] = None) -> dict:
    """年龄指标 API 查询：返回 data + summary + count（最多 1000 点）。"""
    samples = load_samples(test_id, log_dir)
    frm = _to_epoch(from_)
    tov = _to_epoch(to)
    if frm is not None or tov is not None:
        filtered = []
        for s in samples:
            ep = _row_epoch(s)
            if ep is None:
                continue
            if frm is not None and ep < frm:
                continue
            if tov is not None and ep > tov:
                continue
            filtered.append(s)
        samples = filtered
    summary = summarize_samples(samples)
    try:
        step_f = float(step) if step not in (None, "") else None
    except (TypeError, ValueError):
        step_f = None
    picked = _downsample(samples, step_f)
    data = []
    for s in picked:
        data.append({
            "time": str(s.get("ts") or ""),
            "thermal_c": s.get("thermal_c"),
            "fan_rpm": s.get("fan_rpm"),
            "cpu_mhz": s.get("cpu_mhz"),
            "tpu_mhz": s.get("tpu_mhz"),
            "cpu_mv": s.get("cpu_mv"),
            "cpu_util": s.get("cpu_util"),
            "tpu_util": s.get("tpu_util"),
            "venc_fps": _venc_fps(s),
            "vdec_fps": _vdec_fps(s),
            "jpu_fps": _jpu_fps(s),
        })
    return {
        "test_id": test_id,
        "data": data,
        "summary": summary,
        "count": len(data),
    }


def metrics_summary_for_idh(test_id: str,
                            log_dir: Optional[Path] = None,
                            archive_dir: str = "") -> Optional[dict]:
    """IDH module_summary.metrics 摘要；无样本返回 None。"""
    samples = load_samples(test_id, log_dir)
    if not samples and archive_dir:
        base = Path(archive_dir)
        for name in ("aging_metrics.jsonl.gz", "aging_metrics.jsonl"):
            p = base / name
            if not p.is_file():
                continue
            try:
                import gzip
                opener = gzip.open if name.endswith(".gz") else open
                with opener(p, "rt", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                        except Exception:
                            continue
                        if isinstance(row, dict):
                            samples.append(row)
                if samples:
                    break
            except Exception:
                continue
    if not samples:
        return None
    temps = _flatten_thermal(samples)
    def _max(vals):
        return round(max(vals), 1) if vals else None
    venc = [x for x in (_venc_fps(s) for s in samples) if x is not None]
    vdec = [x for x in (_vdec_fps(s) for s in samples) if x is not None]
    jpu = [x for x in (_jpu_fps(s) for s in samples) if x is not None]
    return {
        "samples": len(samples),
        "temp_max": _max(temps),
        "fan_rpm_max": _max(_num_vals(samples, "fan_rpm")),
        "cpu_mhz_max": _max(_num_vals(samples, "cpu_mhz")),
        "tpu_mhz_max": _max(_num_vals(samples, "tpu_mhz")),
        "cpu_util_max": _max(_num_vals(samples, "cpu_util")),
        "tpu_util_max": _max(_num_vals(samples, "tpu_util")),
        "venc_fps_max": _max(venc),
        "vdec_fps_max": _max(vdec),
        "jpu_fps_max": _max(jpu),
    }
