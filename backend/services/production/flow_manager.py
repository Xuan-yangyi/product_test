"""生产流程状态机：PREPARE → UBOOT → BOOTING → TESTING → DONE/FAILED。

设计取舍：
- 串口/TFTP 都是阻塞 IO，整条流程跑在独立线程里，接口只做查询与控制；
- 接口测试复用现有 `POST /api/v1/tests` + `start`（走和页面完全一样的路径），
  避免直接操作 TestManager 的内部事件循环；
- 每个流程一个会话目录 `data/production/<flow_id>/`，TFTP 只暴露这个目录。
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx
import yaml

from ...config import Config
from .. import storage_service
from . import audio_prompt, firmware_service, oem_bin, oem_text
from .boot_watcher import McuRecorder, wait_ready
from .tftp_server import get_tftp_server
from .uboot_driver import UbootDriver, UbootError

logger = logging.getLogger(__name__)

CONFIG_PATH = Config.CFG_DIR / "production_config.json"
SESSION_ROOT = Config.DATA_DIR / "production"
# 产线共享 TFTP 目录：oem.bin 生成后额外原子落一份到这里（可用环境变量覆盖）
OEM_TFTP_DIR = Path(os.environ.get("PT_OEM_TFTP_DIR", "/data/tftp"))


def product_tftp_dir(line: str) -> Path:
    """产品专属 TFTP 根目录：data/Firmware/<LINE>（不存在则创建）。

    不是 /data/tftp：产品目录放在固件目录（data/Firmware）下，SE13/SM13
    的 oem_<IP>.bin 分产品存放；固件包文件仍由 TFTP 服务的 extra_root
    （固件包目录）提供，不需要把 1GB 固件复制多份。
    """
    name = str(line or "SM13").strip().upper() or "SM13"
    try:
        base = firmware_service.firmware_dir(load_config()).parent
    except Exception:
        base = Config.ATHENA2_ROOT / "data" / "Firmware"
    d = Path(base) / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def _log_root():
    return storage_service.logs_dir() / "production"


LOG_ROOT = _log_root()   # 兼容旧引用；实际写日志用 _log_root()
# 接口测试走本平台自身的 HTTP 接口；端口可用环境变量覆盖（开发环境常见 8080）
API_BASE = os.environ.get("PT_API_BASE", "http://127.0.0.1:8099/api/v1")

DEFAULT_CONFIG = {
    "serial": {"soc": "/dev/ttyUSB0", "mcu": "/dev/ttyUSB1", "baudrate": 115200},
    "uboot": {"prompt_regex": "(=>|U-Boot>|cvitek>|sophon#)", "prompt_timeout": 300,
              "command_sequence": [], "cmd_timeout": 600},
    "boot": {"ready_regex": "(login:|Buildroot.*login:)", "timeout": 900, "idle_timeout": 180,
             "ssh_delay_seconds": 20},
    "tftp": {"bind": "0.0.0.0", "port": 69, "blocksize": 1468,
             "windowsize": 16, "external": False, "root": ""},
    "firmware": {"dir": "data/Firmware/cv84x6", "file": "tftp"},
    # SD config.txt 的 eth1ip 由平台生成（startup._config_txt）时使用；
    # 默认留空 → 写 eth1ip=（现场按工位填写），不写死默认，避免写错网段。
    "eth": {"eth1_ip": "", "lines": {}},
    "verify": {"md5_manifest": ["*.md5", "md5sum.txt"],
               "uboot_md5_regex": "", "post_boot_cmd": "bm_version",
               "post_boot_expect": ""},
    "test": {"test_type": "sm13_interface_test", "profile": ""},
    # DUT 心跳（UDP）：agent 200ms 一包；600ms 无包判离线；测试机选网卡由
    # source_ip 记录，不强制 bind 产测网卡；token 可防串包（可选配置）。
    "heartbeat": {"enabled": True, "port": 18090, "bind": "0.0.0.0",
                  "grace_seconds": 0.6, "interval_ms": 200, "token": ""},
}
TEST_TYPE_TO_LINE = {
    "se13_interface_test": "SE13", "se13_aging_test": "SE13",
    "sm13_interface_test": "SM13", "sm13_aging_test": "SM13",
}


def line_for_test_type(test_type: str) -> str:
    text = str(test_type or "").strip().lower()
    if text in TEST_TYPE_TO_LINE:
        return TEST_TYPE_TO_LINE[text]
    if "se13" in text:
        return "SE13"
    if "sm13" in text:
        return "SM13"
    return ""


def eth1_ip_for_test_type(test_type: str, cfg: dict = None) -> str:
    """SD config.txt 的 eth1ip（平台配置，供 startup 生成配置使用）。

    优先级：`eth.lines.<LINE>` → `eth.eth1_ip` → 空串（默认留空，现场按
    工位填写）。脚本本身只从 SD config.txt 读取 eth1ip，平台不再向脚本
    传 `--eth1-ip`。值非法时抛 ValueError，避免写入非法配置。
    """
    cfg = load_config() if cfg is None else (cfg or {})
    eth = cfg.get("eth") or {}
    line = line_for_test_type(test_type)
    lines = eth.get("lines") or {}
    value = lines.get(line) if line and isinstance(lines, dict) else ""
    if not str(value or "").strip():
        value = eth.get("eth1_ip") or ""
    value = str(value).strip()
    if not value:
        return ""
    if not _is_valid_ipv4(value):
        raise ValueError(f"平台配置 eth.eth1_ip 非法: {value!r}（需要 IPv4 地址）")
    return value


def _is_valid_ipv4(value: str) -> bool:
    """与 test_network.sh 的 is_valid_ipv4 同口径：拒绝空段/前导零/首尾点/连续点。"""
    text = str(value or "")
    if not text or text.startswith(".") or text.endswith(".") or ".." in text:
        return False
    parts = text.split(".")
    if len(parts) != 4:
        return False
    for part in parts:
        if not part.isdigit() or not part.isascii():
            return False
        if len(part) > 1 and part.startswith("0"):
            return False
        if len(part) > 3 or not 0 <= int(part) <= 255:
            return False
    return True


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def station_oem_name(device_ip: str) -> str:
    """与 U-Boot tftp_make_oem_file() 保持同一规则。"""
    ip = (device_ip or "").strip()
    if not ip:
        return "oem.bin"
    sid = ip.replace(".", "_").replace(":", "_")
    return f"oem_{sid}.bin"


def line_from_dts(dts_type: str) -> str:
    """按 DTS_TYPE 判断产品线：cv84x6_se13v1_* → SE13，cv84x6_sm13v1_* → SM13。"""
    text = str(dts_type or "").strip().lower()
    if not text:
        return ""
    if "se13" in text:
        return "SE13"
    if "sm13" in text:
        return "SM13"
    return ""


_LINE_PRODUCT_DEFAULTS = {
    "SE13": {"product": "SE13", "product_type": "0x01",
             "module_type": "S64-A0-A3-10",
             "test_type": "se13_interface_test"},
    "SM13": {"product": "SM13", "product_type": "0x16",
             "module_type": "S64-N3-83-10",
             "test_type": "sm13_interface_test"},
}


def auto_product_tftp_root(line: str, fw_path) -> Path | None:
    """单次生产：未指定 tftp_root 时按产品线默认用 data/Firmware/<LINE>。

    只在固件包是目录（auto TFTP 会拉 boot.scr/分片）时启用；后续
    sync_tftp_root 会把固件硬链接进该目录，OEM 也会写进去。
    """
    if str(line or "").upper() not in ("SE13", "SM13"):
        return None
    try:
        if not Path(fw_path).is_dir():
            return None
    except Exception:
        return None
    return product_tftp_dir(line)


def apply_dts_line_inference(params: dict) -> dict:
    """单次生产：按选择的 DTS_TYPE 推断产品线，并同步 product/test_type。

    SE13 / SM13 的 DTS 命名不同（cv84x6_se13v1_32G / cv84x6_sm13v1_32G），
    现场只选 DTS 时也能自动落到对应产品线，后续 TFTP 会切到
    data/Firmware/<LINE> 产品目录。
    """
    if not isinstance(params, dict):
        return params
    line = line_from_dts(params.get("dts_type", ""))
    if line not in ("SE13", "SM13"):
        return params
    old_line = str(params.get("line") or "").strip().upper()
    params["line"] = line
    if line != old_line:
        defaults = _LINE_PRODUCT_DEFAULTS[line]
        params["product"] = defaults["product"]
        params["product_type"] = defaults["product_type"]
        params["module_type"] = defaults["module_type"]
        test_type = str(params.get("test_type") or "").strip()
        if not test_type or any(
                str(ln).lower() in test_type.lower() for ln in ("sm13", "se13")):
            params["test_type"] = defaults["test_type"]
    return params


def expected_tftp_files(root: str | Path) -> list[str]:
    """从固件包的 u-boot .cmd 脚本解析本轮 TFTP 会拉取的文件列表。"""
    root = Path(root)
    names: set[str] = set()
    try:
        cmd_files = list(root.glob("*.cmd"))
    except Exception:
        return []
    for p in cmd_files:
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for line in text.splitlines():
            if "tftp " not in line:
                continue
            for token in line.split():
                name = token.rstrip(";'\"").rsplit("/", 1)[-1]
                if "$" in name or "." not in name:
                    continue
                if re.fullmatch(r"[A-Za-z0-9_.-]+", name):
                    names.add(name)
    return sorted(names)


def flow_tftp_peer_ip(params: dict) -> str:
    """U-Boot 实际使用的 ipaddr：有 uboot_ip 时 OEM 文件名必须跟它走。"""
    return str((params or {}).get("uboot_ip")
               or (params or {}).get("device_ip") or "").strip()


def adapt_oem_write_sequence(sequence: list[str], line: str) -> list[str]:
    """SE13 手动流程必须用 cvi_oem_merge，不能直接 cvi_oem_write。

    平台 SE13 bin 的 SN/MAC 全 0，cvi_oem_write 会原样写 boot1，把设备出厂
    SN/MAC 清零；cvi_oem_merge 只在源字段全 0 时继承设备内置值。
    """
    seq = [str(x) for x in (sequence or [])]
    if str(line or "").upper() != "SE13":
        return seq
    out = []
    pat = re.compile(r"\bcvi_oem_write\s+(\S+)\s+(\S+)(?:\s+\S+)?")
    for cmd in seq:
        if "cvi_oem_write" in cmd:
            cmd = pat.sub(r"cvi_oem_merge \1 \2 0", cmd)
        out.append(cmd)
    return out


def expected_flow_tftp_files(root: str | Path, oem_file: str,
                             auto_tftp: bool, fw_name: str = "") -> list[str]:
    """本流程完整文件清单。

    auto TFTP 由 U-Boot 自己按 oem -> boot_fip.scr -> boot_emmc.scr 拉取，
    不拉厂商 boot.scr；手动 U-Boot 指令序列会额外拉 /<fw>/boot.scr，
    如果只按 .cmd 统计会少 1 个文件，进度永远到不了 100%。
    """
    root_p = Path(root)
    names = set(expected_tftp_files(root_p))
    if oem_file:
        names.add(Path(oem_file).name)
    if not auto_tftp:
        candidates = []
        if fw_name:
            candidates.append(f"{fw_name}/boot.scr")
        candidates.append("boot.scr")
        for name in candidates:
            try:
                if (root_p / name).is_file():
                    names.add("boot.scr")
                    break
            except Exception:
                continue
    return sorted(names)


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
        for k, v in data.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.warning(f"读取 production_config.json 失败，用默认值: {e}")
    return cfg


_config_lock = threading.Lock()


def save_config(payload: dict) -> dict:
    # 读-改-写必须串行，否则两个 PUT 并发会丢更新/写出半截配置
    with _config_lock:
        cfg = load_config()
        for k, v in (payload or {}).items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
        tmp = CONFIG_PATH.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, CONFIG_PATH)
    return cfg


def _db():
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=15)
    con.row_factory = sqlite3.Row
    return con


def ensure_runs_table() -> None:
    con = _db()
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS production_runs (
                id TEXT PRIMARY KEY,
                line TEXT, test_type TEXT, profile TEXT,
                sn0 TEXT, sn1 TEXT, mac0 TEXT, mac1 TEXT,
                device_ip TEXT, firmware TEXT, firmware_md5 TEXT,
                status TEXT, step TEXT, error TEXT,
                test_id TEXT, log_path TEXT,
                started_at TEXT, finished_at TEXT
            )
        """)
        con.commit()
    finally:
        con.close()


