"""返工 P1 第 3 批：scripts/oem_clear.py set-device-sn 单测（mock ssh，不连真板）。

覆盖：
- patch_device_sn_block 只改 0x020 起 32 字节，其余字节逐字节保持；
- 正常 patch：读 512B → 本地+DUT 备份 → 写 block0 → read_oem.sh 回读；
- 备份失败直接退出，不写 boot1；
- 回读不一致自动 restore 备份；
- --dry-run 不连板、不实例化 SSHClient，且未 --yes 拒绝写。
"""
from __future__ import annotations

import base64
import json
import re
import shlex
from pathlib import Path

import pytest

from scripts import oem_clear as oc

INITIAL_SN = "OLD_DEVICE_000001"
NEW_SN = "NEW_DEVICE_000002"


def _make_block(device_sn: str = INITIAL_SN, sn: str = "SN0-BOARD") -> bytes:
    block = bytearray(512)
    # 非 DEVICE_SN 区域写入可识别的非零字节，便于断言“其余字节保持”
    for i in range(512):
        block[i] = (i * 7 + 3) & 0xFF
    block[0x00:0x20] = sn.encode("ascii").ljust(32, b"\x00")
    block[0x20:0x40] = device_sn.encode("ascii").ljust(32, b"\x00")
    # MAC0 / MAC1 区域给确定值
    block[0x40:0x46] = bytes.fromhex("e0a509031214")
    block[0x50:0x56] = bytes.fromhex("e0a509031314")
    return bytes(block)


def _ini_from_block(block: bytes) -> str:
    fields = {}
    for name, (off, length) in oc.FIELDS.items():
        raw = block[off:off + length]
        if name in ("MAC0", "MAC1"):
            fields[name] = raw[:6].hex()
        else:
            fields[name] = raw.split(b"\x00", 1)[0].decode("ascii", "ignore").strip()
    return "\n".join(f"{k} = {v}" for k, v in fields.items())


class FakeDevice:
    def __init__(self, block: bytes):
        self.block = bytes(block)
        self.fs: dict[str, bytes] = {}
        self.commands: list[str] = []
        self.fail_backup = False
        self.fail_put = False
        self.readback_override: bytes | None = None
        self._write_count = 0


class FakeSFTP:
    def __init__(self, dev: FakeDevice):
        self.dev = dev

    def put(self, local: str, remote: str):
        if self.dev.fail_put:
            raise RuntimeError("sftp put failed")
        self.dev.fs[remote] = Path(local).read_bytes()

    def get(self, remote: str, local: str):
        if remote not in self.dev.fs:
            raise FileNotFoundError(remote)
        Path(local).write_bytes(self.dev.fs[remote])

    def close(self):
        pass


class FakeSSH:
    device: FakeDevice | None = None
    instances = 0

    def __init__(self):
        type(self).instances += 1
        self.dev = None

    def connect(self, ip, user="", password="", port=22, timeout=10):
        self.dev = type(self).device
        return self.dev is not None

    def close(self):
        pass

    def open_sftp(self):
        return FakeSFTP(self.dev)

    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        dev = self.dev
        dev.commands.append(cmd)
        # 1) 读取 boot1 512B（xxd hex）
        if "xxd -p -c 512" in cmd and "dd if=/dev/mmcblk0boot1" in cmd:
            return dev.block.hex(), "", 0
        # 2) 备份：dd if=/dev/mmcblk0boot1 of=<remote>
        if "dd if=/dev/mmcblk0boot1 of=" in cmd:
            if dev.fail_backup:
                return "", "backup dd failed", 1
            m = re.search(r"of=([^\s]+)", cmd)
            path = m.group(1) if m else ""
            try:
                path = "".join(shlex.split(path))
            except ValueError:
                pass
            dev.fs[path] = bytes(dev.block)
            return "", "", 0
        # 3) 写 boot1：dd if=<remote> of=/dev/mmcblk0boot1
        if "dd if=" in cmd and "of=/dev/mmcblk0boot1" in cmd:
            m = re.search(r"if=([^\s]+)", cmd)
            path = m.group(1) if m else ""
            try:
                path = "".join(shlex.split(path))
            except ValueError:
                pass
            if path not in dev.fs:
                return "", f"missing {path}", 1
            dev._write_count += 1
            dev.block = bytes(dev.fs[path])
            if dev._write_count == 1 and dev.readback_override is not None:
                dev._pending_readback = dev.readback_override
            else:
                dev._pending_readback = None
            return "", "", 0
        # 4) read_oem.sh + OEMconfig.ini 回读
        if "read_oem.sh" in cmd and "OEMconfig.ini" in cmd:
            blk = getattr(dev, "_pending_readback", None)
            if blk is not None:
                dev._pending_readback = None
                return _ini_from_block(blk), "", 0
            return _ini_from_block(dev.block), "", 0
        return "", "", 0


