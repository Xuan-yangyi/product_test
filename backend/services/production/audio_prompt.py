"""产测结果语音提示（工位号 + 成功/失败 + 失败项）。

- 成功：`stNN_ok.wav`（"工位N，测试成功"）
- 失败：`stNN_prefix.wav` + `item_<key>.wav` 拼接（"工位N，USB测试失败"）；
  拿不到失败项时退回 `stNN_fail.wav` / `fail.wav`
- 后台单线程队列顺序播放，避免多工位同时结束声音叠在一起；
- 播放失败只记日志，绝不影响测试流程；
- 配置在 `production_config.json` 的 `audio` 段：
    "audio": {"enabled": true, "dir": "data/audio",
              "devices": ["plughw:1,0", "plughw:2,0"]}
"""
from __future__ import annotations

import logging
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

from ...config import Config

logger = logging.getLogger(__name__)

_queue: "queue.Queue[tuple[bool, str, str]]" = queue.Queue(maxsize=32)
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()
_mixer_ready = False

# 测试用例 section/step 名 -> 语音关键词
_STEP_TO_ITEM = {
    "usb_check": "usb", "pcie_loopback_check": "pcie", "pcie_check": "pcie",
    "eth_check": "eth", "network_check": "eth", "emmc_check": "emmc",
    "sdcard_check": "sdcard", "audio_check": "audio",
    "audio_digital_loopback_check": "audio_digital", "uart_loopback_check": "uart",
    "usb1_uart0_loopback_check": "usb1_uart0",
    "usb0_rtc_uart_loopback_check": "usb0_rtc_uart",
    "i2c_pmbus_check": "i2c_pmbus", "i2c_rtc_check": "i2c_rtc",
    "can_loopback_check": "can", "fan_tach_check": "fan",
    "hdmi_check": "hdmi", "hdmi_camera_check": "hdmi_camera",
    "chip_type_check": "chip", "firmware_version_check": "firmware",
    "ddr_size_check": "ddr", "led_check": "led", "sata_check": "sata",
}
# 中文标签关键字 -> 关键词（注意先后顺序：更具体的放前面）
_LABEL_HINTS = [
    ("USB1", "usb1_uart0"), ("USB0", "usb0_rtc_uart"), ("USB", "usb"),
    ("PCIE", "pcie"), ("PCIe", "pcie"),
    ("音频数字", "audio_digital"), ("音频", "audio"),
    ("网口", "eth"), ("网络", "eth"), ("ETHERNET", "eth"),
    ("eMMC", "emmc"), ("EMMC", "emmc"), ("SD卡", "sdcard"), ("SD", "sdcard"),
    ("串口", "uart"), ("UART", "uart"),
    ("PMBUS", "i2c_pmbus"), ("RTC I2C", "i2c_rtc"), ("I2C", "i2c_rtc"),
    ("CAN", "can"), ("风扇", "fan"), ("FAN", "fan"),
    ("相机", "hdmi_camera"), ("HDMI", "hdmi"),
    ("芯片", "chip"), ("固件", "firmware"), ("DDR", "ddr"),
    ("LED", "led"), ("SATA", "sata"),
]


def _cfg() -> dict:
    # 延迟导入，避免 flow_manager ↔ audio_prompt 循环依赖
    from .flow_manager import load_config
    return (load_config().get("audio") or {})


def _audio_dir(cfg: dict) -> Path:
    d = Path(cfg.get("dir") or "data/audio")
    return d if d.is_absolute() else Config.ATHENA2_ROOT / d


def _station_no(flow: dict) -> str:
    params = flow.get("params") or {}
    v = str(params.get("station_no") or "").strip()
    if v:
        return v
    ip = str(params.get("station_id") or params.get("device_ip") or "")
    last = ip.rsplit(".", 1)[-1]
    return last if last.isdigit() else ""


def _station_num(station_no: str) -> int:
    try:
        return int(str(station_no).lstrip("0") or "0")
    except ValueError:
        return 0


