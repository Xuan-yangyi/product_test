#!/usr/bin/env python3
"""CV84X6（SE13 / SM13）OEM 区清除 / 备份 / 恢复工具。

OEM 区位于 eMMC boot1 的前 512 字节，布局与 /usr/sbin/read_oem.sh 一致：

| 偏移  | 长度 | 字段                          |
|-------|------|-------------------------------|
| 0x000 | 32   | SN                            |
| 0x020 | 32   | DEVICE_SN                     |
| 0x040 | 16   | MAC0（前 6 字节）             |
| 0x050 | 16   | MAC1                          |
| 0x060 | 16   | PRODUCT_TYPE（1 字节）        |
| 0x070 | 16   | MODULE_TYPE                   |
| 0x080 | 1    | INTERFACE_FLAG                |
| 0x081 | 1    | AGING_FLAG                    |
| 0x082 | 1    | CONSOLE_FLAG                  |
| 0x083 | 1    | PHY_LED_FLAG                  |
| 0x090 | 16   | VENDER                        |
| 0x0A0 | 32   | DTS_TYPE（U-Boot 启动依赖）   |
| 0x0C0 | 16   | HW_VERSION                    |
| 0x0D0 | 16   | PRODUCT                       |
| 0x0E0 | 16   | CHIP                          |
| 0x0F0 | 32   | DDR_SIZE（本平台未启用）      |

用法（在 SE9 上运行，可直连 DUT 局域网 IP）：

    # 只看当前 OEM
    python3 scripts/oem_clear.py show --ip 192.168.1.9

    # 备份 512B OEM 块到本地和 DUT（默认目录）
    python3 scripts/oem_clear.py backup --ip 192.168.1.9 --line SE13

    # 只清测试标志（安全，默认）：INTERFACE_FLAG / AGING_FLAG
    python3 scripts/oem_clear.py clear --ip 192.168.1.9 --fields flags

    # 只清 DEVICE_SN（SE13 真板流程：保留 SN/MAC0/MAC1/产品字段/DTS）—— 需 --yes
    python3 scripts/oem_clear.py clear --ip 192.168.1.9 --fields device_sn --yes

    # 清身份（SN/DEVICE_SN/MAC0/MAC1）——会导致接口测试拒绝启动，必须 --yes
    python3 scripts/oem_clear.py clear --ip 192.168.1.9 --fields identity --yes

    # 清产品字段（含 DTS_TYPE）——有启动风险，必须 --yes
    python3 scripts/oem_clear.py clear --ip 192.168.1.9 --fields product --yes

    # 整块清零（0x000-0x1FF）——最危险，必须 --yes --force
    python3 scripts/oem_clear.py clear --ip 192.168.1.9 --fields all --yes --force

    # 从备份恢复
    python3 scripts/oem_clear.py restore --ip 192.168.1.9 \
        --file backups/oem/SE13_192.168.1.9_20261226-101500.bin

    # 返工 reburn（no_flash）：只改 boot1 0x020 处 32 字节 DEVICE_SN，
    # 其余字节保持；先本地+DUT 备份，失败自动 restore —— 需 --yes
    python3 scripts/oem_clear.py set-device-sn --ip 192.168.1.9 --line SE13 \
        --value HQDZTE0BFABBF0281 --yes
    # 预览（不连板）
    python3 scripts/oem_clear.py set-device-sn --ip 192.168.1.9 --line SE13 \
        --value HQDZTE0BFABBF0281 --dry-run

设计约束：
- 永远先备份再写；restore 会先校验文件大小正好 512 字节。
- 写 boot1 前解锁 force_ro，写完立即重新上锁；失败也会尽力上锁。
- 写后自动执行 /usr/sbin/read_oem.sh 并回读 /factory/OEMconfig.ini 校验。
- 清 identity / product / all 都属于破坏性操作：DTS_TYPE 清空会让 U-Boot
  落回默认 DTS（可能起不来），MAC 清空会让板子重启后换 MAC（IP 可能变），
  DEVICE_SN 清空会让平台接口测试以「设备没有 DEVICE_SN」拒绝启动。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 脚本可能被拷到 /tmp 或 /data/product_test/scripts 下运行：以实际存在的后端目录为准
if not (ROOT / "backend").is_dir() and Path("/data/product_test/backend").is_dir():
    ROOT = Path("/data/product_test")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.engine.ssh_client import SSHClient  # noqa: E402

OEM_BLOCK_SIZE = 512

# (字段, 偏移, 长度) —— 与 oem_bin.LAYOUT 对应，长度取“整字段”，清除时全清零
FIELDS = {
    "SN": (0x000, 32),
    "DEVICE_SN": (0x020, 32),
    "MAC0": (0x040, 16),
    "MAC1": (0x050, 16),
    "PRODUCT_TYPE": (0x060, 16),
    "MODULE_TYPE": (0x070, 16),
    "INTERFACE_FLAG": (0x080, 1),
    "AGING_FLAG": (0x081, 1),
    "CONSOLE_FLAG": (0x082, 1),
    "PHY_LED_FLAG": (0x083, 1),
    "VENDER": (0x090, 16),
    "DTS_TYPE": (0x0A0, 32),
    "HW_VERSION": (0x0C0, 16),
    "PRODUCT": (0x0D0, 16),
    "CHIP": (0x0E0, 16),
    "DDR_SIZE": (0x0F0, 32),
}

FLAG_FIELDS = ["INTERFACE_FLAG", "AGING_FLAG"]
IDENTITY_FIELDS = ["SN", "DEVICE_SN", "MAC0", "MAC1"]
PRODUCT_FIELDS = ["PRODUCT_TYPE", "MODULE_TYPE", "VENDER", "DTS_TYPE",
                  "HW_VERSION", "PRODUCT", "CHIP", "DDR_SIZE"]

MODES = {
    "flags": FLAG_FIELDS,
    # SE13 真板流程：只清 DEVICE_SN，保留 SN / MAC0 / MAC1 / 产品字段 / DTS_TYPE
    "device_sn": ["DEVICE_SN"],
    "identity": IDENTITY_FIELDS,
    "product": PRODUCT_FIELDS,
    "all": [f for f in FIELDS],
}

DESTRUCTIVE_MODES = {"device_sn", "identity", "product", "all"}

BACKUP_DIR_LOCAL = ROOT / "backups" / "oem"
BACKUP_DIR_DEVICE = "/data/oem_backup"


def _now_tag() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _read_oemconfig(ssh: SSHClient) -> dict:
    out, _, code = ssh.exec_cmd(
        "/usr/sbin/read_oem.sh >/dev/null 2>&1; "
        "test -s /factory/OEMconfig.ini && cat /factory/OEMconfig.ini",
        timeout=20, sudo=True, sudo_password="linaro")
    fields = {}
    for line in (out or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("["):
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            fields[k.strip()] = v.strip()
    return {"ok": bool(code == 0 and fields), "fields": fields,
            "raw": out or "", "exit": code}


def _backup(ssh: SSHClient, ip: str, line: str, remote_dir: str,
            local_dir: Path, lock: bool = False) -> dict:
    local_dir.mkdir(parents=True, exist_ok=True)
    tag = _now_tag()
    remote_path = f"{remote_dir}/{line}_{ip}_{tag}.bin"
    quoted = shlex.quote(remote_path)
    _dd = (f"mkdir -p {shlex.quote(remote_dir)} && "
           f"dd if=/dev/mmcblk0boot1 of={quoted} bs={OEM_BLOCK_SIZE} count=1 "
           f"conv=fsync 2>/dev/null && chmod 644 {quoted}")
    # lock=True：与其它实例/会话对同一块板的 OEM 写操作串行化。
    # 用设备端 flock，避免两个 clear 在“备份-清零”之间交错，导致备份
    # 捕获到别人已清零的块（C-02 实测踩到过）。
    cmd = (f"flock -w 30 /tmp/oem_clear.lock -c {shlex.quote(_dd)}"
           if lock else _dd)
    out, err, code = ssh.exec_cmd(cmd, timeout=20, sudo=True,
                                  sudo_password="linaro")
    if code != 0:
        return {"ok": False, "error": f"设备端备份失败: {err or out}"}

    # 同时把非 OEM 区（0x200 之后）不动；只取 512B
    local_path = local_dir / f"{line}_{ip}_{tag}.bin"
    sftp = ssh.open_sftp()
    if not sftp:
        return {"ok": False, "error": "SFTP 不可用，无法取回备份"}
    try:
        sftp.get(remote_path, str(local_path))
    finally:
        sftp.close()

    size = local_path.stat().st_size
    if size != OEM_BLOCK_SIZE:
        return {"ok": False,
                "error": f"备份大小异常 {size} != {OEM_BLOCK_SIZE}"}
    # 记录备份中的字段快照：破坏性清除前必须确认备份里仍有可恢复的身份/产品值。
    snapshot = {}
    try:
        raw = local_path.read_bytes()
        for name, (off, length) in FIELDS.items():
            val = raw[off:off + length].split(b"\x00", 1)[0]
            snapshot[name] = val.decode("ascii", "ignore").strip()
    except OSError:
        snapshot = {}
    return {"ok": True, "remote": remote_path,
            "local": str(local_path), "size": size,
            "fields": snapshot}


def _write_zeros(ssh: SSHClient, spans: list[tuple[int, int]]) -> dict:
    """解锁 force_ro → 逐段 dd 清零 → 上锁 → read_oem.sh 刷新。"""
    parts = ["echo 0 > /sys/block/mmcblk0boot1/force_ro || exit 1"]
    for off, length in spans:
        parts.append(
            f"dd if=/dev/zero of=/dev/mmcblk0boot1 bs=1 count={length} "
            f"seek={off} conv=notrunc 2>/dev/null || exit 1")
    parts.append("echo 1 > /sys/block/mmcblk0boot1/force_ro")
    parts.append("/usr/sbin/read_oem.sh >/dev/null 2>&1; true")
    cmd = "bash -c " + shlex.quote("; ".join(parts))
    out, err, code = ssh.exec_cmd(cmd, timeout=40, sudo=True,
                                  sudo_password="linaro")
    return {"ok": code == 0, "stdout": out, "stderr": err, "exit": code}


def _backup_and_clear(ssh: SSHClient, ip: str, line: str, remote_dir: str,
                      spans: list[tuple[int, int]], expected_sn: str = "",
                      require_sn: bool = False) -> dict:
    """在同一设备端 flock 内完成「原始 512B 备份 → 校验 → 清零 → 刷新」。

    C-02 实测：两个实例的备份/清零交错时，备份文件可能捕获到对手已清零的块，
    restore 无法恢复身份。串行化后备份必然是“清零前”的状态。

    额外保护（require_sn=True，用于 identity/all）：
    - 备份里 0x20 处 DEVICE_SN 为空 → 直接中止，不写盘（exit 21）；
    - 备份里 DEVICE_SN 与调用方清零前读到的 expected_sn 不一致 → 中止（exit 22），
      说明备份不是本次清零前的状态（并发/陈旧），避免“备份不可恢复”仍继续写。
    """
    tag = _now_tag()
    remote_path = f"{remote_dir}/{line}_{ip}_{tag}.bin"
    inner = [f"mkdir -p {shlex.quote(remote_dir)}",
             f"dd if=/dev/mmcblk0boot1 of={shlex.quote(remote_path)} "
             f"bs={OEM_BLOCK_SIZE} count=1 conv=fsync 2>/dev/null || exit 11",
             f"chmod 644 {shlex.quote(remote_path)}"]
    if require_sn:
        # 从备份里取 DEVICE_SN（offset 32, len 32），去 NUL 后判空/比对
        inner.append(
            f"sn=$(dd if={shlex.quote(remote_path)} bs=1 skip=32 count=32 "
            f"2>/dev/null | tr -d '\\000')")
        inner.append('[ -n "$sn" ] || exit 21')
        if expected_sn:
            inner.append(
                f'[ "$sn" = {shlex.quote(expected_sn)} ] || exit 22')
    inner += ["echo 0 > /sys/block/mmcblk0boot1/force_ro || exit 12"]
    for off, length in spans:
        inner.append(f"dd if=/dev/zero of=/dev/mmcblk0boot1 bs=1 "
                     f"count={length} seek={off} conv=notrunc 2>/dev/null || "
                     f"{{ echo 1 > /sys/block/mmcblk0boot1/force_ro; exit 13; }}")
    inner += ["echo 1 > /sys/block/mmcblk0boot1/force_ro",
              "/usr/sbin/read_oem.sh >/dev/null 2>&1; true"]
    script = "; ".join(inner)
    cmd = (f"flock -w 30 /tmp/oem_clear.lock -c {shlex.quote(script)}")
    out, err, code = ssh.exec_cmd(cmd, timeout=60, sudo=True,
                                  sudo_password="linaro")
    return {"ok": code == 0, "remote": remote_path, "exit": code,
            "stdout": out, "stderr": err}


def _fetch_backup(ssh: SSHClient, remote_path: str, ip: str, line: str,
                  local_dir: Path) -> dict:
    """把设备端备份取回本地并解析字段快照。"""
    local_dir.mkdir(parents=True, exist_ok=True)
    local_path = local_dir / Path(remote_path).name
    sftp = ssh.open_sftp()
    if not sftp:
        return {"ok": False, "error": "SFTP 不可用，无法取回备份"}
    try:
        sftp.get(remote_path, str(local_path))
    except Exception as e:
        return {"ok": False, "error": f"取回备份失败: {e}"}
    finally:
        sftp.close()
    size = local_path.stat().st_size
    if size != OEM_BLOCK_SIZE:
        return {"ok": False,
                "error": f"备份大小异常 {size} != {OEM_BLOCK_SIZE}"}
    snapshot = {}
    try:
        raw = local_path.read_bytes()
        for name, (off, length) in FIELDS.items():
            val = raw[off:off + length].split(b"\x00", 1)[0]
            snapshot[name] = val.decode("ascii", "ignore").strip()
    except OSError:
        snapshot = {}
    return {"ok": True, "remote": remote_path, "local": str(local_path),
            "size": size, "fields": snapshot}


def _verify_cleared(after: dict, cleared_fields: list[str]) -> dict:
    problems = []
    for name in cleared_fields:
        raw = str(after["fields"].get(name, "")).strip()
        normalized = raw.lower().replace("0x", "")
        if name in ("INTERFACE_FLAG", "AGING_FLAG", "CONSOLE_FLAG",
                    "PHY_LED_FLAG", "PRODUCT_TYPE"):
            if normalized not in ("", "0", "00", "000", "0000"):
                problems.append(f"{name}={raw}")
            continue
        if raw and set(normalized) != {"0"}:
            problems.append(f"{name}={raw}")
    return {"ok": not problems, "problems": problems}


def cmd_show(args) -> int:
    ssh = SSHClient()
    try:
        if not ssh.connect(args.ip, user=args.user, password=args.password,
                           port=args.port, timeout=args.timeout):
            print(json.dumps({"ok": False, "error": f"SSH 连接 {args.ip} 失败"},
                             ensure_ascii=False))
            return 2
        oem = _read_oemconfig(ssh)
        print(json.dumps({"ok": oem["ok"], "ip": args.ip,
                          "fields": oem["fields"]}, ensure_ascii=False,
                         indent=2))
        return 0 if oem["ok"] else 3
    finally:
        ssh.close()


def cmd_backup(args) -> int:
    ssh = SSHClient()
    try:
        if not ssh.connect(args.ip, user=args.user, password=args.password,
                           port=args.port, timeout=args.timeout):
            print(json.dumps({"ok": False, "error": f"SSH 连接 {args.ip} 失败"},
                             ensure_ascii=False))
            return 2
        before = _read_oemconfig(ssh)
        result = _backup(ssh, args.ip, args.line, args.remote_dir,
                         Path(args.local_dir))
        result["oem"] = before["fields"]
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 4
    finally:
        ssh.close()


def cmd_clear(args) -> int:
    mode = args.fields
    if mode not in MODES:
        print(json.dumps({"ok": False,
                          "error": f"--fields 必须是 {sorted(MODES)} 之一"},
                         ensure_ascii=False))
        return 2
    target_fields = MODES[mode]
    if mode in DESTRUCTIVE_MODES and not args.yes:
        print(json.dumps({
            "ok": False,
            "error": (f"--fields {mode} 是破坏性操作（{', '.join(target_fields)}），"
                      "会清掉板端身份/产品字段。确认风险后加 --yes 重跑；"
                      "先执行 backup 子命令。"),
        }, ensure_ascii=False, indent=2))
        return 2
    if mode == "all" and not args.force:
        print(json.dumps({
            "ok": False,
            "error": "--fields all 会清零整块 OEM（含 DTS_TYPE，可能导致无法启动），"
                     "必须再加 --force",
        }, ensure_ascii=False, indent=2))
        return 2

    ssh = SSHClient()
    try:
        if not ssh.connect(args.ip, user=args.user, password=args.password,
                           port=args.port, timeout=args.timeout):
            print(json.dumps({"ok": False, "error": f"SSH 连接 {args.ip} 失败"},
                             ensure_ascii=False))
            return 2
        before = _read_oemconfig(ssh)
        if not before["ok"]:
            print(json.dumps({"ok": False,
                              "error": "读取 OEMconfig.ini 失败，拒绝在无法回读的板子上写 OEM",
                              "detail": before["raw"][:400]},
                             ensure_ascii=False, indent=2))
            return 3

        # 相邻字段合并成一段，减少 dd 次数
        spans = sorted(FIELDS[name] for name in target_fields)
        merged: list[list[int]] = []
        for off, length in spans:
            if merged and merged[-1][0] + merged[-1][1] == off:
                merged[-1][1] += length
            else:
                merged.append([off, length])

        expected_sn = str(before["fields"].get("DEVICE_SN") or "").strip()
        require_sn = mode in ("identity", "all")

        if args.no_backup:
            write = _write_zeros(ssh, [(o, l) for o, l in merged])
            backup = None
        else:
            # 原子化：备份 + 校验 + 清零 在同一 flock 内完成。
            atomic = _backup_and_clear(
                ssh, args.ip, args.line, args.remote_dir,
                [(o, l) for o, l in merged],
                expected_sn=expected_sn, require_sn=require_sn)
            if not atomic.get("ok"):
                code = atomic.get("exit")
                hint = {
                    21: "备份中 DEVICE_SN 为空：板卡身份已空或存在并发清写，"
                        "已中止且未写盘；请先确认/恢复身份",
                    22: f"备份中 DEVICE_SN 与清零前读到的 {expected_sn or '(空)'} 不一致："
                        "疑似并发清写，已中止且未写盘",
                }.get(code, f"原子备份+清零失败（exit={code}）："
                            f"{(atomic.get('stderr') or '')[:200]}")
                print(json.dumps({"ok": False, "error": hint,
                                  "atomic": atomic,
                                  "before": before["fields"]},
                                 ensure_ascii=False, indent=2))
                return 4
            backup = _fetch_backup(ssh, atomic["remote"], args.ip, args.line,
                                   Path(args.local_dir))
            if not backup.get("ok"):
                # 写已发生但备份没取回：仍然给出明确告警，备份在设备端保留
                print(json.dumps({"ok": False,
                                  "error": "清零已执行，但备份取回失败（设备端备份仍在）",
                                  "atomic": atomic, "backup": backup},
                                 ensure_ascii=False, indent=2))
                return 5
            snap = backup.get("fields") or {}
            if require_sn and expected_sn and snap.get("DEVICE_SN") != expected_sn:
                print(json.dumps({
                    "ok": False,
                    "error": ("备份快照 DEVICE_SN 与清零前不一致（并发写），"
                              "备份可能不可恢复，请立即用更早的手工备份 restore"),
                    "backup": backup, "before": before["fields"],
                }, ensure_ascii=False, indent=2))
                return 6
            write = {"ok": True, "exit": 0}

        after = _read_oemconfig(ssh)
        verify = _verify_cleared(after, target_fields)
        result = {
            "ok": bool(write["ok"] and after["ok"] and verify["ok"]),
            "ip": args.ip, "line": args.line, "mode": mode,
            "cleared_fields": target_fields,
            "ranges": merged,
            "before": before["fields"],
            "after": after["fields"],
            "verify": verify,
            "backup": backup,
            "write_exit": write["exit"],
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 5
    finally:
        ssh.close()


def cmd_restore(args) -> int:
    local = Path(args.file)
    if not local.is_file():
        print(json.dumps({"ok": False, "error": f"备份文件不存在: {local}"},
                         ensure_ascii=False))
        return 2
    if local.stat().st_size != OEM_BLOCK_SIZE:
        print(json.dumps({"ok": False,
                          "error": (f"备份大小 {local.stat().st_size} != "
                                    f"{OEM_BLOCK_SIZE}，拒绝写入")},
                         ensure_ascii=False))
        return 2
    if not args.yes:
        print(json.dumps({"ok": False,
                          "error": "restore 会覆盖当前 OEM 区，请加 --yes"},
                         ensure_ascii=False))
        return 2

    ssh = SSHClient()
    try:
        if not ssh.connect(args.ip, user=args.user, password=args.password,
                           port=args.port, timeout=args.timeout):
            print(json.dumps({"ok": False, "error": f"SSH 连接 {args.ip} 失败"},
                             ensure_ascii=False))
            return 2
        # 先备份当前状态，再上传恢复文件
        pre = _backup(ssh, args.ip, args.line, args.remote_dir,
                      Path(args.local_dir))
        remote = f"/tmp/oem_restore_{_now_tag()}.bin"
        sftp = ssh.open_sftp()
        if not sftp:
            print(json.dumps({"ok": False, "error": "SFTP 不可用"},
                             ensure_ascii=False))
            return 2
        try:
            sftp.put(str(local), remote)
        finally:
            sftp.close()
        inner = ("echo 0 > /sys/block/mmcblk0boot1/force_ro; "
                 "dd if=" + remote + " of=/dev/mmcblk0boot1 bs=" +
                 str(OEM_BLOCK_SIZE) + " count=1 conv=notrunc 2>/dev/null; rc=$?; "
                 "echo 1 > /sys/block/mmcblk0boot1/force_ro; "
                 "/usr/sbin/read_oem.sh >/dev/null 2>&1; exit $rc")
        cmd = ("flock -w 30 /tmp/oem_clear.lock -c " + shlex.quote(inner))
        out, err, code = ssh.exec_cmd(cmd, timeout=40, sudo=True,
                                      sudo_password="linaro")
        after = _read_oemconfig(ssh)
        print(json.dumps({"ok": code == 0 and after["ok"],
                          "ip": args.ip, "file": str(local),
                          "pre_restore_backup": pre,
                          "after": after["fields"],
                          "exit": code, "stderr": err[:200]},
                         ensure_ascii=False, indent=2))
        return 0 if code == 0 and after["ok"] else 5
    finally:
        ssh.close()


_ATFT_MAGIC_HEX = "54465441"   # U-Boot magic 0x41544654 的小端落盘字节 = "TFTA"


def cmd_autotftp(args) -> int:
    """查看/设置/清除 U-Boot 自动 TFTP 完成标记（boot1 block1 的 ATFT）。"""
    ssh = SSHClient()
    action = "clear" if args.clear else ("set" if args.set else "show")
    try:
        if not ssh.connect(args.ip, user=args.user, password=args.password,
                           port=args.port, timeout=args.timeout):
            print(json.dumps({"ok": False, "error": f"SSH 连接 {args.ip} 失败"},
                             ensure_ascii=False))
            return 2

        def _read() -> str:
            out, _, _ = ssh.exec_cmd(
                "dd if=/dev/mmcblk0boot1 bs=512 skip=1 count=1 2>/dev/null | xxd -l 8",
                timeout=20, sudo=True, sudo_password="linaro")
            return " ".join((out or "").split())

        before = _read()
        if action == "show":
            state = "set" if _ATFT_MAGIC_HEX in before.replace(" ", "") else "clear"
            print(json.dumps({"ok": True, "ip": args.ip, "action": "show",
                              "marker": before, "state": state,
                              "meaning": ("已置位：重启会跳过自动刷机" if state == "set"
                                          else "已清除：重启会尝试自动刷机")},
                             ensure_ascii=False, indent=2))
            return 0
        if not args.yes:
            print(json.dumps({"ok": False, "error": "clear/set 需要 --yes 确认"},
                             ensure_ascii=False))
            return 4
        if action == "clear":
            inner = ("echo 0 > /sys/block/mmcblk0boot1/force_ro; "
                     "dd if=/dev/zero of=/dev/mmcblk0boot1 bs=512 seek=1 count=1 conv=notrunc 2>/dev/null; "
                     "sync; echo 1 > /sys/block/mmcblk0boot1/force_ro")
        else:
            inner = ("echo 0 > /sys/block/mmcblk0boot1/force_ro; "
                     "printf TFTA | dd of=/dev/mmcblk0boot1 bs=512 seek=1 count=1 conv=notrunc 2>/dev/null; "
                     "sync; echo 1 > /sys/block/mmcblk0boot1/force_ro")
        _, err, code = ssh.exec_cmd(inner, timeout=30, sudo=True,
                                    sudo_password="linaro")
        after = _read()
        has = _ATFT_MAGIC_HEX in after.replace(" ", "")
        ok = code == 0 and ((action == "clear" and not has) or (action == "set" and has))
        print(json.dumps({"ok": ok, "ip": args.ip, "action": action,
                          "before": before, "after": after, "exit": code,
                          "stderr": (err or "")[:120]},
                         ensure_ascii=False, indent=2))
        return 0 if ok else 5
    finally:
        ssh.close()


DEVICE_SN_OFFSET = 0x020
DEVICE_SN_LEN = 32
# 板端 /usr/sbin/read_oem.sh 只按 count=17 读 DEVICE_SN；写入超过 17 字节
# 会被回读截断，导致“写入成功但校验失败”。平台 SN 固定 17 字节。
DEVICE_SN_VALUE_MAX = 17
_DEVICE_SN_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,32}$")


def patch_device_sn_block(block: bytes, value: str) -> tuple[bytes, dict]:
    """只替换 512B OEM 块 0x020 起 32 字节 DEVICE_SN，其余字节逐字节保持。"""
    if len(block) != OEM_BLOCK_SIZE:
        raise ValueError(
            f"OEM 块长度应为 {OEM_BLOCK_SIZE}，实际 {len(block)}")
    val = str(value or "").strip()
    try:
        raw = val.encode("ascii")
    except UnicodeEncodeError:
        raise ValueError(f"DEVICE_SN 必须是 ASCII: {val!r}")
    if not val or len(raw) > DEVICE_SN_VALUE_MAX or not _DEVICE_SN_RE.fullmatch(val):
        raise ValueError(
            f"DEVICE_SN 非法: {val!r}（1~{DEVICE_SN_VALUE_MAX} 位字母、数字、"
            "下划线、连字符、点；板端 read_oem.sh 只读 17 字节）")
    old_raw = bytes(block[DEVICE_SN_OFFSET:DEVICE_SN_OFFSET + DEVICE_SN_LEN])
    old_val = old_raw.split(b"\x00", 1)[0].decode("ascii", "ignore").strip()
    new_raw = raw.ljust(DEVICE_SN_LEN, b"\x00")
    patched = bytearray(block)
    patched[DEVICE_SN_OFFSET:DEVICE_SN_OFFSET + DEVICE_SN_LEN] = new_raw
    patched_bytes = bytes(patched)
    diff = {
        "offset": f"0x{DEVICE_SN_OFFSET:03x}",
        "length": DEVICE_SN_LEN,
        "old": old_val,
        "new": val,
        "changed": patched_bytes != bytes(block),
        "new_field_hex": new_raw.hex(),
    }
    return patched_bytes, diff


def _read_boot1_block(ssh: SSHClient) -> bytes:
    """读取 boot1 前 512 字节 OEM 块（xxd 十六进制）。"""
    out, err, code = ssh.exec_cmd(
        "dd if=/dev/mmcblk0boot1 bs=512 count=1 2>/dev/null | "
        "xxd -p -c 512",
        timeout=20, sudo=True, sudo_password="linaro")
    text = "".join((out or "").split())
    if code != 0 or len(text) != OEM_BLOCK_SIZE * 2:
        raise RuntimeError(
            f"读取 boot1 512B 失败（exit={code}，"
            f"len={len(text) // 2}B）: {(err or '')[:120]}")
    try:
        return bytes.fromhex(text)
    except ValueError as e:
        raise RuntimeError(f"boot1 数据解析失败: {e}")


def _sftp_put_bytes(ssh: SSHClient, data: bytes, remote_path: str) -> None:
    """把字节写到 DUT 临时文件（用于写入 patch 或本地备份回传）。"""
    fd, tmp = tempfile.mkstemp(prefix="oem_set_sn_", suffix=".bin")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        sftp = ssh.open_sftp()
        if not sftp:
            raise RuntimeError("SFTP 不可用")
        try:
            sftp.put(tmp, remote_path)
        finally:
            sftp.close()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _write_boot1_block(ssh: SSHClient, remote_path: str,
                       timeout: int = 60) -> dict:
    """解锁 force_ro → 把 remote_path 的 512B 写到 boot1 block0 → 上锁。"""
    inner = (
        "echo 0 > /sys/block/mmcblk0boot1/force_ro || exit 1; "
        f"dd if={shlex.quote(remote_path)} of=/dev/mmcblk0boot1 "
        f"bs={OEM_BLOCK_SIZE} count=1 conv=notrunc 2>/dev/null; rc=$?; "
        "echo 1 > /sys/block/mmcblk0boot1/force_ro; "
        "/usr/sbin/read_oem.sh >/dev/null 2>&1; exit $rc")
    cmd = "flock -w 30 /tmp/oem_clear.lock -c " + shlex.quote(inner)
    out, err, code = ssh.exec_cmd(cmd, timeout=timeout, sudo=True,
                                  sudo_password="linaro")
    return {"ok": code == 0, "exit": code,
            "stdout": (out or "")[:200], "stderr": (err or "")[:200]}


def _restore_from_backup(ssh: SSHClient, backup: dict) -> dict:
    """回读校验失败时自动恢复：优先用 DUT 端备份，失败再上传本地备份。"""
    expected = str((backup.get("fields") or {}).get("DEVICE_SN") or "").strip()
    remote = str(backup.get("remote") or "")
    local = str(backup.get("local") or "")
    attempts = []
    if remote:
        r = _write_boot1_block(ssh, remote)
        after = _read_oemconfig(ssh)
        got = str((after.get("fields") or {}).get("DEVICE_SN") or "").strip()
        ok = bool(r.get("ok") and after.get("ok")
                  and (not expected or got == expected))
        attempts.append({"source": "dut", "path": remote, "write": r,
                         "after_device_sn": got, "ok": ok})
        if ok:
            return {"ok": True, "source": "dut", "path": remote,
                    "after": after.get("fields") or {}, "attempts": attempts}
    if local and Path(local).is_file():
        data = Path(local).read_bytes()
        remote_tmp = f"/tmp/oem_restore_{_now_tag()}.bin"
        try:
            _sftp_put_bytes(ssh, data, remote_tmp)
            r = _write_boot1_block(ssh, remote_tmp)
            after = _read_oemconfig(ssh)
            got = str((after.get("fields") or {}).get("DEVICE_SN") or "").strip()
            ok = bool(r.get("ok") and after.get("ok")
                      and (not expected or got == expected))
            attempts.append({"source": "local", "path": remote_tmp, "write": r,
                             "after_device_sn": got, "ok": ok})
            if ok:
                return {"ok": True, "source": "local", "path": remote_tmp,
                        "after": after.get("fields") or {},
                        "attempts": attempts}
        except Exception as e:
            attempts.append({"source": "local", "ok": False, "error": str(e)})
    return {"ok": False, "attempts": attempts}


def _host_lock_path() -> str:
    """主机侧串行锁路径：按 uid 隔离，避免 /tmp 旧文件属主不同导致 EACCES。"""
    override = os.environ.get("OEM_CLEAR_LOCK")
    if override:
        return override
    uid = os.getuid()
    for base in ("/run/lock", "/tmp"):
        try:
            if os.path.isdir(base) and os.access(base, os.W_OK | os.X_OK):
                return f"{base}/oem_clear_{uid}.lock"
        except OSError:
            continue
    return f"/tmp/oem_clear_{uid}.lock"


def _acquire_host_lock(wait_seconds: float = 60.0):
    """获取主机侧 set-device-sn 串行锁。

    返回 (fh, error)：
    - 成功：fh 已加独占锁；error=""
    - 锁文件不可用（EACCES/只读等）：fh=None, error=None（退回 DUT 端 flock，不阻塞）
    - 等待超时仍被其他进程占用：fh=None, error="...60s 内未获得锁"
    """
    import fcntl as _fcntl
    import time as _time
    path = _host_lock_path()
    try:
        # 清理自己名下的 stale lock：文件属主是自己但权限被收紧时尽力修正
        try:
            st = os.stat(path)
            if st.st_uid == os.getuid():
                os.chmod(path, 0o666)
        except OSError:
            pass
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o666)
        try:
            os.fchmod(fd, 0o666)
        except OSError:
            pass
        fh = os.fdopen(fd, "r+")
    except OSError:
        return None, None
    deadline = _time.time() + max(1.0, float(wait_seconds))
    while _time.time() < deadline:
        try:
            _fcntl.flock(fh, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
            return fh, ""
        except BlockingIOError:
            _time.sleep(0.5)
        except OSError:
            _time.sleep(0.5)
    try:
        fh.close()
    except Exception:
        pass
    return None, "另一个 set-device-sn 正在执行，60s 内未获得锁"


def set_device_sn_result(ip: str, value: str, line: str = "SE13", *,
                         yes: bool = False, dry_run: bool = False,
                         user: str = "linaro", password: str = "linaro",
                         port: int = 22, timeout: int = 10,
                         local_dir=None, remote_dir: str = "",
                         ) -> tuple[int, dict]:
    """主机侧串行化包装：同一台产测主机上只允许一个 set-device-sn 在跑。

    锁文件按 uid 隔离（/run/lock/oem_clear_<uid>.lock，不可用则 /tmp/...），
    0o666 创建；创建/打开失败（EACCES 等）时退回 DUT 端 flock，不阻塞任务。
    锁覆盖 backup→write→readback→restore 全程。
    """
    fh, lock_err = _acquire_host_lock()
    if lock_err:
        return 2, {"ok": False, "error": lock_err}
    try:
        rc, result = _set_device_sn_result_locked(
            ip, value, line, yes=yes, dry_run=dry_run, user=user,
            password=password, port=port, timeout=timeout,
            local_dir=local_dir, remote_dir=remote_dir)
        if fh is None and isinstance(result, dict):
            # 主机锁不可用：DUT 端 per-command flock 仍生效
            result = dict(result)
            result["host_lock"] = "degraded_dut_flock"
        return rc, result
    finally:
        if fh is not None:
            try:
                import fcntl as _fcntl
                _fcntl.flock(fh, _fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                fh.close()
            except Exception:
                pass


def _set_device_sn_result_locked(ip: str, value: str, line: str = "SE13", *,
                         yes: bool = False, dry_run: bool = False,
                         user: str = "linaro", password: str = "linaro",
                         port: int = 22, timeout: int = 10,
                         local_dir=None, remote_dir: str = "",
                         ) -> tuple[int, dict]:
    """执行 set-device-sn，返回 (exit_code, result_dict)，不打印。

    流程：读 512B boot1 → 本地+DUT 备份 → 只改 0x020 起 32 字节 DEVICE_SN
    → 解锁 force_ro 写 block0 → 上锁 → read_oem.sh 回读校验 → 失败自动 restore。
    """
    val = str(value or "").strip()
    line = str(line or "SE13").upper()
    if line not in ("SE13", "SM13"):
        return 2, {"ok": False,
                   "error": f"--line 仅支持 SE13 / SM13（收到 {line}）"}
    try:
        raw_val = val.encode("ascii")
    except UnicodeEncodeError:
        raw_val = b""
    if (not val or len(raw_val) > DEVICE_SN_VALUE_MAX
            or not _DEVICE_SN_RE.fullmatch(val)):
        return 2, {
            "ok": False,
            "error": (f"DEVICE_SN 非法: {val!r}"
                      f"（1~{DEVICE_SN_VALUE_MAX} 位字母、数字、下划线、"
                      "连字符、点；read_oem.sh 只读 17 字节）"),
        }

    if dry_run:
        # 安全约束：dry-run 不连接板卡，只打印将写入的 512B 字段差异。
        field = raw_val.ljust(DEVICE_SN_LEN, b"\x00")
        return 0, {
            "ok": True, "dry_run": True, "ip": ip, "line": line,
            "mode": "set-device-sn",
            "offset": f"0x{DEVICE_SN_OFFSET:03x}",
            "length": DEVICE_SN_LEN,
            "value": val,
            "new_field_hex": field.hex(),
            "note": ("dry-run：不连接板卡；仅将 boot1 0x020 起 32 字节 "
                     f"DEVICE_SN 改为 {val}，其余字节保持"),
        }

    if not yes:
        return 2, {
            "ok": False,
            "error": ("set-device-sn 会改写 boot1 DEVICE_SN，确认后加 --yes；"
                      "预览用 --dry-run"),
        }

    local_path = Path(local_dir) if local_dir else BACKUP_DIR_LOCAL
    remote_path = str(remote_dir or BACKUP_DIR_DEVICE)
    ssh = SSHClient()
    try:
        if not ssh.connect(ip, user=user, password=password,
                           port=port, timeout=timeout):
            return 2, {"ok": False, "error": f"SSH 连接 {ip} 失败"}
        try:
            before_block = _read_boot1_block(ssh)
        except Exception as e:
            return 3, {"ok": False, "error": str(e)}

        # 本地 + DUT 备份；备份失败直接退出，绝不写盘
        try:
            backup = _backup(ssh, ip, line, remote_path, local_path, lock=True)
        except Exception as e:
            backup = {"ok": False, "error": f"备份异常: {e}"}
        if not backup.get("ok"):
            return 4, {
                "ok": False,
                "error": f"备份失败，拒绝写 boot1: {backup.get('error') or backup}",
                "backup": backup,
            }

        # 以备份文件为基准做 patch（保证备份与写入基线一致，restore 可逐字节恢复）
        base_block = before_block
        try:
            local_backup = str(backup.get("local") or "")
            if local_backup and Path(local_backup).is_file():
                raw_backup = Path(local_backup).read_bytes()
                if len(raw_backup) == OEM_BLOCK_SIZE:
                    base_block = raw_backup
        except Exception:
            pass
        try:
            patched, diff = patch_device_sn_block(base_block, val)
        except Exception as e:
            return 2, {"ok": False, "error": str(e), "backup": backup}

        remote_tmp = f"/tmp/oem_set_device_sn_{_now_tag()}.bin"
        try:
            _sftp_put_bytes(ssh, patched, remote_tmp)
        except Exception as e:
            return 5, {
                "ok": False,
                "error": f"上传 patched 512B 失败，未写盘: {e}",
                "backup": backup,
            }

        write = _write_boot1_block(ssh, remote_tmp)
        after = _read_oemconfig(ssh)
        got = str((after.get("fields") or {}).get("DEVICE_SN") or "").strip()
        ok = bool(write.get("ok") and after.get("ok") and got == val)
        restore = None
        restored = False
        if not ok:
            restore = _restore_from_backup(ssh, backup)
            restored = bool(restore.get("ok"))
        result = {
            "ok": ok, "ip": ip, "line": line, "mode": "set-device-sn",
            "offset": diff["offset"], "length": diff["length"],
            "before": {"device_sn": diff["old"]},
            "after": {"device_sn": got},
            "diff": diff,
            "backup": backup,
            "write": write,
            "restored": restored,
            "restore": restore,
        }
        if not ok:
            result["error"] = (
                f"回读 DEVICE_SN 校验失败（期望 {val}，实际 {got or '空'}）"
                + ("，已自动 restore 备份" if restored
                   else "，自动 restore 失败，请人工恢复"))
        return (0 if ok else 6), result
    finally:
        try:
            ssh.close()
        except Exception:
            pass


def cmd_set_device_sn(args) -> int:
    """CLI 包装：只改 boot1 0x020 的 DEVICE_SN。"""
    rc, result = set_device_sn_result(
        ip=args.ip, value=getattr(args, "value", ""),
        line=getattr(args, "line", "SE13"),
        yes=bool(getattr(args, "yes", False)),
        dry_run=bool(getattr(args, "dry_run", False)),
        user=args.user, password=args.password, port=args.port,
        timeout=args.timeout, local_dir=args.local_dir,
        remote_dir=args.remote_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return rc


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="CV84X6 OEM 区清除/备份/恢复")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--ip", required=True, help="DUT 局域网 IP（如 192.168.1.9）")
        sp.add_argument("--port", type=int, default=22)
        sp.add_argument("--user", default="linaro")
        sp.add_argument("--password", default="linaro")
        sp.add_argument("--timeout", type=int, default=10)
        sp.add_argument("--line", default="SE13", choices=["SE13", "SM13", "EVB"],
                        help="产品线，仅用于备份文件名")
        sp.add_argument("--local-dir", default=str(BACKUP_DIR_LOCAL))
        sp.add_argument("--remote-dir", default=BACKUP_DIR_DEVICE)

    sp = sub.add_parser("show", help="打印板上 OEMconfig.ini")
    common(sp)
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("backup", help="备份 512B OEM 块到本地+DUT")
    common(sp)
    sp.set_defaults(func=cmd_backup)

    sp = sub.add_parser("clear", help="清除 OEM 字段")
    common(sp)
    sp.add_argument("--fields", default="flags", choices=sorted(MODES),
                    help="flags=只清测试标志（安全，默认）；identity=SN/DEVICE_SN/MAC；"
                         "product=产品字段含 DTS_TYPE；all=整块清零")
    sp.add_argument("--yes", action="store_true", help="确认破坏性操作")
    sp.add_argument("--force", action="store_true", help="all 模式二次确认")
    sp.add_argument("--no-backup", action="store_true",
                    help="跳过备份（不建议，仅限已知可恢复场景）")
    sp.set_defaults(func=cmd_clear)

    sp = sub.add_parser("restore", help="从备份恢复 OEM 区")
    common(sp)
    sp.add_argument("--file", required=True, help="本地 512B 备份文件")
    sp.add_argument("--yes", action="store_true")
    sp.set_defaults(func=cmd_restore)

    sp = sub.add_parser(
        "autotftp",
        help="查看/设置/清除 U-Boot 自动 TFTP 完成标记（boot1 block1 的 ATFT）")
    common(sp)
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--clear", action="store_true",
                   help="清除标记（下次重启会尝试自动刷机）")
    g.add_argument("--set", action="store_true",
                   help="置位标记（跳过自动刷机）")
    sp.add_argument("--yes", action="store_true", help="clear/set 需要确认")
    sp.set_defaults(func=cmd_autotftp)

    sp = sub.add_parser(
        "set-device-sn",
        help="只改 boot1 0x020 的 DEVICE_SN（返工 reburn；先备份，失败自动 restore）")
    common(sp)
    sp.add_argument("--value", required=True,
                    help=("新的 DEVICE_SN（1~17 位字母/数字/下划线/连字符/点；"
                          "板端 read_oem.sh 只读 17 字节）"))
    sp.add_argument("--dry-run", action="store_true",
                    help="只打印将写入的 0x020 字段差异，不连接板卡")
    sp.add_argument("--yes", action="store_true",
                    help="确认改写 boot1（不加则拒绝写入）")
    sp.set_defaults(func=cmd_set_device_sn)
    return p


def main() -> int:
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