@pytest.fixture
def fake_ssh(monkeypatch, tmp_path):
    dev = FakeDevice(_make_block())
    FakeSSH.device = dev
    FakeSSH.instances = 0
    monkeypatch.setattr(oc, "SSHClient", FakeSSH)
    return dev, tmp_path


def _run(monkeypatch, argv: list[str]):
    parser = oc.build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


def _capture_json(capsys) -> dict:
    out = capsys.readouterr().out.strip()
    return json.loads(out)


# ---------------------------------------------------------------- 纯函数
def test_patch_device_sn_block_only_changes_0x20_field():
    block = _make_block()
    patched, diff = oc.patch_device_sn_block(block, NEW_SN)
    assert len(patched) == 512
    assert patched[:0x20] == block[:0x20]
    assert patched[0x40:] == block[0x40:]
    assert patched[0x20:0x40] == NEW_SN.encode().ljust(32, b"\x00")
    assert diff["offset"] == "0x020"
    assert diff["length"] == 32
    assert diff["old"] == INITIAL_SN
    assert diff["new"] == NEW_SN
    assert diff["changed"] is True


def test_patch_device_sn_block_rejects_bad_value():
    block = _make_block()
    for bad in ("", "A" * 18, "A" * 33, "BAD VALUE", "价格"):
        with pytest.raises(ValueError):
            oc.patch_device_sn_block(block, bad)


def test_patch_device_sn_block_accepts_17_bytes():
    """边界：17 字节通过（真实板端 DEVICE_SN 为 17 字符），18 字节拒绝。"""
    block = _make_block()
    val17 = "HQDZTM0BFABBG0038"  # 17 字符
    assert len(val17) == 17
    patched, diff = oc.patch_device_sn_block(block, val17)
    assert diff["new"] == val17
    assert patched[0x20:0x40] == val17.encode().ljust(32, b"\x00")
    with pytest.raises(ValueError, match="17"):
        oc.patch_device_sn_block(block, val17 + "T")  # 18 字符


def test_set_device_sn_rejects_18_bytes_before_connect(monkeypatch, capsys):
    class _Boom:
        def __init__(self):
            raise AssertionError("超长 DEVICE_SN 不应连接板卡")

    monkeypatch.setattr(oc, "SSHClient", _Boom)
    rc = _run(monkeypatch, [
        "set-device-sn", "--ip", "10.0.0.9", "--line", "SM13",
        "--value", "HQDZTM0BFABBG0038T", "--yes"])
    assert rc == 2
    res = _capture_json(capsys)
    assert res["ok"] is False and "17" in res["error"]


# ---------------------------------------------------------------- 主机侧锁
def test_host_lock_path_is_per_uid_not_shared_tmp(monkeypatch):
    monkeypatch.delenv("OEM_CLEAR_LOCK", raising=False)
    path = oc._host_lock_path()
    assert path != "/tmp/oem_clear_host.lock"
    assert f"oem_clear_{oc.os.getuid()}.lock" in path
    monkeypatch.setenv("OEM_CLEAR_LOCK", "/tmp/custom.lock")
    assert oc._host_lock_path() == "/tmp/custom.lock"


def test_host_lock_eacces_degrades_to_dut_flock(monkeypatch, capsys):
    """锁文件不可创建（EACCES）时不阻塞：退回 DUT 端 flock 继续执行。"""
    def _deny(*a, **k):
        raise PermissionError("Permission denied")

    monkeypatch.setattr(oc.os, "open", _deny)
    rc = _run(monkeypatch, [
        "set-device-sn", "--ip", "10.0.0.9", "--line", "SM13",
        "--value", NEW_SN, "--dry-run"])
    assert rc == 0
    res = _capture_json(capsys)
    assert res["ok"] is True
    assert res.get("host_lock") == "degraded_dut_flock"


def test_host_lock_contention_returns_error(monkeypatch, tmp_path):
    import fcntl
    lock_file = tmp_path / "oem_clear.lock"
    monkeypatch.setenv("OEM_CLEAR_LOCK", str(lock_file))
    holder = open(lock_file, "w")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        fh, err = oc._acquire_host_lock(wait_seconds=1.0)
        assert fh is None
        assert err and "未获得锁" in err
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        holder.close()


def test_host_lock_creates_0666_file(monkeypatch, tmp_path):
    import stat as _stat
    lock_file = tmp_path / "oem_clear.lock"
    monkeypatch.setenv("OEM_CLEAR_LOCK", str(lock_file))
    fh, err = oc._acquire_host_lock(wait_seconds=1.0)
    assert fh is not None and err == ""
    try:
        mode = _stat.S_IMODE(lock_file.stat().st_mode)
        assert mode & 0o666 == 0o666
    finally:
        fh.close()