def _fail_items(flow: dict) -> list[str]:
    """从流程进度中提取所有失败项关键词（去重、保持出现顺序）。"""
    prog = flow.get("progress") or {}
    err = str(prog.get("error") or "")
    items: list[str] = []

    def add(key: str) -> None:
        if key and key not in items:
            items.append(key)

    for line in err.splitlines():
        m = re.search(r"\(([A-Za-z0-9_]+)\)", line)
        if m and m.group(1) in _STEP_TO_ITEM:
            add(_STEP_TO_ITEM[m.group(1)])
            continue
        for hint, key in _LABEL_HINTS:
            if hint.lower() in line.lower():
                add(key)
                break

    if not items:
        label = str(prog.get("last_step") or "")
        for hint, key in _LABEL_HINTS:
            if hint.lower() in label.lower():
                add(key)
                break
    if not items and err:
        first = err.splitlines()[0]
        for hint, key in _LABEL_HINTS:
            if hint.lower() in first.lower():
                add(key)
                break
    return items


def _fail_item(flow: dict) -> str:
    """兼容旧调用：返回第一个失败项关键词。"""
    items = _fail_items(flow)
    return items[0] if items else ""


def _file(d: Path, name: str) -> Path | None:
    p = d / name
    return p if p.is_file() else None


def _pick_files(cfg: dict, ok: bool, station_no: str, item: str) -> list[Path]:
    """返回要播放的 WAV 列表（失败项由 工位前缀 + 失败项 拼接）。

    item 支持逗号分隔多个失败项，按顺序拼接为一个提示。
    """
    d = _audio_dir(cfg)
    n = _station_num(station_no)
    items = [x for x in str(item or "").split(",") if x]
    parts: list[Path] = []
    if 1 <= n <= 16:
        if ok:
            f = _file(d, f"st{n:02d}_ok.wav")
            return [f] if f else []
        if len(items) > 1:
            # 多项失败：优先拼每个失败项的整句；否则前缀只播一次 + 各项短语
            prefix = _file(d, f"st{n:02d}_prefix.wav")
            prefix_added = False
            for it in items:
                full = _file(d, f"st{n:02d}_{it}.wav")
                if full:
                    parts.append(full)
                    continue
                item_f = _file(d, f"item_{it}.wav")
                if item_f:
                    if prefix and not prefix_added:
                        parts.append(prefix)
                        prefix_added = True
                    parts.append(item_f)
            if parts:
                return parts
        if items:
            it = items[0]
            full = _file(d, f"st{n:02d}_{it}.wav")   # 预制的整句：工位N + 失败项
            if full:
                return [full]
        prefix = _file(d, f"st{n:02d}_prefix.wav")
        if items:
            item_f = _file(d, f"item_{items[0]}.wav")
            if item_f:
                return ([prefix] if prefix else []) + [item_f]
        f = _file(d, f"st{n:02d}_fail.wav")
        if f:
            return [f]
    elif items:
        item_files = [x for x in (_file(d, f"item_{it}.wav") for it in items) if x]
        if item_files:
            return item_files
    f = _file(d, "ok.wav" if ok else "fail.wav")
    return [f] if f else []


def _concat_wavs(parts: list[Path], out: Path) -> bool:
    """把同格式 WAV 顺序拼接成一个临时文件。"""
    try:
        params = None
        with wave.open(str(out), "wb") as w:
            for p in parts:
                with wave.open(str(p), "rb") as r:
                    cur = (r.getnchannels(), r.getsampwidth(), r.getframerate())
                    if params is None:
                        params = cur
                        w.setnchannels(cur[0])
                        w.setsampwidth(cur[1])
                        w.setframerate(cur[2])
                    elif cur != params:
                        logger.warning(f"语音格式不一致，跳过拼接: {p}")
                        continue
                    w.writeframes(r.readframes(r.getnframes()))
        return True
    except Exception as e:
        logger.warning(f"语音拼接失败: {e}")
        try:
            out.unlink()
        except Exception:
            pass
        return False


def _ensure_mixer(devices: list[str]) -> None:
    """每次播放前都重新设一次：驱动会在流结束后把 DAC 右声道重新静音。"""
    cards = set()
    for dev in devices:
        m = re.match(r"(?:plug)?hw:(\d+)", dev or "")
        if m:
            cards.add(m.group(1))
    for card in cards:
        # 音量：DAC 0-32，写 32 最响（驱动内部有映射，读回可能是 16）
        for ctrl in ("[0]DAC", "[1]DAC"):
            for val in ("32", "24"):
                try:
                    r = subprocess.run(["amixer", "-c", card, "sset", ctrl, val],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       timeout=5)
                    if r.returncode == 0:
                        break
                except Exception:
                    pass
        # 注意：这是 MUTE 开关，off = 解除静音（on 反而会静音）
        for ctrl in ("[0]DAC Playback MUTE", "[1]DAC Playback MUTE"):
            for val in ("off", "off,off"):
                try:
                    r = subprocess.run(["amixer", "-c", card, "sset", ctrl, val],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       timeout=5)
                    if r.returncode == 0:
                        break
                except Exception:
                    pass
        for ctrl in ("[0]DAC Playback Power Up/Down", "[1]DAC Playback Power Up/Down"):
            for val in ("on", "on,on"):
                try:
                    r = subprocess.run(["amixer", "-c", card, "sset", ctrl, val],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       timeout=5)
                    if r.returncode == 0:
                        break
                except Exception:
                    pass


