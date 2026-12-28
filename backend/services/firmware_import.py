"""固件导入（U 盘 / SD 卡，只读挂载 + 拷贝入池）

安全约束（PM 2026-12-26 21:45）：
- 只列可移动设备（/sys/block/<dev>/removable=1 或 SD mmcblk），系统盘禁止出现；
- U 盘只读挂载 `ro,nosuid,nodev,noexec` 到 /mnt/fw-import/<device>；SD 卡固定挂载到 /mnt/sd；
- 文件浏览只返回目录 + 白名单后缀，单文件 ≤8GB，realpath 必须在挂载点内；
- 导入只做拷贝，不执行包内任何脚本；先落 pool/.incoming-<uuid>，sha256 后 rename。
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import glob
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from ..config import Config
from . import firmware_manager as fm

MOUNT_ROOT = Path("/mnt/fw-import")
SD_MOUNT_ROOT = Path("/mnt/sd")
ARCHIVE_SUFFIXES = (".tgz", ".tar.gz", ".tar")
MAX_FILE_BYTES = 8 * 1024 * 1024 * 1024
REMOTE_TIMEOUT = 3 * 60 * 60   # 慢链路下 1.4G 可能 >1h；支持断点续传          # dfss 远程导入单次超时（PM：≥30 分钟）
DFSS_URL_PREFIX = "open@sophgo.com:product-test/images/"
_JOBS: dict[str, dict] = {}
_JOB_LOCK = threading.Lock()
_ACTIVE_MOUNTS: dict[str, str] = {}      # device -> 当前使用的挂载点
_MOUNT_LOCK = threading.Lock()
_PROCS: dict[str, subprocess.Popen] = {}  # job_id -> dfss 子进程
_CANCEL: set[str] = set()


def _run(cmd: list[str], timeout: int = 30) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as e:
        return 1, "", str(e)


def _system_mountpoints() -> list[str]:
    return ["/", "/boot", "/boot/efi", "/data",
            str(Config.ATHENA2_ROOT), str(Config.DATA_DIR)]


def _is_system_path(mp: str) -> bool:
    mp = str(mp or "").rstrip("/") or "/"
    for sysp in _system_mountpoints():
        s = str(sysp).rstrip("/") or "/"
        if mp == s or mp.startswith(s + "/"):
            return True
    return False


def _removable(dev_name: str) -> bool:
    try:
        p = Path("/sys/block") / dev_name / "removable"
        return p.read_text().strip() == "1"
    except Exception:
        return False


def _sd_device(dev_name: str) -> bool:
    return str(dev_name).startswith("mmcblk")


def list_devices() -> list[dict]:
    """枚举可移动设备（分区级）；系统盘及其所有分区一律不返回。"""
    rc, out, err = _run(["lsblk", "-J", "-b", "-o",
                         "NAME,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINT,RM,PKNAME"])
    if rc != 0:
        raise ValueError(f"lsblk 失败: {err or out}")
    try:
        data = json.loads(out or "{}")
    except Exception as e:
        raise ValueError(f"lsblk 输出无法解析: {e}")
    disks = data.get("blockdevices") or []
    result: list[dict] = []

    def walk(node: dict, parent_rm: bool = False, parent_name: str = "") -> None:
        name = str(node.get("name") or "")
        children = node.get("children") or []
        rm = bool(node.get("rm")) or parent_rm or _removable(name) or _sd_device(name)
        mounts = [str(node.get("mountpoint") or "")]
        for ch in children:
            mounts.append(str(ch.get("mountpoint") or ""))
        system = any(_is_system_path(m) for m in mounts if m)
        if system:
            return
        if rm:
            if str(node.get("type")) in ("part", "disk") and node.get("fstype"):
                result.append({
                    "device": f"/dev/{name}",
                    "name": name,
                    "size": int(node.get("size") or 0),
                    "label": str(node.get("label") or ""),
                    "fstype": str(node.get("fstype") or ""),
                    "mounted_at": str(node.get("mountpoint") or ""),
                    "removable": True,
                })
            for ch in children:
                walk(ch, rm, name)
        else:
            for ch in children:
                walk(ch)

    for d in disks:
        walk(d)
    # 去重（disk 与 part 同时命中时保留 part）
    seen = set()
    uniq = []
    for r in sorted(result, key=lambda x: (x["device"],)):
        if r["device"] in seen:
            continue
        seen.add(r["device"])
        uniq.append(r)
    return uniq


def _device_mountpoint(device: str) -> Path:
    name = Path(str(device)).name
    if not name or "/" in name:
        raise ValueError(f"设备名非法: {device!r}")
    if _sd_device(name):
        return SD_MOUNT_ROOT
    with _MOUNT_LOCK:
        active = _ACTIVE_MOUNTS.get(device)
    return Path(active) if active else MOUNT_ROOT / name


def _mounted_source_options(mountpoint: Path):
    """返回 (source, options)；未挂载返回 None。"""
    rc, out, err = _run([
        "findmnt", "-n", "-o", "SOURCE,OPTIONS",
        "--mountpoint", str(mountpoint)])
    if rc != 0 or not (out or "").strip():
        return None
    line = out.strip().splitlines()[0].strip()
    source, _, options = line.partition(" ")
    if not source:
        return None
    return source.strip(), options.strip()


def _same_device(source: str, device: str) -> bool:
    src = str(source or "").split("[")[0].rstrip("/")
    return (src == str(device).rstrip("/")
            or Path(src).name == Path(str(device)).name)


def mount_device(device: str) -> dict:
    devs = {d["device"]: d for d in list_devices()}
    if device not in devs:
        raise ValueError(f"不允许挂载：设备不在可移动设备列表里: {device}")
    target = _device_mountpoint(device)
    target.mkdir(parents=True, exist_ok=True)
    is_sd = _sd_device(Path(device).name)
    mounted = _mounted_source_options(target)
    if mounted:
        source, options = mounted
        if not _same_device(source, device):
            raise ValueError(
                f"挂载点 {target} 已被 {source} 占用，"
                f"不是本次选中的设备 {device}，拒绝使用")
        required = {"ro", "nosuid", "nodev", "noexec"}
        present = {x.strip() for x in options.split(",") if x.strip()}
        if not required.issubset(present):
            # 已挂载但安全选项不完整（例如只有 ro,relatime）：必须全量 remount。
            rrc, rout, rerr = _run([
                "mount", "-o", "remount,ro,nosuid,nodev,noexec", str(target)],
                timeout=60)
            if rrc != 0:
                raise ValueError(
                    f"挂载点 {target} 已挂载但 remount 只读/安全选项失败:"
                    f" {rerr or rout}")
            options = "ro,nosuid,nodev,noexec"
        with _MOUNT_LOCK:
            _ACTIVE_MOUNTS[device] = str(target)
        return {"device": device, "mountpoint": str(target),
                "already": True, "readonly": True, "reused": True,
                "options": options or "ro,nosuid,nodev,noexec"}
    # 插盘后 OS 常自动挂到 /media/storage-hot-*：优先自动 umount 后以只读
    # 重新挂到受控目录（PM 选 b，行为最可控）。
    remounted_from: list[str] = []
    rc, out, err = _run(["findmnt", "-n", "-o", "TARGET", "--source", device])
    if rc == 0 and out.strip():
        for mp in out.splitlines():
            mp = mp.strip()
            if not mp:
                continue
            urc, uout, uerr = _run(["umount", mp], timeout=60)
            if urc != 0:
                if is_sd:
                    # SD 必须使用固定 /mnt/sd；不能退回复用 /media 等临时挂载点。
                    raise ValueError(
                        f"SD 已挂载在 {mp}，自动 umount 失败，"
                        f"拒绝改用非 {target} 的挂载点: {uerr or uout}")
                # 现场常见：盘被某个 shell cwd 占用。退回 a：复用现有
                # 挂载点并 remount 为只读（PM 允许 a/b 二选一）。
                rrc, rout, rerr = _run([
                    "mount", "-o", "remount,ro,nosuid,nodev,noexec", mp],
                    timeout=60)
                if rrc != 0:
                    raise ValueError(
                        f"设备已挂载在 {mp}，自动 umount 失败且 remount ro 失败:"
                        f" {uerr or uout}; {rerr or rout}")
                with _MOUNT_LOCK:
                    _ACTIVE_MOUNTS[device] = mp
                return {"device": device, "mountpoint": mp, "already": True,
                        "readonly": True, "reused": True,
                        "note": "OS 自动挂载被占用，已 remount 为只读",
                        "options": "ro,nosuid,nodev,noexec"}
            remounted_from.append(mp)
    rc, out, err = _run([
        "mount", "-o", "ro,nosuid,nodev,noexec", device, str(target)], timeout=60)
    if rc != 0:
        raise ValueError(f"只读挂载失败: {err or out}")
    with _MOUNT_LOCK:
        _ACTIVE_MOUNTS[device] = str(target)
    return {"device": device, "mountpoint": str(target), "already": False,
            "readonly": True, "reused": False,
            "remounted_from": remounted_from,
            "options": "ro,nosuid,nodev,noexec"}


def umount_device(device: str) -> dict:
    target = _device_mountpoint(device)
    rc, out, err = _run(["findmnt", "-n", "-o", "TARGET", "--mountpoint", str(target)])
    if rc != 0 or not out.strip():
        with _MOUNT_LOCK:
            _ACTIVE_MOUNTS.pop(device, None)
        return {"device": device, "mountpoint": str(target), "mounted": False}
    rc, out, err = _run(["umount", str(target)], timeout=60)
    if rc != 0:
        # 复用 OS 自动挂载且被占用：不强行卸载，清掉映射并告知
        with _MOUNT_LOCK:
            _ACTIVE_MOUNTS.pop(device, None)
        return {"device": device, "mountpoint": str(target), "mounted": True,
                "warning": f"卸载失败（可能被占用），已停止使用: {err or out}"}
    with _MOUNT_LOCK:
        _ACTIVE_MOUNTS.pop(device, None)
    # /mnt/sd 是固定目录，不能 rmdir；只清 USB 的动态目录。
    if not _sd_device(Path(device).name):
        try:
            target.rmdir()
        except Exception:
            pass
    return {"device": device, "mountpoint": str(target), "mounted": False}


def _safe_inside(base: Path, rel: str) -> Path:
    """realpath 必须落在挂载点内；拒绝 .. 与符号链接逃逸。

    `""`/`.`/`./`/`/` 都表示挂载根（现场前端会先给 `/`）；绝对路径按
    「相对挂载点」处理（`/foo` → `<mount>/foo`），不允许跳出挂载点。
    """
    base = base.resolve()
    raw = str(rel or "").strip()
    if raw in ("", ".", "./", "/"):
        return base
    raw = raw.lstrip("/")
    p = (base / raw).resolve()
    if p != base and base not in p.parents:
        raise ValueError(f"路径逃逸挂载点: {rel!r}")
    return p


def list_files(device: str, rel: str = "") -> list[dict]:
    base = _device_mountpoint(device)
    if not base.is_dir():
        raise ValueError(f"设备未挂载: {device}")
    target = _safe_inside(base, rel)
    if not target.is_dir():
        raise ValueError(f"不是目录: {rel!r}")
    out = []
    for p in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name)):
        try:
            st = p.lstat()
        except Exception:
            continue
        if p.is_symlink():
            continue
        relp = str(p.relative_to(base))
        if p.is_dir():
            out.append({"name": p.name, "path": relp, "is_dir": True,
                        "size": 0, "mtime": int(st.st_mtime)})
            continue
        if not p.is_file():
            continue
        ok_suffix = any(p.name.endswith(s) for s in ARCHIVE_SUFFIXES)
        size = int(st.st_size)
        out.append({"name": p.name, "path": relp, "is_dir": False,
                    "size": size, "mtime": int(st.st_mtime),
                    "selectable": bool(ok_suffix and size <= MAX_FILE_BYTES)})
    return out


def _dfss_binary() -> Path:
    """定位 dfss 自带二进制（直接调二进制，不用 Python 壳）。"""
    env = os.environ.get("PT_DFSS_BINARY")
    if env:
        p = Path(env)
        if p.is_file():
            return p
        raise ValueError(f"PT_DFSS_BINARY 不存在: {env}")
    arch = platform.machine().lower()
    arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(arch, arch)
    patterns = [
        f"/home/*/.local/lib/python*/site-packages/dfss/output/dfss-cpp-linux-{arch}",
        f"/usr/local/bin/dfss-cpp-*{arch}*",
        f"/opt/*/dfss/output/dfss-cpp-linux-{arch}",
    ]
    for pat in patterns:
        hits = sorted(glob.glob(pat))
        if hits:
            return Path(hits[0])
    raise ValueError(f"找不到 dfss 二进制（arch={arch}），可用 PT_DFSS_BINARY 指定")


def _validate_dfss_url(url: str, line: str) -> str:
    url = str(url or "").strip()
    if not url.startswith(DFSS_URL_PREFIX):
        raise ValueError(
            f"URL 非法：必须是 {DFSS_URL_PREFIX}<LINE>/...（不带 /open 前缀）")
    rest = url[len(DFSS_URL_PREFIX):]
    if rest.startswith("/") or ".." in rest or "\\" in rest:
        raise ValueError(f"URL 路径非法: {url}")
    if not any(url.endswith(x) for x in ARCHIVE_SUFFIXES):
        raise ValueError("URL 必须以 .tgz/.tar.gz/.tar 结尾")
    if f"/{line.upper()}/" not in f"/{rest}" and not rest.upper().startswith(line.upper() + "/"):
        raise ValueError(f"URL 与目标产品线不一致: line={line}, url={url}")
    return url


def _dir_bytes(path: Path) -> int:
    total = 0
    try:
        for p in path.iterdir():
            try:
                if p.is_file() and not p.name.endswith(".json"):
                    total += p.stat().st_size
            except Exception:
                continue
    except Exception:
        pass
    return total


def import_remote(line: str, url: str, reason: str = "",
                  operator: str = "", force_server: int = 3) -> dict:
    """dfss 远程导入：后台 job，轮询 job_progress(job_id)。"""
    if not fm.valid_line(line):
        raise ValueError(f"产品线非法: {line!r}")
    url = _validate_dfss_url(url, line)
    binary = _dfss_binary()
    job_id = uuid.uuid4().hex[:12]
    # 同一个 URL 复用 incoming 目录，dfss 默认按 .dfss.part/.dfss.meta 断点续传
    key = hashlib.sha1(f"{line}:{url}".encode()).hexdigest()[:12]
    with _JOB_LOCK:
        _JOBS[job_id] = {
            "job_id": job_id, "kind": "remote", "state": "queued",
            "stage": "probing", "line": line, "url": url,
            "bytes": 0, "total_bytes": 0, "speed_bps": 0,
            "progress": 0.0, "error": "", "results": [],
            "force_server": int(force_server),
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    def work():
        incoming = fm.pool_root() / f".incoming-{key}"
        incoming.mkdir(parents=True, exist_ok=True)
        log_path = incoming / "dfss.log"
        cfg = binary.parent / "dfss-config.json"
        try:
            if cfg.is_file():
                link = incoming / "dfss-config.json"
                if not link.exists():
                    try:
                        os.symlink(cfg, link)
                    except OSError:
                        shutil.copy2(cfg, link)
            cmd = [str(binary), "--url", url, "--force_server",
                   str(int(force_server)), "--connect_timeout", "30"]
            _job_update(job_id, state="running", stage="probing",
                        command=" ".join(cmd[:4]))
            with open(log_path, "w", encoding="utf-8") as log:
                proc = subprocess.Popen(cmd, cwd=str(incoming),
                                        stdout=log, stderr=subprocess.STDOUT)
                with _JOB_LOCK:
                    _PROCS[job_id] = proc
                t0 = time.time()
                last_bytes = 0
                last_t = t0
                speed = 0.0
                total = 0
                while True:
                    rc = proc.poll()
                    if rc is not None:
                        break
                    if time.time() - t0 > REMOTE_TIMEOUT:
                        proc.kill()
                        raise ValueError(f"dfss 下载超时（{REMOTE_TIMEOUT}s）")
                    if not total:
                        for mp in incoming.glob("*.dfss.meta"):
                            try:
                                total = int(json.loads(
                                    mp.read_text(encoding="utf-8")).get("size") or 0)
                            except Exception:
                                total = 0
                            if total:
                                break
                    done = _dir_bytes(incoming)
                    now = time.time()
                    if now - last_t >= 1:
                        speed = (done - last_bytes) / max(0.001, now - last_t)
                        last_bytes, last_t = done, now
                    _job_update(job_id, stage="downloading",
                                bytes=done, total_bytes=total,
                                speed_bps=int(speed),
                                progress=round(min(99.0, done / total * 100), 1)
                                if total else 0.0)
                    time.sleep(1)
                with _JOB_LOCK:
                    cancelled = job_id in _CANCEL
                if cancelled:
                    _job_update(job_id, state="cancelled", stage="cancelled",
                                error="用户取消；.dfss.part 保留可续传")
                    return
                if proc.returncode != 0:
                    tail = ""
                    try:
                        tail = log_path.read_text(encoding="utf-8",
                                                  errors="ignore")[-800:]
                    except Exception:
                        pass
                    raise ValueError(f"dfss 退出码 {proc.returncode}: {tail}")
            # 找出下载产物（排除 log/config）
            candidates = [p for p in incoming.iterdir()
                          if p.is_file() and p.name not in
                          ("dfss.log", "dfss-config.json")
                          and not p.name.endswith((".part", ".meta", ".tmp"))]
            if not candidates:
                raise ValueError("dfss 结束但未找到下载文件")
            src = max(candidates, key=lambda p: p.stat().st_size)
            _job_update(job_id, stage="verifying",
                        total_bytes=src.stat().st_size,
                        bytes=src.stat().st_size)
            h = hashlib.sha256()
            n = 0
            with open(src, "rb") as f:
                for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
                    h.update(chunk)
                    n += len(chunk)
                    _job_update(job_id, bytes=n)
            sha = h.hexdigest()
            target = fm.pool_root() / line / src.name
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise ValueError(f"池里已有同名版本，拒绝覆盖: {src.name}")
            os.replace(src, target)
            fm.finalize_import(line, target, {
                "version": src.name, "bytes": target.stat().st_size,
                "sha256": sha, "imported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "source": "dfss", "url": url, "declared_line": line,
                "reason": str(reason or "")[:500],
                "operator": str(operator or "")[:64],
            })
            _job_update(job_id, state="success", stage="done", progress=100.0,
                        bytes=target.stat().st_size,
                        total_bytes=target.stat().st_size,
                        results=[{"file": src.name, "sha256": sha,
                                  "bytes": target.stat().st_size,
                                  "pool_path": str(target)}])
        except Exception as e:
            with _JOB_LOCK:
                cancelled = job_id in _CANCEL
            if not cancelled:
                _job_update(job_id, state="failed", error=str(e)[:1000])
        finally:
            with _JOB_LOCK:
                _PROCS.pop(job_id, None)
                _CANCEL.discard(job_id)
            try:
                os.unlink(incoming / "dfss-config.json")
            except Exception:
                pass

    threading.Thread(target=work, daemon=True, name=f"fw-remote-{job_id}").start()
    return {"job_id": job_id}


def _job_update(job_id: str, **kw) -> None:
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is not None:
            job.update(kw)
            job["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")


def _copy_with_sha(src: Path, dst: Path, job_id: str, idx: int,
                   total_files: int) -> str:
    h = hashlib.sha256()
    done = 0
    with open(src, "rb") as fr, open(dst, "wb") as fw:
        while True:
            chunk = fr.read(4 * 1024 * 1024)
            if not chunk:
                break
            fw.write(chunk)
            h.update(chunk)
            done += len(chunk)
            _job_update(job_id, copied_bytes=done,
                        progress=round((idx + done / max(1, src.stat().st_size))
                                       / total_files * 100, 1))
    return h.hexdigest()


def import_files(line: str, device: str, files: list[str], reason: str = "",
                 operator: str = "") -> dict:
    """后台导入；立即返回 job_id，用 job_progress(job_id) 轮询。"""
    if not fm.valid_line(line):
        raise ValueError(f"产品线非法: {line!r}")
    if not files:
        raise ValueError("files 不能为空")
    base = _device_mountpoint(device)
    if not base.is_dir():
        raise ValueError(f"设备未挂载: {device}")
    srcs = []
    for rel in files:
        p = _safe_inside(base, rel)
        if not p.is_file() or p.is_symlink():
            raise ValueError(f"文件不存在或不是普通文件: {rel!r}")
        if p.stat().st_size > MAX_FILE_BYTES:
            raise ValueError(f"文件超过 8GB: {rel}")
        if not any(p.name.endswith(s) for s in ARCHIVE_SUFFIXES):
            raise ValueError(f"文件后缀不在白名单: {rel}")
        srcs.append((p, p.name))
    job_id = uuid.uuid4().hex[:12]
    with _JOB_LOCK:
        _JOBS[job_id] = {
            "job_id": job_id, "state": "queued", "line": line,
            "device": device, "files": [n for _, n in srcs],
            "total_files": len(srcs), "done_files": 0,
            "copied_bytes": 0, "progress": 0.0, "error": "",
            "results": [], "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    def work():
        incoming = fm.pool_root() / f".incoming-{job_id}"
        incoming.mkdir(parents=True, exist_ok=True)
        try:
            _job_update(job_id, state="running")
            for idx, (src, name) in enumerate(srcs):
                dst = incoming / name
                _job_update(job_id, current=name)
                sha = _copy_with_sha(src, dst, job_id, idx, len(srcs))
                target = fm.pool_root() / line / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    raise ValueError(f"池里已有同名版本，拒绝覆盖: {name}")
                # 同文件系统 rename；跨设备时退化为 copy
                try:
                    os.replace(dst, target)
                except OSError:
                    shutil.copy2(dst, target)
                fm.finalize_import(line, target, {
                    "version": name, "bytes": target.stat().st_size,
                    "sha256": sha, "imported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "source": f"usb:{device}", "reason": str(reason or "")[:500],
                    "operator": str(operator or "")[:64],
                })
                with _JOB_LOCK:
                    job = _JOBS.get(job_id) or {}
                    results = list(job.get("results") or [])
                results.append({"file": name, "sha256": sha,
                                "bytes": target.stat().st_size,
                                "pool_path": str(target)})
                _job_update(job_id, done_files=idx + 1, results=results)
            _job_update(job_id, state="success", progress=100.0)
        except Exception as e:
            _job_update(job_id, state="failed", error=str(e)[:500])
        finally:
            shutil.rmtree(incoming, ignore_errors=True)

    threading.Thread(target=work, daemon=True, name=f"fw-import-{job_id}").start()
    return {"job_id": job_id}


def cancel_job(job_id: str) -> dict:
    """取消远程导入：kill dfss 子进程，保留 .dfss.part/.dfss.meta 供续传。"""
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            raise ValueError(f"导入任务不存在: {job_id}")
        _CANCEL.add(job_id)
        proc = _PROCS.get(job_id)
        job.update(state="cancelled", stage="cancelled",
                   error="用户取消；.dfss.part 保留可续传")
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            for _ in range(20):
                if proc.poll() is not None:
                    break
                time.sleep(0.2)
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass
    return job_progress(job_id)


def job_progress(job_id: str) -> dict:
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            raise ValueError(f"导入任务不存在: {job_id}")
        return dict(job)
