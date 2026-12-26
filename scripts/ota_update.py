#!/usr/bin/env python3
"""product_test OTA 升级执行器（独立进程）

由 update_service 通过 systemd-run 启动，避免主服务重启时被一起杀掉。
流程：下载 → 校验 sha256 → 解压 → 备份 → 覆盖代码/前端/Qt 控制台/脚本 → 重启 → 健康检查；
任何一步失败都保留旧版本；覆盖后失败自动回滚并重启旧版本。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

CODE_DIRS = ["backend", "frontend/dist", "docs", "data/audio",
             "data/SM13_test_files", "data/SE13_test_files", "scripts"]
CODE_FILES = ["VERSION", "install.sh",
              # 原生 Qt 控制台：必须随 OTA 更新，否则 HDMI UI 会停留在旧版本
              "qt_console/build/product-test-console",
              "qt_console/run_console.sh",
              "qt_console/cursor.json",
              # kiosk 可选；安装包没有该文件时自动跳过
              "qt_kiosk/build/product-test-ui"]


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Reporter:
    def __init__(self, path: Path):
        self.path = path
        self.state = "idle"
        self.percent = 0
        self.message = ""
        self.error = ""
        self.version = ""

    def write(self, state: str, percent: int, message: str, error: str = ""):
        self.state, self.percent, self.message, self.error = state, percent, message, error
        data = {
            "state": state, "percent": percent, "message": message,
            "error": error, "version": self.version, "updated_at": now(),
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass
        print(f"[{percent:3d}%] {state}: {message}", flush=True)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, rep: Reporter) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "product-test-ota"})
    with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1024 * 256)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total:
                rep.write("downloading", 5 + int(done * 50 / total),
                          f"下载安装包 {done // 1048576}/{total // 1048576} MB")
            else:
                rep.write("downloading", 30, f"下载安装包 {done // 1048576} MB")
    tmp.replace(dest)


def safe_extract(tar_path: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r:gz") as tf:
        for m in tf.getmembers():
            p = Path(m.name)
            if p.is_absolute() or ".." in p.parts:
                raise RuntimeError(f"安装包包含非法路径: {m.name}")
        tf.extractall(dest)


def health_version(url: str) -> str:
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
        return str(data.get("version") or "")
    except Exception:
        return ""


def wait_health(url: str, want: str, timeout: float = 90) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        v = health_version(url)
        if v and (not want or v == want):
            return True
        time.sleep(2)
    return False


def service_restart(service: str) -> None:
    subprocess.run(["systemctl", "restart", service], check=True, timeout=60)


def restart_ui_if_active() -> None:
    """OTA 更新了 frontend/dist 或 Qt 二进制后，重启正在运行的 HDMI 客户端。

    原生控制台和 kiosk 是互斥的两种桌面形态，这里按实际 active 的服务重启，
    不主动启动未启用的形态。
    """
    for service in ("product-test-console", "product-test-ui"):
        try:
            r = subprocess.run(["systemctl", "is-active", "--quiet", service],
                               timeout=10)
            if r.returncode == 0:
                subprocess.run(["systemctl", "restart", service],
                               timeout=30, check=False)
        except Exception:
            continue


def replace_file(src: Path, dst: Path) -> None:
    """原子替换文件，避免覆盖正在运行的 Qt 二进制时出现 Text file busy。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.ota-{os.getpid()}.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass


def backup_item(root: Path, backup: Path, rel: str) -> bool:
    src = root / rel
    if not src.exists():
        return False
    dst = backup / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)
    else:
        shutil.copy2(src, dst)
    return True


def install_item(root: Path, staging: Path, rel: str) -> bool:
    src = staging / rel
    if not src.exists():
        return False
    dst = root / rel
    if src.is_dir():
        if dst.exists():
            shutil.rmtree(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst, symlinks=True)
    else:
        replace_file(src, dst)
    return True