def _play(path: Path, devices: list[str], cfg: dict | None = None) -> None:
    """优先用厂商 tinyplay（card/device/period 参数固定），失败再回退 aplay。"""
    cfg = cfg or {}
    t = cfg.get("tinyplay") or {}
    bin_path = str(t.get("bin") or "").strip()
    if bin_path:
        p = Path(bin_path)
        if not p.is_absolute():
            p = Config.ATHENA2_ROOT / p
        if p.is_file():
            cmd = [str(p), str(path),
                   "-D", str(t.get("card", 1)), "-d", str(t.get("device", 1)),
                   "-p", str(t.get("period", 320)), "-n", str(t.get("periods", 4))]
            try:
                r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                   text=True, timeout=20)
                if r.returncode == 0:
                    logger.info(f"tinyplay 播放成功: {path.name}")
                    return
                logger.warning(f"tinyplay 失败 rc={r.returncode}: "
                               f"{(r.stderr or '').strip()[:200]}")
            except Exception as e:
                logger.warning(f"tinyplay 异常: {e}")
    for dev in devices:
        candidates = [dev]
        if dev.startswith("hw:"):
            candidates.append("plughw:" + dev[3:])
        played = False
        last_err = ""
        for attempt in range(4):
            for cand in candidates:
                try:
                    r = subprocess.run(["aplay", "-q", "-D", cand, str(path)],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                       text=True, timeout=20)
                except Exception as e:
                    last_err = str(e)
                    continue
                if r.returncode == 0:
                    played = True
                    break
                last_err = (r.stderr or "").strip()
                logger.warning(f"语音播放失败 {cand} (第 {attempt + 1} 次): {last_err}")
            if played:
                break
            time.sleep(0.5)
        if not played:
            logger.warning(f"语音播放最终失败 {dev}: {last_err}")


def _worker_loop() -> None:
    while True:
        ok, station_no, item = _queue.get()
        tmp: Path | None = None
        try:
            cfg = _cfg()
            if not cfg.get("enabled", True):
                continue
            parts = _pick_files(cfg, ok, station_no, item)
            if not parts:
                logger.warning(f"语音文件不存在（dir={_audio_dir(cfg)}, station={station_no}, "
                               f"ok={ok}, item={item}）")
                continue
            devices = cfg.get("devices") or ["plughw:1,0"]
            if isinstance(devices, str):
                devices = [devices]
            _ensure_mixer(devices)
            if len(parts) == 1:
                play_path = parts[0]
            else:
                tmp = Path(tempfile.gettempdir()) / f"pt_prompt_{os.getpid()}_{threading.get_ident()}.wav"
                if not _concat_wavs(parts, tmp):
                    play_path = parts[-1]
                else:
                    play_path = tmp
            logger.info(f"播放语音: {'+'.join(p.name for p in parts)} -> {devices}")
            _play(play_path, devices, cfg)
        except Exception as e:
            logger.warning(f"语音提示处理失败: {e}")
        finally:
            if tmp:
                try:
                    tmp.unlink()
                except Exception:
                    pass
            _queue.task_done()


def _ensure_worker() -> None:
    global _worker
    if _worker and _worker.is_alive():
        return
    with _worker_lock:
        if not _worker or not _worker.is_alive():
            _worker = threading.Thread(target=_worker_loop, daemon=True, name="audio-prompt")
            _worker.start()


def play_result(flow: dict, ok: bool) -> None:
    """流程结束/失败时调用；非阻塞，入队失败只记日志。"""
    try:
        cfg = _cfg()
        if not cfg.get("enabled", True):
            return
        station_no = _station_no(flow)
        items = [] if ok else _fail_items(flow)
        item = ",".join(items)
        _ensure_worker()
        try:
            _queue.put_nowait((ok, station_no, item))
        except queue.Full:
            logger.warning("语音提示队列已满，丢弃本次提示")
    except Exception as e:
        logger.warning(f"语音提示入队失败: {e}")