class FlowManager:
    def __init__(self):
        self._flows: dict[str, dict] = {}
        # 可重入：cleanup 在持锁状态下判断“是否最后一个流程”并 stop TFTP，
        # 与 start() 添加新 flow 互斥，避免刚停服务又来了新工位。
        self._lock = threading.RLock()
        self._tftp = get_tftp_server()
        # 多工位：同一工位只能有一条 flow，不同工位可并发
        self._active_by_station: dict[str, str] = {}
        self._cleanup_orphans()

    def _cleanup_orphans(self) -> None:
        """进程启动时的收尾：删孤儿会话目录、把幽灵 running 记录标为 interrupted。

        平台重启会直接杀掉流程线程，finally 里的清理不会执行；不扫的话会留下
        会话目录（含 SN/MAC）和永远 running 的记录，还可能让下一条流程复用错误状态。
        """
        try:
            if SESSION_ROOT.is_dir():
                for d in SESSION_ROOT.iterdir():
                    if d.is_dir():
                        shutil.rmtree(d, ignore_errors=True)
            con = _db()
            try:
                con.execute("UPDATE production_runs SET status='interrupted', "
                            "step=COALESCE(NULLIF(step,''),'unknown'), "
                            "error='平台重启，流程被中断', finished_at=? "
                            "WHERE status='running'", (_now(),))
                con.commit()
            finally:
                con.close()
        except Exception as e:
            logger.warning(f"启动清理孤儿会话失败（忽略）: {e}")

    # ------------------------------------------------------------------ 配置
    def config(self) -> dict:
        cfg = load_config()
        cfg["_serial_ports"] = self._scan_ports()
        cfg["_tftp"] = self._tftp.status()
        return cfg

    @staticmethod
    def _scan_ports() -> dict:
        try:
            from .uboot_driver import scan_ports
            ports = scan_ports()
        except Exception:
            ports = []
        return {"available": ports}

    # ------------------------------------------------------------------ 查询
    def get(self, flow_id: str) -> dict | None:
        with self._lock:
            flow = self._flows.get(flow_id)
            return self._public(flow) if flow else None

    def list(self, limit: int = 20) -> list[dict]:
        with self._lock:
            items = sorted(self._flows.values(), key=lambda f: f["started_at"], reverse=True)
        return [self._public(f) for f in items[:limit]]

    def _public(self, flow: dict) -> dict:
        return {
            "flow_id": flow["flow_id"],
            "station_id": flow.get("station_id", ""),
            "status": flow["status"],
            "step": flow["step"],
            "params": flow["params"],
            "steps": flow["steps"],
            "logs": list(flow["logs"])[-200:],
            "error": flow["error"],
            "test_id": flow["test_id"],
            "progress": flow.get("progress") or {},
            "firmware": flow.get("firmware", {}),
            "md5": flow.get("md5", {}),
            "tftp_expected": flow.get("tftp_expected") or [],
            "started_at": flow["started_at"],
            "finished_at": flow["finished_at"],
        }

    # ------------------------------------------------------------------ 控制
    def start(self, params: dict) -> dict:
        cfg = load_config()
        params = apply_dts_line_inference(dict(params or {}))
        station_id = str(params.get("station_id") or params.get("device_ip") or "default")
        with self._lock:
            # 同一工位只允许一条流程；TFTP 根目录是全局的，但 OEM 文件按工位命名，
            # 不同工位可以并发。串口模式仍不适合多工位（串口独占）。
            active_id = self._active_by_station.get(station_id)
            if active_id:
                active = self._flows.get(active_id)
                if active and active["status"] == "running":
                    raise RuntimeError(f"工位 {station_id} 已有生产流程在运行"
                                       f"（{active_id}），请先等待或中止")
            flow_id = uuid.uuid4().hex[:12]
            flow = {
                "flow_id": flow_id,
                "station_id": station_id,
                "status": "running",
                "step": "prepare",
                "params": params,
                "steps": [],
                "logs": [],
                "error": "",
                "test_id": "",
                "started_at": _now(),
                "finished_at": "",
                "abort": threading.Event(),
                "cfg": cfg,
                "session": "",
                "claimed": {"sn": [], "mac": []},
            }
            self._flows[flow_id] = flow
            self._active_by_station[station_id] = flow_id
            # 只保留最近 30 条，避免长跑内存无限增长
            if len(self._flows) > 30:
                for old in sorted(self._flows.values(), key=lambda f: f["started_at"])[:-30]:
                    if old["status"] != "running":
                        self._flows.pop(old["flow_id"], None)
        ensure_runs_table()
        self._persist(flow)
        threading.Thread(target=self._run, args=(flow,), daemon=True,
                         name=f"production-{flow_id}").start()
        return self._public(flow)

    def abort(self, flow_id: str) -> bool:
        with self._lock:
            flow = self._flows.get(flow_id)
        if not flow:
            return False
        flow["abort"].set()
        self._log(flow, "收到中止请求")
        return True

    # ------------------------------------------------------------------ 内部
    def _log(self, flow: dict, msg: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
        flow["logs"].append(line)
        if len(flow["logs"]) > 800:
            del flow["logs"][:200]
        try:
            path = _log_root() / f"{flow['flow_id']}.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def _step(self, flow: dict, name: str, detail: str = "") -> None:
        flow["step"] = name
        flow["steps"].append({"name": name, "status": "running",
                              "started": _now(), "detail": detail})
        self._log(flow, f"=== 阶段 {name} 开始 {detail}".rstrip())

    def _step_done(self, flow: dict, ok: bool = True, detail: str = "") -> None:
        if flow["steps"]:
            flow["steps"][-1].update({"status": "done" if ok else "failed",
                                      "finished": _now(), "detail": detail or flow["steps"][-1].get("detail", "")})
        self._log(flow, f"=== 阶段 {flow['step']} {'完成' if ok else '失败'} {detail}".rstrip())

    def _fail(self, flow: dict, error: str) -> None:
        # 中止导致的失败单独记为 aborted，便于统计时区分「设备问题」和「人为中止」
        aborted = flow["abort"].is_set()
        flow["status"] = "aborted" if aborted else "failed"
        flow["error"] = error
        flow["finished_at"] = _now()
        self._step_done(flow, ok=False, detail=error)
        self._log(flow, f"流程{'已中止' if aborted else '失败'}: {error}")
        self._persist(flow)
        if not aborted:
            # 号池并发认领失败属于正常竞争，由工位任务立即重新取号，不播报失败语音
            from .station_loop import _is_pool_conflict
            if not _is_pool_conflict(error):
                audio_prompt.play_result(flow, False)

    # -- 主流程 ---------------------------------------------------------
    def _run(self, flow: dict) -> None:
        cfg = flow["cfg"]
        try:
            if not self._prepare(flow, cfg):
                return
            if not self._uboot(flow, cfg):
                return
            if not self._booting(flow, cfg):
                return
            if not self._testing(flow, cfg):
                # 测试失败/中止也要把 DTS 切回正式，避免设备停留在产测 dts
                try:
                    self._restore_dts(flow, cfg)
                except Exception as e:
                    self._log(flow, f"测试失败后恢复 DTS 异常（忽略）: {e}")
                return
            if not self._restore_dts(flow, cfg):
                return
            flow["status"] = "done"
            flow["finished_at"] = _now()
            self._step(flow, "done")
            self._step_done(flow)
            self._persist(flow)
            self._commit_claims(flow, ok=True)
            audio_prompt.play_result(flow, True)
        except Exception as e:
            logger.exception("生产流程异常")
            self._fail(flow, f"异常: {e}")
        finally:
            self._cleanup(flow)

    def _other_running_flows(self, flow: dict) -> list[dict]:
        """除当前流程外仍在运行的流程（用于共享 TFTP 判断）。"""
        fid = flow.get("flow_id")
        with self._lock:
            return [f for f in self._flows.values()
                    if f.get("flow_id") != fid and f.get("status") == "running"]

    def _cleanup(self, flow: dict) -> None:
        """流程收尾：停 TFTP（不再对外提供 OEM/固件）、删会话目录（含 SN/MAC）、号释放。"""
        session = flow.get("session") or ""
        try:
            # 只有当前 TFTP 仍在服务本流程时才停；共享 root 的最后一条流程
            # 退出时停服务，还有别的工位在跑则继续复用。
            cur_root = str(self._tftp.status().get("root") or "")
            owns = bool(session) and cur_root and Path(cur_root) == Path(session).resolve()
            shared = bool(flow.get("_tftp_root")) and cur_root and \
                Path(cur_root) == Path(flow["_tftp_root"]).resolve()
            with self._lock:
                # 与 start() 互斥：若此刻还没有别的运行流程，才停共享 TFTP
                stop_shared = shared and not any(
                    f.get("flow_id") != flow.get("flow_id")
                    and f.get("status") == "running"
                    for f in self._flows.values())
                if owns or stop_shared:
                    self._tftp.stop()
                    self._tftp.set_extra_root(None)
                    self._tftp.set_event_handler(None)
            pinned = flow.get("_pinned_arp") or {}
            if pinned.get("ip"):
                import subprocess as _sp
                _sp.run(["ip", "neigh", "del", pinned["ip"], "dev", pinned.get("dev", "eth1")],
                        capture_output=True, text=True, timeout=5)
        except Exception:
            pass
        if session and Path(session).is_dir():
            try:
                shutil.rmtree(session, ignore_errors=True)
            except Exception:
                pass
        self._stop_dut_heartbeat(flow)
        if flow["status"] != "done":
            self._commit_claims(flow, ok=False)
        with self._lock:
            sid = flow.get("station_id")
            if sid and self._active_by_station.get(sid) == flow["flow_id"]:
                self._active_by_station.pop(sid, None)
        self._persist(flow)

    def _should_stop(self, flow: dict) -> bool:
        return flow["abort"].is_set()

    @staticmethod
    def _resolve_task_tftp_root(raw: str) -> Path | None:
        """任务级 TFTP root：绝对路径或相对 ATHENA2_ROOT；留空返回 None。"""
        raw = str(raw or "").strip()
        if not raw:
            return None
        p = Path(raw)
        if not p.is_absolute():
            p = Config.ATHENA2_ROOT / p
        p = p.resolve()
        if not p.is_dir():
            raise ValueError(f"任务 TFTP root 不存在或不是目录: {p}")
        return p

    def _prepare(self, flow: dict, cfg: dict) -> bool:
        self._step(flow, "prepare")
        params = flow["params"]
        try:
            # 0) 工位地址校验：拒绝本机地址（历史上把平台自己当设备烧过）
            device_ip = str(params.get("device_ip") or "").strip()
            server_ip = str(params.get("server_ip") or "").strip()
            # U-Boot 用 ipaddr 生成 oem_<ip>.bin；有独立 TFTP 网时必须以
            # uboot_ip 为准，否则平台写的文件名和板子要拉的对不上。
            tftp_ip = flow_tftp_peer_ip(params) or device_ip
            oem_name = station_oem_name(tftp_ip)
            try:
                from ..oem_service import get_oem_service
                if get_oem_service()._is_local_ip(device_ip):
                    raise ValueError(f"设备 IP {device_ip} 是平台自身地址，请填写被测板 IP")
            except ValueError:
                raise
            except Exception:
                pass
            if server_ip in ("", "127.0.0.1", "localhost") or server_ip == device_ip:
                raise ValueError(f"平台自身 IP 不可用（{server_ip}）：u-boot 无法从该地址拉取文件")

            # 1) 取号池里的 SN/MAC（校验收属产品线且未使用）
            # SE13 只用 Device SN，MAC 由设备自带，不要求也不占用 MAC 号
            line = params.get("line") or "SM13"
            is_se13 = str(line).upper() == "SE13"
            pre_reserved = bool(params.get("pre_reserved"))
            sn = self._pool_row("sn", params.get("sn_id"))
            mac = None if is_se13 else self._pool_row("mac", params.get("mac_id"))
            if not sn or (not is_se13 and not mac):
                raise ValueError("请先选择 Device SN" if is_se13 else "请先选择 SN 与 MAC")
            rows = [(sn, "SN")]
            if mac:
                rows.append((mac, "MAC"))
            for row, kind in rows:
                if row["line"] != line:
                    raise ValueError(f"{kind} 属于 {row['line']} 号池，与当前产品线 {line} 不一致")
                if pre_reserved:
                    if row["status"] not in ("reserved", "burning", "retry", "used"):
                        raise ValueError(f"{kind} 预占状态异常：{row['status']}")
                elif row["status"] != "unused":
                    raise ValueError(f"{kind} {row['sn0'] if kind == 'SN' else row['mac0']} "
                                     f"当前状态为 {row['status']}，不能用于生产")
            flow["params"].update({"sn0": sn["sn0"], "sn1": sn["sn1"],
                                   "mac0": (mac["mac0"] if mac else ""),
                                   "mac1": (mac["mac1"] if mac else "")})

            # 2) 占用号池（原子认领，失败立刻退出，避免两条流程抢同一号）
            from ..oem_service import get_oem_service
            svc = get_oem_service()
            if pre_reserved:
                # 本工位上一轮未完成的号：继续沿用，不再重复认领
                flow["claimed"]["sn"] = [sn["id"]]
                flow["claimed"]["mac"] = [mac["id"]] if mac else []
                self._touch_claims(flow)
                self._log(flow, f"沿用本工位未完成号 SN id={sn['id']}"
                                + (f" / MAC id={mac['id']}" if mac else ""))
            else:
                svc.reserve("sn", [sn["id"]])
                flow["claimed"]["sn"] = [sn["id"]]
                if mac:
                    try:
                        svc.reserve("mac", [mac["id"]])
                        flow["claimed"]["mac"] = [mac["id"]]
                    except Exception:
                        svc.release("sn", [sn["id"]])
                        flow["claimed"]["sn"] = []
                        raise
                self._log(flow, f"已占用号池 SN id={sn['id']}"
                                + (f" / MAC id={mac['id']}" if mac else ""))
                self._touch_claims(flow)

            # 3) 固件校验（文件名必须是纯文件名，防止路径穿越）
            # 配置的固件目录本身允许是软链（如 tftp -> /data/tftp）；
            # 先解析基目录，再检查包路径是否越界，避免把合法软链误判为越界。
            fw_dir = firmware_service.firmware_dir(cfg).resolve()
            fw_name = str(params.get("firmware") or cfg.get("firmware", {}).get("file", ""))
            if not fw_name or Path(fw_name).name != fw_name or "/" in fw_name or "\\" in fw_name:
                raise ValueError(f"固件文件名非法: {fw_name!r}")
            fw_path = (fw_dir / fw_name).resolve()
            try:
                fw_path.relative_to(fw_dir)
            except ValueError:
                raise ValueError(f"固件路径越界: {fw_name}")
            check = firmware_service.verify(fw_path, cfg)
            fw_size = (firmware_service.package_size(fw_path) if fw_path.is_dir()
                       else fw_path.stat().st_size if fw_path.is_file() else 0)
            flow["firmware"] = {"name": fw_name, "path": str(fw_path),
                                "kind": "package" if fw_path.is_dir() else "file",
                                "size": fw_size}
            flow["md5"] = {"firmware": check.get("md5", ""),
                           "expected": check.get("expected", ""),
                           "ok": check["ok"], "reason": check["reason"]}
            self._log(flow, f"固件 {fw_name} 指纹={check.get('md5','')} ({check['reason']})")
            if not check["ok"]:
                raise ValueError(check["reason"])

            # 4) 生成 OEM 到会话目录：oem.bin 给 u-boot 烧 boot1，OEM.txt 留档便于比对
            session = SESSION_ROOT / flow["flow_id"]
            session.mkdir(parents=True, exist_ok=True)
            flow["session"] = str(session)
            fields = oem_text.line_fields(
                line, sn["sn0"], sn["sn1"],
                (mac["mac0"] if mac else ""), (mac["mac1"] if mac else ""),
                {
                    "product_type": params.get("product_type", ""),
                    "module_type": params.get("module_type", ""),
                    "dts_type": params.get("dts_type", ""),
                    "product": params.get("product", ""),
                    "chip": params.get("chip", ""),
                    "hw_version": params.get("hw_version") or "V1.0",
                    "vender": "SOPHGO",
                })
            blob = oem_bin.build_oem_bin(fields)
            (session / "oem.bin").write_bytes(blob)
            # 手动 U-Boot 指令序列使用 oem_<ipaddr>.bin；会话目录也放一份，
            # 这样 root=session 的旧模式同样能拉到工位专属文件。
            (session / oem_name).write_bytes(blob)
            (session / "OEM.txt").write_text(oem_text.build_oem_text(fields), encoding="utf-8")
            oem_md5 = firmware_service.md5_of(session / "oem.bin", use_cache=False)
            flow["md5"]["oem"] = oem_md5
            self._log(flow, f"已生成 oem.bin ({len(blob)}B, md5={oem_md5}) -> {session / 'oem.bin'}")

            # 4.5) 清理上一轮残留 TFTP 延后到确定本次 root 之后再做：
            # 多工位共用 /data/tftp（或同一个固件包）时必须复用正在服务的
            # 实例，否则新工位一 prepare 就会打断别的工位正在传的固件。

            # 4.55) 任务级 TFTP root：优先于全局 tftp.root（external=false 时生效）
            task_tftp_root = self._resolve_task_tftp_root(params.get("tftp_root"))
            if task_tftp_root:
                flow["tftp_root"] = str(task_tftp_root)
                self._log(flow, f"任务指定 TFTP root: {task_tftp_root}")
            else:
                # 单次生产（非循环）也按产品线切到 data/Firmware/<LINE>：
                # 该目录自包含 OEM + 固件（下面 sync_tftp_root 硬链接同步）。
                try:
                    _auto_root = auto_product_tftp_root(line, fw_path)
                except Exception as e:
                    self._log(flow, f"创建产品 TFTP 目录失败（继续使用默认 root）: {e}")
                    _auto_root = None
                if _auto_root:
                    task_tftp_root = _auto_root
                    params["tftp_root"] = str(task_tftp_root)
                    flow["tftp_root"] = str(task_tftp_root)
                    self._log(flow, f"按产品线切换 TFTP 目录: {task_tftp_root}")

            # 4.6) 额外落一份到产线 TFTP 共享目录 /data/tftp；
            # 同时再落一份到配置的固件包目录（.../Firmware/cv84x6/tftp）
            # 多工位：文件名按工位 IP 区分，避免并发互相覆盖。
            flow["oem_file"] = oem_name
            _oem_targets = [("TFTP共享目录", OEM_TFTP_DIR)]
            try:
                _pkg_dir = firmware_service.package_dir(cfg)
                if fw_path.is_dir() and _pkg_dir != OEM_TFTP_DIR:
                    _oem_targets.append(("固件目录", _pkg_dir))
            except Exception:
                pass
            if task_tftp_root:
                _known = {p.resolve() for _, p in _oem_targets}
                if task_tftp_root not in _known:
                    _oem_targets.append(("任务TFTP目录", task_tftp_root))
            for _label, _dir in _oem_targets:
                try:
                    if not _dir.is_dir():
                        _dir.mkdir(parents=True, exist_ok=True)
                    _tmp = _dir / f".{oem_name}.tmp"
                    _tmp.write_bytes(blob)
                    os.replace(_tmp, _dir / oem_name)
                    self._log(flow, f"{oem_name} 已放到 {_dir / oem_name} ({_label})")
                except Exception as _e:
                    try:
                        (_dir / f".{oem_name}.tmp").unlink()
                    except Exception:
                        pass
                    raise ValueError(f"写入 {_dir / oem_name} 失败: {_e}")

            # 5) 固件软链进会话目录（TFTP 只暴露会话目录 + 固件包目录）
            link = session / fw_name
            if link.exists() or link.is_symlink():
                if link.is_dir() and not link.is_symlink():
                    shutil.rmtree(link, ignore_errors=True)
                else:
                    link.unlink()
            link.symlink_to(fw_path)

            # 6) 启动 TFTP（bind/port 取配置，改配置能生效）
            self._tftp.set_event_handler(lambda e: self._log(flow, f"[tftp] {e}"))
            tftp_cfg = cfg.get("tftp", {})
            if tftp_cfg.get("external"):
                _root_hint = str(tftp_cfg.get("root") or "").strip()
                if _root_hint:
                    _root_path = Path(_root_hint)
                    if not _root_path.is_absolute():
                        _root_path = Config.ATHENA2_ROOT / _root_path
                    if not _root_path.is_dir():
                        raise RuntimeError(f"TFTP root 不存在: {_root_path}")
                    self._log(flow, f"TFTP 使用系统服务（dnsmasq），root={_root_path}")
                    # 外部 TFTP 也保持产品目录自包含：DTS/产品线切到 SE13/SM13
                    # 时把固件同步进该 root，否则只有 OEM 没有 boot_fip.scr 等。
                    try:
                        from .tftp_server import sync_tftp_root
                        if fw_path.is_dir():
                            _n = sync_tftp_root(_root_path, fw_path)
                            self._log(flow, f"外部 TFTP 目录已同步固件: "
                                            f"{_root_path} ({_n} 个)")
                    except Exception as _se:
                        self._log(flow, f"同步外部 TFTP 目录失败（忽略）: {_se}")
                    # OEM 也放到外部 root（外部 TFTP 只认固定 root）
                    _oem_name = flow.get("oem_file") or "oem.bin"
                    try:
                        _tmp = _root_path / f".{_oem_name}.tmp"
                        _tmp.write_bytes(blob)
                        os.replace(_tmp, _root_path / _oem_name)
                        self._log(flow, f"{_oem_name} 已放到 {_root_path / _oem_name} (外部 TFTP root)")
                    except Exception as _oe:
                        self._log(flow, f"写入外部 TFTP root OEM 失败: {_oe}")
                else:
                    self._log(flow, "TFTP 使用系统服务（dnsmasq），跳过内置 TFTP 启动")
                if flow.get("tftp_root"):
                    self._log(flow, f"⚠ 任务指定 TFTP root={flow['tftp_root']}，但 external=true "
                                    f"使用系统 TFTP，root 由服务配置固定；如需按任务生效请设 tftp.external=false")
            else:
                self._tftp.configure(tftp_cfg.get("bind", "0.0.0.0"), int(tftp_cfg.get("port", 69)))
                _tftp_root = flow.get("tftp_root") or str(tftp_cfg.get("root") or "").strip()
                if _tftp_root:
                    _root_path = Path(_tftp_root)
                    if not _root_path.is_absolute():
                        _root_path = Config.ATHENA2_ROOT / _root_path
                    if not _root_path.is_dir():
                        raise RuntimeError(f"TFTP root 不存在: {_root_path}")
                    _root_display = str(_root_path)
                else:
                    # 未显式配置 root 时：auto_tftp 用固件包目录（boot*.scr + 分片都在里面），
                    # 非 auto_tftp 用会话目录（oem.bin + 固件软链）。
                    if cfg.get("uboot", {}).get("auto_tftp") and fw_path.is_dir():
                        _root_path = fw_path
                    else:
                        _root_path = session
                    _root_display = str(_root_path)

                _oem_name = flow.get("oem_file") or "oem.bin"
                if not (_root_path / _oem_name).is_file():
                    raise RuntimeError(f"TFTP root 缺少 {_oem_name}: {_root_path}")

                desired_root = _root_path.resolve()
                # 多工位共用一个 TFTP root 时复用正在服务的实例；只有确认
                # 没有别的运行中流程时才允许 stop/切 root，避免打断别人的
                # 大文件传输。不同 root 的并发流程直接拒绝。
                if self._tftp.running:
                    cur_root = Path(str(self._tftp.status().get("root") or "")).resolve()
                    if cur_root != desired_root:
                        others = self._other_running_flows(flow)
                        if others:
                            raise RuntimeError(
                                f"TFTP 正被其他工位流程使用（root={cur_root}），"
                                f"不能切换 root 到 {desired_root}")
                        self._tftp.stop()
                        self._tftp.set_extra_root(None)
                # 产品目录必须自包含：把固件包同步到任务 TFTP 目录
                # （硬链接，不额外占空间），否则 boot.scr/fip.bin 会找不到。
                if task_tftp_root:
                    try:
                        from .tftp_server import sync_tftp_root
                        _tp = Path(task_tftp_root).resolve()
                        if fw_path.is_dir():
                            _n = sync_tftp_root(_tp, fw_path)
                            self._log(flow, f"产品 TFTP 目录已同步固件: "
                                            f"{_tp} ({_n} 个)")
                    except Exception as _se:
                        self._log(flow, f"同步产品 TFTP 目录失败（忽略）: {_se}")
                self._tftp.set_root(_root_path)
                self._tftp.set_extra_root(fw_path if fw_path.is_dir() else fw_path.parent)
                self._tftp.reset_peer(tftp_ip)
                if not self._tftp.start():
                    raise RuntimeError(self._tftp.status().get("error") or "TFTP 启动失败")
                flow["_tftp_root"] = str(desired_root)
                self._log(flow, f"TFTP 就绪 {self._tftp.status()['bind']}:{self._tftp.status()['port']} -> {_root_display}")
                # 任务级 root 也要自检：不能因为配置了 tftp_root 就跳过
                # oem/boot.scr 可拉取性检查，否则板子要等到上电才发现。
                self._tftp_selftest(flow, tftp_cfg, fw_name, fw_path.is_dir())
                try:
                    _root = Path(self._tftp.status().get("root") or "")
                    flow["tftp_expected"] = expected_flow_tftp_files(
                        _root, flow.get("oem_file") or "oem.bin",
                        bool(cfg.get("uboot", {}).get("auto_tftp")), fw_name)
                    self._log(flow, f"TFTP 预计文件数: {len(flow['tftp_expected'])}")
                except Exception as e:
                    flow["tftp_expected"] = []
                    self._log(flow, f"计算 TFTP 文件数失败（忽略）: {e}")
        except Exception as e:
            self._fail(flow, f"准备失败: {e}")
            return False

        self._step_done(flow, detail=f"SN={flow['params'].get('sn0')} MAC={flow['params'].get('mac0')}")
        return True

    def _clear_autotftp_marker(self, flow: dict) -> dict:
        """SSH 清 U-Boot ATFT 标记；板子不在线/SSH 不通只记 warning，不失败。"""
        ip = str(flow["params"].get("device_ip")
                 or flow["params"].get("uboot_ip") or "").strip()
        if not ip:
            return {"ok": False, "error": "缺少 device_ip"}
        try:
            from ..oem_service import get_oem_service
            r = get_oem_service().clear_autotftp_marker(ip)
            if not r.get("ok"):
                self._log(flow, f"清除 ATFT 标记失败（板子可能未上电）: {r}")
            return {**r, "by": "ssh"}
        except Exception as e:
            self._log(flow, f"清除 ATFT 标记异常（忽略）: {e}")
            return {"ok": False, "error": str(e)[:160], "by": "ssh"}

    def _tftp_selftest(self, flow: dict, tftp_cfg: dict, fw_name: str, is_package: bool) -> None:
        """在通知板子拉文件之前，先用本地 TFTP 客户端自检一次。

        现场踩过：服务实例复用了旧的 root/extra，oem.bin 能拉、/tftp/boot.scr 拉不到，
        板子一直 T 到超时。这里提前暴露，失败直接中止，不让板子白等。
        """
        import socket as _socket
        import struct as _struct

        bind = str(tftp_cfg.get("bind") or "0.0.0.0")
        host = "127.0.0.1" if bind in ("", "0.0.0.0", "::") else bind
        port = int(tftp_cfg.get("port", 69))

        def fetch(name: str) -> int:
            s = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
            s.settimeout(3.0)
            try:
                req = _struct.pack(">H", 1) + name.encode() + b"\x00octet\x00blksize\x001468\x00"
                s.sendto(req, (host, port))
                pkt, addr = s.recvfrom(4096)
                op = _struct.unpack(">H", pkt[:2])[0]
                if op == 5:
                    msg = pkt[4:].decode("utf-8", "replace").strip("\x00")
                    raise RuntimeError(f"{name}: TFTP 错误 {msg}")
                if op != 6:                       # OACK
                    raise RuntimeError(f"预期 OACK，收到 opcode {op}")
                s.sendto(_struct.pack(">HH", 4, 0), addr)   # ACK OACK
                total = 0
                while True:
                    pkt, addr = s.recvfrom(4096)
                    op, blk = _struct.unpack(">HH", pkt[:4])
                    if op != 3:
                        continue
                    total += len(pkt) - 4
                    s.sendto(_struct.pack(">HH", 4, blk), addr)
                    if len(pkt) - 4 < 1468:
                        return total
            finally:
                s.close()

        try:
            oem_name = str(flow.get("oem_file") or "oem.bin")
            try:
                n = fetch(oem_name)
            except Exception as e:
                raise RuntimeError(f"拉取 {oem_name} 失败: {e}")
            if n != 512:
                raise RuntimeError(f"{oem_name} 大小异常: {n}")
            if is_package:
                # auto_tftp 的 root 就是固件包目录，boot.scr 在根目录；
                # 兼容旧的非 auto 会话目录结构（tftp/boot.scr）。
                n2 = 0
                last_err = None
                for boot_name in ("boot.scr", f"{fw_name}/boot.scr"):
                    try:
                        n2 = fetch(boot_name)
                        if n2 > 0:
                            break
                    except Exception as e:
                        last_err = e
                if n2 <= 0:
                    raise RuntimeError(f"boot.scr 拉取失败: {last_err or '为空'}")
            self._log(flow, f"TFTP 自检通过（{oem_name}" + ("/boot.scr" if is_package else "") + "）")
        except Exception as e:
            raise RuntimeError(f"TFTP 自检失败（板子会拉不到文件）: {e}")

    def _touch_claims(self, flow: dict) -> None:
        """续租号池占用，避免 reserve_ttl_seconds 在 TFTP/测试期间把号回收。"""
        claimed = flow.get("claimed") or {}
        sn_ids, mac_ids = claimed.get("sn") or [], claimed.get("mac") or []
        if not sn_ids and not mac_ids:
            return
        con = _db()
        try:
            now = _now()
            for table, ids in (("oem_sn_pool", sn_ids), ("oem_mac_pool", mac_ids)):
                if not ids:
                    continue
                marks = ",".join("?" for _ in ids)
                con.execute(
                    f"UPDATE {table} SET reserved_at=? "
                    f"WHERE status='reserved' AND id IN ({marks})",
                    [now] + ids)
            con.commit()
        except Exception:
            pass
        finally:
            con.close()

    def _commit_claims(self, flow: dict, ok: bool) -> None:
        """流程结束：成功把号置 used，失败释放回 unused。"""
        claimed = flow.get("claimed") or {}
        sn_ids, mac_ids = claimed.get("sn") or [], claimed.get("mac") or []
        if not sn_ids and not mac_ids:
            return
        from ..oem_service import get_oem_service
        svc = get_oem_service()
        try:
            if ok:
                con = _db()
                try:
                    now = _now()
                    for table, ids in (("oem_sn_pool", sn_ids), ("oem_mac_pool", mac_ids)):
                        if not ids:
                            continue
                        marks = ",".join("?" for _ in ids)
                        con.execute(
                            f"UPDATE {table} SET status='used', used_at=?, reserve_token=NULL, "
                            f"reserved_at=NULL, test_id=?, device_ip=? WHERE id IN ({marks})",
                            [now, flow.get("test_id", ""), flow["params"].get("device_ip", "")] + ids)
                    con.commit()
                finally:
                    con.close()
                self._log(flow, "号池已标记为已使用")
            elif flow["params"].get("loop_cycle") and flow.get("status") == "failed":
                # 工位循环任务测试失败：号改为 retry 并绑定本工位，
                # 不受 reserved TTL 回收影响，恢复后继续重测这一颗。
                con = _db()
                try:
                    now = _now()
                    for table, ids in (("oem_sn_pool", sn_ids), ("oem_mac_pool", mac_ids)):
                        if not ids:
                            continue
                        marks = ",".join("?" for _ in ids)
                        con.execute(
                            f"UPDATE {table} SET status='retry', reserve_token=NULL, "
                            f"reserved_at=NULL, test_id=?, device_ip=? WHERE id IN ({marks})",
                            [flow.get("test_id", ""), flow["params"].get("device_ip", "")] + ids)
                    con.commit()
                finally:
                    con.close()
                self._log(flow, "测试失败，号标记 retry 并保留在本工位等待重测")
            else:
                if sn_ids:
                    svc.release("sn", sn_ids)
                if mac_ids:
                    svc.release("mac", mac_ids)
                self._log(flow, "号池占用已释放")
        except Exception as e:
            self._log(flow, f"号池状态更新失败（需人工核对）: {e}")
        flow["claimed"] = {"sn": [], "mac": []}

    def _detect_ports(self, flow: dict, ub: dict, soc: str, mcu: str, baud: int) -> tuple:
        """探测哪个串口有 u-boot 提示符。

        USB 转串口重新插拔后 ttyUSB0/1 的顺序会变，配置写死很容易读错口
        （表现为一直等提示符、日志里却是 MCU 的 [INF] 输出）。这里两个口各试一次，
        谁有提示符就用谁，并同步交换 MCU 口。
        """
        probe = float(ub.get("probe_timeout", 15))
        banner = r"U-Boot\s+\d{4}\.\d+"
        for port in [p for p in (soc, mcu) if p]:
            drv = UbootDriver(port, baud)
            try:
                drv.open()
                # 主动问一句 version：只有真 u-boot 会回 "U-Boot 2021.10-..."
                # （Linux 根 shell 的 sophon# 提示符与 u-boot 相同，不能只靠提示符判断）
                drv.send("version")
                ok, _ = drv.wait_for(banner, probe, poke_every=2,
                                     should_stop=lambda: self._should_stop(flow))
            except Exception as e:
                self._log(flow, f"串口探测 {port} 失败: {e}")
                ok = False
            finally:
                try:
                    drv.close()
                except Exception:
                    pass
            if ok:
                if port != soc:
                    self._log(flow, f"u-boot 在 {port}（配置 soc={soc}），本次自动切换")
                    return port, soc
                self._log(flow, f"u-boot 在 {port}（与配置一致）")
                return soc, mcu
        self._log(flow, "两个串口都没有回 u-boot 版本（检查板子是否停在 u-boot / 串口接线）")
        return soc, mcu

    @staticmethod
    def _mac_colon(mac: str) -> str:
        h = re.sub(r"[^0-9a-fA-F]", "", mac or "").lower()
        return ":".join(h[i:i + 2] for i in range(0, 12, 2)) if len(h) == 12 else ""

    def _discover_ip_by_mac(self, mac: str) -> str:
        """扫描两个网段，按 ARP 表里 MAC 反查板子当前 IP（DHCP/换网口都能兜住）。"""
        want = self._mac_colon(mac)
        if not want:
            return ""
        try:
            import subprocess as _sp
            _sp.run(["bash", "-c",
                     "for net in 10.80.40 192.168.150; do "
                     "seq 1 254 | xargs -P 128 -I{} ping -c1 -W1 $net.{} >/dev/null 2>&1; done"],
                    capture_output=True, timeout=45)
            out = _sp.run(["ip", "neigh"], capture_output=True, text=True, timeout=5).stdout
        except Exception:
            return ""
        for line in out.splitlines():
            if f"lladdr {want}" in line.lower():
                m = re.match(r"^(\d+\.\d+\.\d+\.\d+)", line)
                if m:
                    return m.group(1)
        return ""

    def _unpin_arp(self, flow: dict) -> None:
        """撤销 _pin_arp 写的永久邻居项。"""
        pinned = flow.get("_pinned_arp") or {}
        ip = pinned.get("ip")
        if not ip:
            return
        try:
            import subprocess as _sp
            dev = pinned.get("dev", "eth1")
            _sp.run(["ip", "neigh", "del", ip, "dev", dev],
                    capture_output=True, text=True, timeout=5)
            _sp.run(["ip", "neigh", "flush", ip, "dev", dev],
                    capture_output=True, text=True, timeout=5)
            self._log(flow, f"已撤销 u-boot 阶段的静态 ARP: {ip} ({dev})")
        except Exception as e:
            self._log(flow, f"撤销静态 ARP 失败（忽略）: {e}")
        finally:
            flow["_pinned_arp"] = {}

    def _pin_arp(self, flow: dict, drv, ub: dict) -> None:
        """把板子的 IP→MAC 固定成静态 ARP。

        现场踩过：eth1 网段里有设备做 proxy ARP，盒子的邻居表把板子 IP 解析成别人的 MAC，
        TFTP 回包全发给那台设备，板子一直 T。这里从 u-boot 读 ethaddr 后写静态邻居项。
        """
        import re as _re
        import subprocess as _sp
        ip = (flow["params"].get("uboot_ip") or flow["params"].get("device_ip") or "").strip()
        if not ip:
            return
        try:
            # ethact=290e0000 对应 eth1addr；290d0000 对应 ethaddr
            ethact = (flow["params"].get("ethact") or "").lower()
            env_key = "eth1addr" if "290e" in ethact else "ethaddr"
            drv.send(f"printenv {env_key}")
            ok, text = drv.wait_for(rf"{env_key}=([0-9a-fA-F:]{{17}})", 4,
                                    should_stop=lambda: self._should_stop(flow))
            m = _re.search(rf"{env_key}=([0-9a-fA-F:]{{17}})", text or "")
            if not ok or not m:
                drv.send("printenv ethaddr")
                ok, text = drv.wait_for(r"ethaddr=([0-9a-fA-F:]{17})", 4,
                                        should_stop=lambda: self._should_stop(flow))
                m = _re.search(r"ethaddr=([0-9a-fA-F:]{17})", text or "")
            if not ok or not m:
                self._log(flow, "未读到 u-boot MAC，跳过静态 ARP")
                return
            mac = m.group(1).lower()
            route = _sp.run(["ip", "route", "get", ip], capture_output=True, text=True, timeout=5).stdout
            dev_m = _re.search(r"\bdev\s+(\S+)", route)
            dev = dev_m.group(1) if dev_m else "eth1"
            r = _sp.run(["ip", "neigh", "replace", ip, "lladdr", mac, "dev", dev, "nud", "permanent"],
                        capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                flow["_pinned_arp"] = {"ip": ip, "dev": dev}
                self._log(flow, f"已固定静态 ARP: {ip} -> {mac} ({dev})，避免 proxy ARP 抢包")
            else:
                self._log(flow, f"写静态 ARP 失败（忽略）: {r.stderr.strip()}")
        except Exception as e:
            self._log(flow, f"固定静态 ARP 异常（忽略）: {e}")

    def _uboot(self, flow: dict, cfg: dict) -> bool:
        self._step(flow, "uboot")
        ub = cfg.get("uboot", {})
        if ub.get("auto_tftp"):
            # auto TFTP：板子在 Linux 下拿到新 OEM 后必须重启，才能让 U-Boot 走
            # auto-TFTP 分支。上一轮成功刷机后 U-Boot 会置 ATFT 标记，届时整段
            # 自动升级会被跳过（第二轮再也不刷机/不烧 OEM），所以这里先清标记。
            self._step(flow, "waiting_flash", detail="清 ATFT，等待重启刷机")
            atft = self._clear_autotftp_marker(flow)
            flow["atft_clear"] = atft
            detail = ("ATFT 已清除，请重启板子开始刷机" if atft.get("ok")
                      else f"ATFT 未清除（{atft.get('error') or '板子未上电'}），请上电后重启刷机")
            self._log(flow, detail)
            self._step_done(flow, ok=True, detail=detail)
            return True
        params = flow["params"]
        ser_cfg = cfg.get("serial", {})
        baud = int(ser_cfg.get("baudrate", 115200))
        soc_port, mcu_port = self._detect_ports(
            flow, ub, ser_cfg.get("soc", "/dev/ttyUSB0"), ser_cfg.get("mcu", "/dev/ttyUSB1"), baud)
        flow["serial"] = {"soc": soc_port, "mcu": mcu_port}
        log_path = _log_root() / f"{flow['flow_id']}.log"
        drv = UbootDriver(soc_port, baud,
                          log_path=log_path, on_log=lambda t: flow["logs"].append(t))
        try:
            drv.open()
            self._log(flow, f"等待 u-boot 提示符（{ub.get('prompt_regex')}）…")
            ok, _ = drv.wait_for(ub.get("prompt_regex", "=>"),
                                 float(ub.get("prompt_timeout", 300)), poke_every=3,
                                 should_stop=lambda: self._should_stop(flow))
            if not ok:
                if self._should_stop(flow):
                    raise UbootError("已中止")
                raise UbootError("未检测到 u-boot 提示符")
            # 校验控制台身份：提示符 sophon# 在 Linux 里也一样，必须再确认是 u-boot，
            # 否则后续 setenv/mmc 会发到 Linux shell 上
            drv.send("version")
            is_uboot, _ = drv.wait_for(r"U-Boot\s+\d{4}\.\d+", 8,
                                       should_stop=lambda: self._should_stop(flow))
            if not is_uboot:
                raise UbootError("串口有提示符但未返回 u-boot 版本（可能是 Linux 控制台），"
                                 "已中止，未发送任何烧录指令")
            self._log(flow, "已确认 u-boot 控制台")
            self._pin_arp(flow, drv, ub)

            variables = {
                "device_ip": params.get("uboot_ip") or params.get("device_ip", ""),
                "server_ip": params.get("server_ip", ""),
                "firmware_file": flow["firmware"]["name"],
                # tftp 包目录名：u-boot 侧用 /$ota_path/boot.scr 拉升级脚本
                "ota_path": flow["firmware"]["name"] if flow["firmware"].get("kind") == "package" else "",
                "oem_file": flow.get("oem_file") or "oem.bin",
                "oem_size": "0x200",
                "tftp_blocksize": str(cfg.get("tftp", {}).get("blocksize", 1468)),
                "ethact": params.get("ethact") or cfg.get("uboot", {}).get("ethact") or "ethernet@290e0000",
                "tftp_windowsize": str(cfg.get("tftp", {}).get("windowsize", 16)),
                "firmware_md5": flow["md5"].get("firmware", ""),
                "oem_md5": flow["md5"].get("oem", ""),
                "sn": flow["params"].get("sn0", ""),
                "mac": flow["params"].get("mac0", ""),
            }
            # 串口路径同样要清 ATFT：否则 U-Boot 认为“已刷过”，跳过整段 TFTP。
            try:
                drv.send("cvi_auto_tftp_mark clear")
                cleared, out = drv.wait_for(r"(ATFT|atft|clear|ok|OK|0x\w+)", 5,
                                           should_stop=lambda: self._should_stop(flow))
                flow["atft_clear"] = {"ok": bool(cleared), "by": "uboot",
                                      "output": (out or "")[:120]}
                self._log(flow, f"U-Boot ATFT 清除: {out or '无回显'}")
            except Exception as e:
                flow["atft_clear"] = {"ok": False, "by": "uboot", "error": str(e)[:160]}
                self._log(flow, f"U-Boot ATFT 清除失败（继续尝试刷机）: {e}")

            seq = ub.get("command_sequence") or []
            if not seq:
                raise UbootError("尚未配置 u-boot 指令序列（等硬件同事提供后填入配置）")
            seq = adapt_oem_write_sequence(seq, params.get("line") or "SM13")
            if any("cvi_oem_merge" in x for x in seq):
                self._log(flow, "SE13 手动 U-Boot 序列使用 cvi_oem_merge（保留设备内置 SN/MAC）")
            res = drv.run_sequence(seq, variables, ub.get("prompt_regex", "=>"),
                                   float(ub.get("cmd_timeout", 600)),
                                   md5_regex=cfg.get("verify", {}).get("uboot_md5_regex", ""),
                                   expected_md5=flow["md5"].get("firmware", ""),
                                   last_marker=ub.get("expect_marker", "") or "",
                                   should_stop=lambda: self._should_stop(flow),
                                   fatal_regex=cfg.get("verify", {}).get("uboot_fatal_regex", ""),
                                   idle_timeout=float(ub.get("idle_timeout", 180)))
            self._log(flow, f"u-boot 指令执行完成（{len(res)} 条）")
            # OEM 已在 u-boot 写进 boot1，这里落一条绑定记录：
            # 1) OEM 页面/结果页能追溯；2) IDH 自动回填依赖 oem_bindings 判断 SN 属于哪个工单
            self._record_binding(flow, cfg)
            # u-boot 阶段的静态 ARP 到此作废：板子进 Linux 后 eth1 的 MAC 可能不同，
            # 永久表项不清会让盒子一直发往 u-boot 的旧 MAC（实测导致 booting 卡 900s）
            self._unpin_arp(flow)
        except Exception as e:
            self._fail(flow, f"u-boot 阶段失败: {e}")
            return False
        finally:
            drv.close()

        self._step_done(flow)
        return True

    @staticmethod
    def _ssh_up(ip: str) -> bool:
        if not ip:
            return False
        out = FlowManager._ssh_cmd(ip, "echo loop-ready")
        return bool(out) and not out.startswith("[ssh 失败]")

    def _wait_ssh(self, ip: str, up: bool, timeout: float,
                  flow: dict | None = None) -> bool:
        deadline = time.time() + max(1.0, timeout)
        last_touch = time.time()
        while time.time() < deadline:
            if flow and time.time() - last_touch >= 60:
                self._touch_claims(flow)
                last_touch = time.time()
            if self._ssh_up(ip) == up:
                return True
            time.sleep(5)
        return False

    @staticmethod
    def _norm_mac(v: str) -> str:
        return re.sub(r"[^0-9A-F]", "", str(v or "").upper())

    def _ensure_oem_sn(self, flow: dict, cfg: dict, device_ip: str,
                       boot_timeout: float) -> None:
        """SSH 就绪后校验板上 OEMconfig.ini 的 SN/MAC 与本轮写入一致。

        SE13：只校验 DEVICE_SN。不一致时立即断开本次 SSH，等 20 秒重连再读，
        首次不一致后最多重试 3 次（共 4 次读取）；仍不一致直接让流程 FAIL。
        SM13：保持原行为（最多 4 次，间隔 5 秒）。
        """
        p = flow["params"]
        device_sn = (p.get("sn1") or p.get("sn0") or "").strip()
        is_se13 = str(p.get("line") or "").upper() == "SE13"
        attempts = 4                     # 首次 + 3 次重试
        retry_wait = 20 if is_se13 else 5
        if is_se13:
            # SE13 的 SN/MAC 是设备出厂值，平台只写 DEVICE_SN，只校验它
            expected = [("DEVICE_SN", device_sn)] if device_sn else []
        else:
            expected = [
                ("SN", (p.get("sn0") or "").strip()),
                ("DEVICE_SN", device_sn),
                ("MAC0", self._norm_mac(p.get("mac0"))),
                ("MAC1", self._norm_mac(p.get("mac1"))),
            ]
        expected = [(k, v) for k, v in expected if v]
        if not expected:
            return
        from ..oem_service import get_oem_service
        svc = get_oem_service()

        last_diff: list[str] = []
        for attempt in range(1, attempts + 1):
            if self._should_stop(flow):
                raise RuntimeError("已中止")
            actual = {}
            err = ""
            try:
                # read_device_oem 内部新建并关闭 SSH，相当于断开后重新连接
                oem = svc.read_device_oem(device_ip)
                actual = {
                    "SN": (oem.get("sn0") or "").strip(),
                    "DEVICE_SN": (oem.get("sn1") or "").strip(),
                    "MAC0": self._norm_mac(oem.get("mac0")),
                    "MAC1": self._norm_mac(oem.get("mac1")),
                }
            except Exception as e:
                err = str(e)

            if not err:
                last_diff = [f"{k}: 板上 {actual.get(k) or '-'} != 期望 {v}"
                             for k, v in expected if actual.get(k) != v]
                if not last_diff:
                    self._log(flow, "OEM 检查通过："
                                    f"SN={actual.get('SN')} DEVICE_SN={actual.get('DEVICE_SN')} "
                                    f"MAC0={actual.get('MAC0')} MAC1={actual.get('MAC1')}")
                    return
                self._log(flow, f"OEM 检查不一致（第 {attempt}/{attempts} 次）: " + "；".join(last_diff))
            else:
                last_diff = [f"读取 /factory/OEMconfig.ini 失败: {err}"]
                self._log(flow, f"OEM 读取失败（第 {attempt}/{attempts} 次）: {err}")

            if attempt < attempts:
                # read_device_oem 已经关闭本次连接；等一会再重新 SSH 读取
                self._log(flow, f"OEM 不一致，断开 SSH，{retry_wait} 秒后重新连接再校验 "
                                f"({attempt}/{attempts})")
                time.sleep(retry_wait)

        detail = "；".join(last_diff) or "SN/MAC 不一致"
        raise RuntimeError(f"OEM 检查失败：{detail}")

    def _report_identity(self, flow: dict, device_ip: str) -> None:
        """SSH 就绪后读取设备 OEM，把 SN/MAC0/MAC1 回传工单平台。

        复用 idh_service.sync_device_identity：内部调用设备
        /usr/sbin/read_oem.sh 读取 /factory/OEMconfig.ini，再按
        POST /public/test/{test_code}/identity 上传。失败进 outbox，
        不影响本轮产测。
        """
        p = flow["params"]
        try:
            from .. import idh_service
            res = idh_service.sync_device_identity(
                device_ip,
                str(p.get("wo_no") or ""),
                str(p.get("test_code") or ""),
                str(p.get("line") or ""),
            )
            if res:
                self._log(flow, "设备身份回传完成："
                                f"updated={res.get('updated')} "
                                f"skipped={res.get('skipped')} "
                                f"wo_no={res.get('wo_no') or '-'}")
                flow["identity"] = res
            else:
                self._log(flow, "设备身份回传跳过（IDH 未启用/无产测码/工单不需要）")
        except Exception as e:
            self._log(flow, f"设备身份回传异常（不影响测试，失败会进 outbox）: {e}")

    def _booting(self, flow: dict, cfg: dict) -> bool:
        self._step(flow, "booting")
        ser_cfg = cfg.get("serial", {})
        boot = cfg.get("boot", {})
        log_path = _log_root() / f"{flow['flow_id']}.log"
        auto_tftp = bool(cfg.get("uboot", {}).get("auto_tftp"))
        # 必须用本流程检测后的映射：自动切换过端口时，配置里的 soc 可能指向 MCU
        serial_map = flow.get("serial") or {}
        soc_port = serial_map.get("soc") or ser_cfg.get("soc", "/dev/ttyUSB0")
        mcu_port = serial_map.get("mcu") or ser_cfg.get("mcu", "/dev/ttyUSB1")
        mcu = None
        try:
            if auto_tftp:
                # 上电自动 TFTP：设备自己从 dnsmasq/外部 TFTP 拉 oem.bin + boot.scr，
                # 这里不再打开串口，只等待设备启动到 SSH 可用。
                self._log(flow, "auto TFTP 模式：等待设备上电、自动 TFTP 升级并启动（SSH）…")
                device_ip = flow["params"].get("device_ip", "")
                # 没有串口时无法判断设备状态：先等 20 秒让操作员断电/上电，
                # 再开始每 5 秒一次的 SSH 探测。
                delay = float(boot.get("ssh_delay_seconds", 20) or 0)
                if delay > 0:
                    self._log(flow, f"等待 {delay:.0f}s 后开始 SSH 探测")
                    end = time.time() + delay
                    while time.time() < end:
                        if self._should_stop(flow):
                            raise RuntimeError("已中止")
                        time.sleep(0.5)
                deadline = time.time() + float(boot.get("timeout", 900))
                ready = False
                last_err = ""
                last_touch = time.time()
                while time.time() < deadline:
                    if self._should_stop(flow):
                        raise RuntimeError("已中止")
                    if time.time() - last_touch >= 60:
                        self._touch_claims(flow)
                        last_touch = time.time()
                    out = self._ssh_cmd(device_ip, "echo boot-ready")
                    if out and not out.startswith("[ssh 失败]"):
                        ready = True
                        break
                    last_err = out
                    time.sleep(5)
                if not ready:
                    raise RuntimeError(f"等待设备自动启动失败（SSH 不可达）: {last_err[:160]}")
                self._log(flow, "设备 SSH 已就绪，OEM 已由自动 TFTP 写入")
                flow["progress"] = {"step": "SSH 已连接，校验 OEM SN",
                                    "current": 0, "total": 0,
                                    "passed": 0, "failed": 0}
                # 设备 SSH 就绪后校验 OEM 写入是否与号池 SN/MAC 一致
                self._ensure_oem_sn(flow, cfg, device_ip,
                                    float(boot.get("timeout", 900)))
                flow["progress"] = {"step": "回传 OEM SN/MAC 到工单平台",
                                    "current": 0, "total": 0,
                                    "passed": 0, "failed": 0}
                # 链接成功后立即读取 OEM 的 SN/MAC0/MAC1 回传工单平台
                self._report_identity(flow, device_ip)
                flow["progress"] = {"step": "OEM 校验通过，准备接口测试",
                                    "current": 0, "total": 0,
                                    "passed": 0, "failed": 0}
                # 串口模式下由 _uboot 写绑定；auto 模式在设备启动后补写
                self._record_binding(flow, cfg)
            else:
                if mcu_port == soc_port:
                    self._log(flow, f"SOC/MCU 指向同一串口 {soc_port}，跳过 MCU 记录")
                else:
                    mcu = McuRecorder(mcu_port, int(ser_cfg.get("baudrate", 115200)),
                                      on_log=lambda t: self._log(flow, t))
                    mcu.start()

                ok, text = wait_ready(soc_port,
                                   int(ser_cfg.get("baudrate", 115200)),
                                   boot.get("ready_regex", "login:"),
                                   float(boot.get("timeout", 300)),
                                   log_path=log_path,
                                   on_log=lambda t: self._log(flow, t),
                                   should_stop=lambda: self._should_stop(flow),
                                   fatal_regex=boot.get("fatal_regex", ""),
                                   idle_timeout=float(boot.get("idle_timeout", 120)))
                if not ok:
                    # 把设备自己报的错带出来（FIT 配置缺失/panic/看门狗复位），
                    # 不要统一报「超时」，否则分不清是刷坏了还是没启动
                    tail = (text or "")[-300:].replace("\n", " ")
                    raise RuntimeError(f"等待系统启动失败: {tail}")
                self._log(flow, "串口检测到系统已启动")

            # 板子每次烧录的 MAC 可能变化（换模块/换号），盒子 ARP 里可能还留着旧 MAC，
            # 不清会导致 SSH 一直发到不存在的网卡（压测里表现为 900s 连不上）
            try:
                import subprocess as _sp
                import re as _re
                ip = flow["params"].get("device_ip", "")
                if ip:
                    route = _sp.run(["ip", "route", "get", ip], capture_output=True, text=True, timeout=5).stdout
                    m = _re.search(r"\bdev\s+(\S+)", route)
                    if m:
                        dev = m.group(1)
                        _sp.run(["ip", "neigh", "del", ip, "dev", dev],
                                capture_output=True, text=True, timeout=5)
                        _sp.run(["ip", "neigh", "flush", ip, "dev", dev],
                                capture_output=True, text=True, timeout=5)
                        self._log(flow, f"已清理 {ip} 的旧 ARP（{dev}），重新学习板子 MAC")
            except Exception as e:
                self._log(flow, f"清理 ARP 失败（忽略）: {e}")

            # 升级后校验：SSH 读版本（可选，配了才做）。
            # getty 出来时 sshd 未必已就绪，这里在 boot.timeout 内退避重试，
            # 且「连不上」与「版本不符」分开报错，避免偶发误判。
            verify = cfg.get("verify", {})
            cmd, expect = verify.get("post_boot_cmd", ""), verify.get("post_boot_expect", "")
            device_ip = flow["params"].get("device_ip", "")
            if cmd and device_ip:
                out, last_err = "", ""
                # 真正的就绪判据是 SSH 能通，所以在 boot.timeout 内一直退避重试
                deadline = time.time() + float(boot.get("timeout", 300))
                last_disc = 0.0
                while time.time() < deadline:
                    if self._should_stop(flow):
                        raise RuntimeError("已中止")
                    out = self._ssh_cmd(device_ip, cmd)
                    if out and not out.startswith("[ssh 失败]"):
                        break
                    last_err = out
                    # 配置 IP 连不上：按 OEM MAC 扫网段找板子实际 IP（DHCP/网口变化）
                    if time.time() - last_disc > 45:
                        last_disc = time.time()
                        found = self._discover_ip_by_mac(flow["params"].get("mac0", ""))
                        if found and found != device_ip:
                            self._log(flow, f"SSH {device_ip} 不通，按 MAC {flow['params'].get('mac0')} "
                                            f"找到板子新地址 {found}，后续改用该地址")
                            device_ip = found
                            flow["params"]["device_ip"] = found
                            continue
                    time.sleep(5)
                self._log(flow, f"{cmd} -> {out[:200]}")
                if not out or out.startswith("[ssh 失败]"):
                    raise RuntimeError(f"升级后校验失败：无法 SSH 登录设备（{last_err[:120]}）")
                if expect and expect not in out:
                    raise RuntimeError(f"升级后校验失败：{cmd} 输出不含 {expect}")

            # 手动 u-boot 模式此前只在 auto TFTP 分支校验 OEM；这里补上，
            # 避免串口烧录后 OEM 与号池不一致仍继续测试/回填。
            if not auto_tftp:
                device_ip = flow["params"].get("device_ip", "")
                self._ensure_oem_sn(flow, cfg, device_ip,
                                    float(boot.get("timeout", 300)))
                self._report_identity(flow, device_ip)
        except Exception as e:
            self._fail(flow, f"启动检测失败: {e}")
            return False
        finally:
            if mcu:
                mcu.stop()

        detail = "auto TFTP" if auto_tftp else f"SOC={soc_port}，MCU 输出 {len(mcu.lines) if mcu else 0} 行"
        self._step_done(flow, detail=detail)
        return True

    def _start_dut_heartbeat(self, flow: dict, cfg: dict) -> None:
        """测试开始后在 DUT 启动心跳 agent（nohup/setsid，SSH 断开不退出）。

        失败不阻断测试：记录日志，调用方（station_loop）回退 TCP 22 快速探测。
        """
        p = flow["params"]
        ip = str(p.get("device_ip") or "")
        test_id = str(flow.get("test_id") or "")
        if not ip or not test_id:
            return
        try:
            from .dut_heartbeat import heartbeat_config, start_agent_on_dut
            hb = heartbeat_config(cfg)
            if not hb.get("enabled"):
                return
            res = start_agent_on_dut(
                lambda cmd: self._ssh_cmd(ip, cmd),
                str(p.get("line") or "SM13"), test_id,
                task_id=str(p.get("station_id") or ""),
                device_sn=str(p.get("sn1") or p.get("sn0") or ""),
                cfg=cfg)
            if res.get("ok"):
                flow["heartbeat"] = {"ok": True, "port": res.get("port")}
                self._log(flow, f"DUT 心跳 agent 已启动（UDP {res.get('port')}）")
            else:
                flow["heartbeat"] = {"ok": False, "error": res.get("error")}
                self._log(flow, f"DUT 心跳 agent 启动失败（回退 TCP 探测）: {res.get('error')}")
        except Exception as e:
            flow["heartbeat"] = {"ok": False, "error": str(e)[:160]}
            self._log(flow, f"DUT 心跳 agent 启动异常（回退 TCP 探测）: {e}")

    def _stop_dut_heartbeat(self, flow: dict) -> None:
        ip = str((flow.get("params") or {}).get("device_ip") or "")
        if not ip:
            return
        try:
            from .dut_heartbeat import stop_agent_on_dut
            stop_agent_on_dut(lambda cmd: self._ssh_cmd(ip, cmd))
        except Exception:
            pass

    def _testing(self, flow: dict, cfg: dict) -> bool:
        self._step(flow, "testing")
        params = flow["params"]
        test_type = params.get("test_type") or cfg.get("test", {}).get("test_type", "")
        device_ip = params.get("device_ip", "")
        seen_steps: set = set()
        final = {}
        try:
            # 固件包内的 fw_version.json 随测试参数下发，接口测试按包内 manifest 精确比对
            _manifest = str(params.get("fw_manifest") or "").strip()
            if not _manifest:
                _fw_raw = str((flow.get("firmware") or {}).get("path") or "").strip()
                if _fw_raw:
                    _fw_path = Path(_fw_raw)
                    _cand = (_fw_path / "fw_version.json"
                             if _fw_path.is_dir() else
                             _fw_path.parent / "fw_version.json")
                    if _cand.is_file():
                        _manifest = str(_cand)
            _test_params = {"profile": params.get("profile", ""),
                            "flow_id": flow.get("flow_id", ""), "source": "production",
                            "test_options": params.get("test_options") or {},
                            "wo_no": params.get("wo_no", ""),
                            "test_code": params.get("test_code", ""),
                            "serial_number": (params.get("sn1")
                                              or params.get("sn0") or "")}
            # 工位循环无人值守：把任务勾选项展开成完整 {case: bool}，并强制
            # 关闭人工确认项，避免 profile 把未选中的用例重新打开/卡在交互。
            if params.get("loop_cycle"):
                try:
                    from ..interface_loop import expand_test_options, filter_manual_options
                    _test_params["test_options"] = filter_manual_options(
                        expand_test_options(test_type, _test_params["test_options"]))
                except Exception as e:
                    self._log(flow, f"展开测试项失败（沿用原 test_options）: {e}")
            if _manifest:
                _test_params["fw_manifest"] = _manifest
            with httpx.Client(timeout=30) as client:
                r = client.post(f"{API_BASE}/tests", json={
                    "test_type": test_type,
                    "product_model": params.get("product", ""),
                    "device_ip": device_ip,
                    "params": _test_params,
                })
                r.raise_for_status()
                test_id = r.json()["test_id"]
                flow["test_id"] = test_id
                flow["progress"] = {"step": "准备接口测试", "current": 0,
                                    "total": 0, "passed": 0, "failed": 0}
                self._log(flow, f"已创建接口测试 {test_id}")
                r = client.post(f"{API_BASE}/tests/{test_id}/start")
                if r.status_code != 200:
                    raise RuntimeError(f"启动接口测试失败 HTTP {r.status_code}: {r.text[:300]}")
                # 接口测试已启动：在 DUT 启动心跳 agent（PASS 后继续发，随断电消失）
                self._start_dut_heartbeat(flow, cfg)

                deadline = time.time() + float(params.get("test_timeout", 3600))
                status = "running"
                final = {}
                last_touch = time.time()
                timed_out = False
                while time.time() < deadline:
                    if self._should_stop(flow):
                        try:
                            client.post(f"{API_BASE}/tests/{test_id}/stop",
                                        params={"reason": "aborted"}, timeout=10)
                        except Exception as e:
                            self._log(flow, f"停止接口测试失败（忽略）: {e}")
                        # 生产流程任务在 test_manager 里会跳过自动回填，
                        # 这里必须自己补一次，否则 stopped 结果不会进 IDH。
                        if not final:
                            final = {"steps": [], "total_steps": 0,
                                     "passed": 0, "failed": 0}
                        final["status"] = "stopped"
                        final["stop_reason"] = "aborted"
                        final["error"] = "接口测试已中止"
                        self._fill_idh(flow, final, passed=False)
                        raise RuntimeError("已中止")
                    time.sleep(2)
                    if time.time() - last_touch >= 60:
                        self._touch_claims(flow)
                        last_touch = time.time()
                    r = client.get(f"{API_BASE}/tests/{test_id}")
                    r.raise_for_status()
                    final = r.json()
                    status = final.get("status", "")
                    # 运行中也要带上「进行中/待执行」的步骤，flow 进度才能显示
                    # 每个测试项进展（all_steps 缺失时退回已完成 steps）
                    steps = (final.get("all_steps")
                             if final.get("all_steps") else (final.get("steps") or []))
                    passed = sum(1 for s in steps if s.get("result") == "pass")
                    failed = sum(1 for s in steps if s.get("result") == "fail")
                    prog = {
                        "current": int(final.get("current_step") or 0),
                        "total": int(final.get("total_steps") or 0),
                        "step": (final.get("current_step_label")
                                 or final.get("current_step_name") or ""),
                        "passed": passed,
                        "failed": failed,
                        "steps": steps,
                    }
                    for s in steps:
                        idx = s.get("step_index")
                        key = idx if idx is not None else s.get("step_name")
                        if key in seen_steps:
                            continue
                        res = s.get("result")
                        if res in (None, "", "running", "pending"):
                            # 进行中/待执行项先不记日志，等落结果后再记一次
                            continue
                        seen_steps.add(key)
                        label = s.get("step_label") or s.get("step_name") or "case"
                        msg = s.get("message") or ""
                        self._log(flow, f"测试用例 [{label}] {res}: {msg}")
                        prog["last_step"] = label
                        prog["last_result"] = res
                        prog["last_message"] = msg
                    flow["progress"] = prog
                    if status in ("completed", "failed", "stopped"):
                        break
                else:
                    timed_out = True
                if timed_out and status not in ("completed", "failed", "stopped"):
                    # 等待接口测试超时：主动 stop 并标记 timeout，随后补日志/回填。
                    try:
                        client.post(f"{API_BASE}/tests/{test_id}/stop",
                                    params={"reason": "timeout"}, timeout=10)
                    except Exception as e:
                        self._log(flow, f"超时停止接口测试失败（忽略）: {e}")
                    status = "stopped"
                    final["status"] = "stopped"
                    final["stop_reason"] = "timeout"
                    final["error"] = "接口测试超时"
                failed_cases = [
                    f"{s.get('step_label') or s.get('step_name')}"
                    f"({s.get('step_name')}): {s.get('message') or '失败'}"
                    for s in (final.get("steps") or [])
                    if s.get("result") == "fail"
                ]
                detail = "\n".join(failed_cases)
                # 启动失败/执行器异常可能没有失败步骤：回退到 TestInfo.error，
                # 否则 flow 只剩 status=failed，IDH 拿不到原因。
                if not detail and status != "completed":
                    detail = str(final.get("error")
                                 or final.get("error_message") or "").strip()
                self._log(flow, f"接口测试结束: {status}"
                                f"{'；失败 case: ' + detail if detail else ''}")
                if status != "completed" or failed_cases:
                    prog = flow.get("progress") or {}
                    if detail:
                        prog["error"] = detail
                    flow["progress"] = prog
                    self._fill_idh(flow, final, passed=False)
                    raise RuntimeError(detail or f"接口测试未通过（{status}）")
                self._fill_idh(flow, final, passed=True)
        except Exception as e:
            # 创建测试后若 HTTP/轮询异常退出，正常分支的 _fill_idh 不会执行；
            # 这里补一次，避免 source=production 被 test_manager 跳过自动回填后
            # IDH 里完全没有这台设备的结果。
            if flow.get("test_id") and not flow.get("_idh_filled"):
                _final = dict(final or {})
                # 人工中止导致的异常仍是 stopped；只有真实异常才记 failed
                _abort = flow.get("abort")
                _final["status"] = (
                    "stopped" if _abort is not None and _abort.is_set()
                    else "failed")
                _final["error"] = str(_final.get("error") or _final.get(
                    "error_message") or e)
                try:
                    self._fill_idh(flow, _final, passed=False)
                except Exception as _fe:
                    self._log(flow, f"异常补回填 IDH 失败（忽略）: {_fe}")
            self._fail(flow, f"接口测试失败: {e}")
            return False

        self._step_done(flow, detail=f"test_id={flow['test_id']}")
        return True

    def _record_binding(self, flow: dict, cfg: dict) -> None:
        """u-boot 烧完 OEM 后写一条 oem_bindings（OEM 页面可追溯，IDH 回填靠它认工单）。"""
        if flow.get("binding_recorded"):
            return
        claimed = flow.get("claimed") or {}
        sn_ids, mac_ids = claimed.get("sn") or [], claimed.get("mac") or []
        # SE13 没有 MAC 号，只按 SN 记录绑定
        if not sn_ids:
            return
        params = flow["params"]
        con = _db()
        try:
            sn = con.execute("SELECT * FROM oem_sn_pool WHERE id=?", (sn_ids[0],)).fetchone()
            mac = (con.execute("SELECT * FROM oem_mac_pool WHERE id=?",
                               (mac_ids[0],)).fetchone() if mac_ids else None)
            if not sn:
                return
            batch = sn["batch"] or ""
            con.execute(
                "INSERT INTO oem_bindings(line,sn0,sn1,mac0,mac1,product_type,module_type,dts_type,"
                "hw_version,product,chip,vender,test_id,device_ip,operator,burned_at,result,message,batch) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (params.get("line") or "SM13", sn["sn0"], sn["sn1"],
                 (mac["mac0"] if mac else ""), (mac["mac1"] if mac else ""),
                 params.get("product_type", ""), params.get("module_type", ""),
                 params.get("dts_type", ""), params.get("hw_version", "V1.0"),
                 params.get("product", ""), params.get("chip", ""), "SOPHGO",
                 "", params.get("device_ip", ""), "production", _now(), "pass",
                 "u-boot OEM 烧录", batch))
            con.commit()
            flow["binding_recorded"] = True
            flow["batch"] = batch
            self._log(flow, f"已记录 OEM 绑定 SN={sn['sn0']}"
                            + (f" MAC={mac['mac0']}" if mac else "")
                            + f" batch={batch or '-'}")
        except Exception as e:
            self._log(flow, f"记录 OEM 绑定失败（不影响烧录）: {e}")
        finally:
            con.close()

    def _fill_idh(self, flow: dict, final: dict, passed: bool) -> None:
        """接口测试结束后回填 IDH（仅 IDH- 批次；断网由 idh_service 自动入队补传）。

        同一 flow 只回填一次：测试内异常/中止路径可能重复调用，靠标志去重，
        避免 IDH 历史里出现两条同 test_id 的结果。
        """
        if flow.get("_idh_filled"):
            return
        flow["_idh_filled"] = True
        try:
            batch = flow.get("batch") or ""
            sn = (flow["params"].get("sn0") or "").strip()
            if not sn or not batch.startswith("IDH-"):
                return
            from .. import idh_service
            # 设备身份（SN/MAC）回传：SE13/Device SN-only 工单在测试结束后补传
            try:
                idh_service.sync_device_identity(
                    str(flow["params"].get("device_ip") or ""),
                    str(flow["params"].get("wo_no") or ""),
                    str(flow["params"].get("test_code") or ""),
                    str(flow["params"].get("product") or flow["params"].get("line") or ""))
            except Exception as _e:
                self._log(flow, f"IDH 身份回传异常（忽略）: {_e}")
            fail_items = []
            if not passed:
                for s in final.get("steps") or []:
                    if s.get("result") != "fail":
                        continue
                    label = s.get("step_label") or s.get("step_name") or ""
                    msg = s.get("message") or ""
                    text = idh_service.format_fail_item(label, msg)
                    if text:
                        fail_items.append(text)
                if not fail_items:
                    err = str(final.get("error")
                              or final.get("error_message") or "").strip()
                    if err:
                        fail_items.append(err)
            final_status = str(final.get("status") or "").strip()
            if passed:
                record_status = "completed"
            elif final_status in ("stopped", "failed"):
                # 保留 stopped：IDH 需要区分「人工中止/超时」与「测试判失败」
                record_status = final_status
            else:
                record_status = "failed"
            task = {
                "status": record_status,
                "serial_number": sn,
                "test_id": flow.get("test_id", ""),
                "test_type": "interface",
                "fail_items": fail_items,
                "product_model": (flow["params"].get("product")
                                  or flow["params"].get("product_type") or "SM13"),
                "total_steps": final.get("total_steps", 0),
                "passed": final.get("passed", 0),
                "failed": final.get("failed", 0),
                "skipped": final.get("skipped", 0),
                "skipped_items": final.get("skipped_items") or [],
                "duration_seconds": final.get("duration_seconds", 0),
                "error": str(final.get("error")
                             or final.get("error_message") or ""),
                "error_message": str(final.get("error_message")
                                     or final.get("error") or ""),
                "stop_reason": str(final.get("stop_reason") or ""),
                "finished_at": final.get("finished_at"),
                "wo_no": flow["params"].get("wo_no", ""),
                "test_code": flow["params"].get("test_code", ""),
            }
            res = idh_service.auto_fill_on_complete(task)
            if res:
                self._log(flow, f"IDH 已回填（{batch}）: {res}")
            else:
                self._log(flow, f"IDH 未回填（未启用/非工单 SN/已跳过）: {batch}")
        except Exception as e:
            self._log(flow, f"IDH 回填异常（已忽略，可人工补传）: {e}")

    def _restore_dts(self, flow: dict, cfg: dict) -> bool:
        """测试通过后把 DTS_TYPE 切回设备正式 DTS。

        产测使用设备的 dts，出货前确认已切回正式 dts，
        否则设备下次启动仍按产测 dts 走。目标值优先取页面传参，其次取 oem_rules。
        """
        self._step(flow, "restore_dts")
        params = flow["params"]
        target = (params.get("restore_dts") or "").strip()
        if not target:
            from ..oem_service import get_oem_service
            rules = get_oem_service().rules()
            line = params.get("line") or "SM13"
            target = ((rules.get("production_restore_dts") or {}).get(line) or "").strip()
        if not target:
            self._log(flow, "未配置恢复 DTS，跳过")
            self._step_done(flow, detail="未配置")
            return True
        if target == (params.get("dts_type") or "").strip():
            self._log(flow, f"正式 DTS 与产测 DTS 相同（{target}），无需切换")
            self._step_done(flow, detail="无需切换")
            return True

        device_ip = params.get("device_ip", "")
        try:
            from ..oem_service import get_oem_service
            from ...engine.ssh_client import SSHClient
            svc = get_oem_service()
            ssh = SSHClient()
            if not ssh.connect(device_ip, user="linaro", password="linaro", timeout=10):
                raise RuntimeError(f"SSH 连接 {device_ip} 失败")
            try:
                line = params.get("line") or "SM13"
                script = svc._ensure_burn_script(ssh, line)
                r = svc._burn_field(ssh, script, "DTS_TYPE", target)
                if not r["ok"]:
                    r = svc._burn_field(ssh, script, "DTS_TYPE", target)   # 偶发读回抖动，重试一次
            finally:
                ssh.close()
            self._log(flow, f"DTS_TYPE 已切回 {target}: {'成功' if r['ok'] else '失败'}")
            if not r["ok"]:
                raise RuntimeError(f"切回 DTS 失败: {r['tail'][-200:]}")
        except Exception as e:
            self._fail(flow, f"恢复 DTS 失败: {e}")
            return False

        self._step_done(flow, detail=f"DTS_TYPE={target}")
        return True

    # -- 工具 -----------------------------------------------------------
    @staticmethod
    def _pool_row(kind: str, row_id) -> dict | None:
        if not row_id:
            return None
        table = "oem_sn_pool" if kind == "sn" else "oem_mac_pool"
        con = _db()
        try:
            row = con.execute(f"SELECT * FROM {table} WHERE id=?", (int(row_id),)).fetchone()
            return dict(row) if row else None
        finally:
            con.close()

    @staticmethod
    def _ssh_cmd(ip: str, cmd: str) -> str:
        try:
            from ...engine.ssh_client import SSHClient
            ssh = SSHClient()
            if not ssh.connect(ip, user="linaro", password="linaro", timeout=10):
                return ""
            try:
                out, err, _ = ssh.exec_cmd(cmd, timeout=30, sudo=True, sudo_password="linaro")
                return (out or "") + (err or "")
            finally:
                ssh.close()
        except Exception as e:
            return f"[ssh 失败] {e}"

    def _persist(self, flow: dict) -> None:
        try:
            con = _db()
            try:
                p = flow["params"]
                con.execute(
                    "INSERT OR REPLACE INTO production_runs "
                    "(id,line,test_type,profile,sn0,sn1,mac0,mac1,device_ip,firmware,"
                    " firmware_md5,status,step,error,test_id,log_path,started_at,finished_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (flow["flow_id"], p.get("line", ""), p.get("test_type", ""), p.get("profile", ""),
                     p.get("sn0", ""), p.get("sn1", ""), p.get("mac0", ""), p.get("mac1", ""),
                     p.get("device_ip", ""), flow.get("firmware", {}).get("name", ""),
                     flow.get("md5", {}).get("firmware", ""), flow["status"], flow["step"],
                     flow["error"], flow["test_id"], str(_log_root() / f"{flow['flow_id']}.log"),
                     flow["started_at"], flow["finished_at"]))
                con.commit()
            finally:
                con.close()
        except Exception as e:
            logger.warning(f"写 production_runs 失败（忽略）: {e}")


_manager: FlowManager | None = None


def get_flow_manager() -> FlowManager:
    global _manager
    if _manager is None:
        _manager = FlowManager()
    return _manager