def restore(root: Path, backup: Path, rel: str) -> None:
    src = backup / rel
    if not src.exists():
        return
    dst = root / rel
    if dst.exists():
        if dst.is_dir():
            shutil.rmtree(dst)
        else:
            dst.unlink()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dst, symlinks=True)
    else:
        replace_file(src, dst)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--sha256", required=True)
    ap.add_argument("--status", required=True)
    ap.add_argument("--service", default="product-test")
    ap.add_argument("--health-url", default="http://127.0.0.1:8099/api/health")
    a = ap.parse_args()

    root = Path(a.root).resolve()
    status_path = Path(a.status)
    ota_dir = root / "data" / "ota"
    rep = Reporter(status_path)
    rep.version = a.version
    pkg = ota_dir / "downloads" / f"product_test_ota_{a.version}.tar.gz"
    staging = ota_dir / "staging" / a.version
    backup = ota_dir / "backup" / f"{a.version}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    backed_up: list[str] = []
    install_started = False

    try:
        rep.write("downloading", 5, f"开始下载 {a.version}")
        download(a.url, pkg, rep)
        rep.write("verifying", 58, "校验安装包")
        actual = sha256_file(pkg)
        if a.sha256 and actual.lower() != a.sha256.lower():
            raise RuntimeError(f"sha256 不一致：{actual}")
        rep.write("extracting", 65, "解压安装包")
        if staging.exists():
            shutil.rmtree(staging)
        safe_extract(pkg, staging)
        # 兼容包内可能带一层目录
        base = staging
        if not (base / "backend" / "main.py").is_file():
            subs = [x for x in staging.iterdir() if x.is_dir()]
            if len(subs) == 1 and (subs[0] / "backend" / "main.py").is_file():
                base = subs[0]
        for must in ("backend/main.py", "frontend/dist/index.html"):
            if not (base / must).is_file():
                raise RuntimeError(f"安装包缺少 {must}")
        pkg_ver = ""
        try:
            pkg_ver = (base / "VERSION").read_text(encoding="utf-8").strip()
        except Exception:
            pass
        if pkg_ver and pkg_ver != a.version:
            raise RuntimeError(f"安装包版本({pkg_ver})与清单({a.version})不一致")

        rep.write("backing_up", 70, "备份当前版本")
        for rel in CODE_DIRS + CODE_FILES:
            if backup_item(root, backup, rel):
                backed_up.append(rel)

        rep.write("installing", 75, "安装新版本文件")
        install_started = True
        for rel in CODE_DIRS + CODE_FILES:
            install_item(root, base, rel)

        rep.write("installing", 82, "校验 Python 代码")
        r = subprocess.run([sys.executable, "-m", "compileall", "-q", str(root / "backend")],
                           capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError(f"Python 代码校验失败: {(r.stderr or r.stdout)[-300:]}")

        rep.write("restarting", 88, "重启产测服务")
        service_restart(a.service)
        rep.write("restarting", 94, "等待服务恢复")
        if not wait_health(a.health_url, a.version, timeout=120):
            cur = health_version(a.health_url)
            raise RuntimeError(f"升级后健康检查失败（当前版本 {cur or '不可达'}）")

        restart_ui_if_active()
        rep.write("done", 100, f"已升级到 {a.version}")
        return 0
    except Exception as e:
        rep.write("failed", rep.percent, f"升级失败: {e}", error=str(e))
        if install_started and backed_up:
            try:
                rep.write("rolling_back", 90, "升级失败，正在回滚旧版本")
                for rel in backed_up:
                    restore(root, backup, rel)
                service_restart(a.service)
                ok = wait_health(a.health_url, "", timeout=90)
                restart_ui_if_active()
                if ok:
                    rep.write("failed", 100,
                              f"升级失败，已回滚旧版本: {e}", error=str(e))
                else:
                    rep.write("failed", 100,
                              f"升级失败且回滚后服务未恢复，请人工处理: {e}", error=str(e))
            except Exception as e2:
                rep.write("failed", 100,
                          f"升级失败且回滚异常: {e}; {e2}", error=f"{e}; {e2}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