# ---------------------------------------------------------------- dry-run / yes
def test_dry_run_does_not_connect(monkeypatch, capsys):
    class _Boom:
        def __init__(self):
            raise AssertionError("dry-run 不应实例化 SSHClient")

    monkeypatch.setattr(oc, "SSHClient", _Boom)
    rc = _run(monkeypatch, [
        "set-device-sn", "--ip", "10.0.0.9", "--line", "SM13",
        "--value", NEW_SN, "--dry-run"])
    assert rc == 0
    res = _capture_json(capsys)
    assert res["ok"] is True and res["dry_run"] is True
    assert res["offset"] == "0x020" and res["length"] == 32
    assert res["value"] == NEW_SN


def test_requires_yes_for_write(monkeypatch, capsys):
    calls = {"n": 0}

    def _no_connect(*a, **k):
        calls["n"] += 1
        raise AssertionError("未加 --yes 不应连接")

    monkeypatch.setattr(oc, "SSHClient", _no_connect)
    rc = _run(monkeypatch, [
        "set-device-sn", "--ip", "10.0.0.9", "--line", "SE13",
        "--value", NEW_SN])
    assert rc == 2
    res = _capture_json(capsys)
    assert res["ok"] is False and "--yes" in res["error"]
    assert calls["n"] == 0


# ---------------------------------------------------------------- 正常 patch
def test_set_device_sn_patches_block_and_backs_up(fake_ssh, monkeypatch, capsys):
    dev, tmp_path = fake_ssh
    before = dev.block
    local_dir = tmp_path / "backups"
    rc = _run(monkeypatch, [
        "set-device-sn", "--ip", "10.0.0.9", "--line", "SE13",
        "--value", NEW_SN, "--yes",
        "--local-dir", str(local_dir),
        "--remote-dir", "/data/oem_backup"])
    assert rc == 0
    res = _capture_json(capsys)
    assert res["ok"] is True
    assert res["before"]["device_sn"] == INITIAL_SN
    assert res["after"]["device_sn"] == NEW_SN
    assert res["backup"]["ok"] is True
    # 设备 boot1：仅 0x20 起 32 字节变化
    assert dev.block[0x20:0x40] == NEW_SN.encode().ljust(32, b"\x00")
    assert dev.block[:0x20] == before[:0x20]
    assert dev.block[0x40:] == before[0x40:]
    # 本地 + DUT 备份均为原始 512B
    local_files = list(local_dir.glob("*.bin"))
    assert len(local_files) == 1
    assert local_files[0].read_bytes() == before
    assert res["backup"]["remote"] in dev.fs
    assert dev.fs[res["backup"]["remote"]] == before
    # 写入命令包含 force_ro 解锁/上锁 与 read_oem.sh
    writes = [c for c in dev.commands if "of=/dev/mmcblk0boot1" in c]
    assert writes
    assert "force_ro" in writes[0]


# ---------------------------------------------------------------- 备份失败
def test_backup_failure_exits_without_write(fake_ssh, monkeypatch, capsys):
    dev, tmp_path = fake_ssh
    dev.fail_backup = True
    before = dev.block
    rc = _run(monkeypatch, [
        "set-device-sn", "--ip", "10.0.0.9", "--line", "SM13",
        "--value", NEW_SN, "--yes",
        "--local-dir", str(tmp_path / "backups"),
        "--remote-dir", "/data/oem_backup"])
    assert rc == 4
    res = _capture_json(capsys)
    assert res["ok"] is False
    assert "备份失败" in res["error"]
    assert dev.block == before
    assert not any("of=/dev/mmcblk0boot1" in c for c in dev.commands)


# ---------------------------------------------------------------- 回读不一致自动 restore
def test_readback_mismatch_auto_restores_backup(fake_ssh, monkeypatch, capsys):
    dev, tmp_path = fake_ssh
    before = dev.block
    # 第一次写入后，read_oem.sh 仍回读旧 DEVICE_SN（模拟写入未生效/校验失败）
    dev.readback_override = before
    rc = _run(monkeypatch, [
        "set-device-sn", "--ip", "10.0.0.9", "--line", "SE13",
        "--value", NEW_SN, "--yes",
        "--local-dir", str(tmp_path / "backups"),
        "--remote-dir", "/data/oem_backup"])
    assert rc == 6
    res = _capture_json(capsys)
    assert res["ok"] is False
    assert res["restored"] is True
    assert "自动 restore" in res["error"]
    # 两次写 boot1：首次 patch + 自动 restore 原备份
    writes = [c for c in dev.commands if "of=/dev/mmcblk0boot1" in c]
    assert len(writes) == 2
    assert dev.block == before
