"""TFTP 升级逻辑对齐测试：文件清单、OEM 文件名、双实例、多工单进度。"""
import time

from backend.services.production.flow_manager import (
    expected_flow_tftp_files, flow_tftp_peer_ip,
)
from backend.services.production.tftp_server import TFTPServer


def test_expected_flow_files_manual_adds_boot_scr(tmp_path):
    root = tmp_path / "pkg"
    root.mkdir()
    (root / "boot_fip.cmd").write_text(
        "tftp ${ramdisk_addr_r} fip.bin\n", encoding="utf-8")
    (root / "boot.scr").write_bytes(b"script")
    files = expected_flow_tftp_files(root, "oem_10_0_0_5.bin", False, "pkg")
    assert "oem_10_0_0_5.bin" in files
    assert "fip.bin" in files
    assert "boot.scr" in files


def test_expected_flow_files_auto_does_not_count_boot_scr(tmp_path):
    root = tmp_path / "pkg"
    root.mkdir()
    (root / "boot_fip.cmd").write_text(
        "tftp ${ramdisk_addr_r} fip.bin\n", encoding="utf-8")
    (root / "boot.scr").write_bytes(b"script")
    files = expected_flow_tftp_files(root, "oem_10_0_0_5.bin", True, "pkg")
    assert "boot.scr" not in files
    assert files == ["fip.bin", "oem_10_0_0_5.bin"]


def test_flow_tftp_peer_ip_prefers_uboot_ip():
    assert flow_tftp_peer_ip({"uboot_ip": "192.168.150.4",
                              "device_ip": "10.80.40.150"}) == "192.168.150.4"
    assert flow_tftp_peer_ip({"device_ip": "10.80.40.150"}) == "10.80.40.150"


def test_tftp_second_instance_cannot_bind(tmp_path):
    first = TFTPServer(root=tmp_path, bind="127.0.0.1", port=0)
    try:
        assert first.start()
        port = first._sock.getsockname()[1]
        second = TFTPServer(root=tmp_path, bind="127.0.0.1", port=port)
        assert not second.start()
        assert "失败" in second.status()["error"]
        second.stop()
    finally:
        first.stop()


def test_tftp_status_uses_each_flow_expected_files(mocker):
    from backend.api import production_api

    class FakeTftp:
        def status(self):
            return {
                "running": True, "bind": "0.0.0.0", "port": 69, "root": "/data/tftp",
                "error": "", "max_concurrent": 32,
                "transfers": [
                    {"peer": "10.0.0.1:1000", "file": "fip.bin",
                     "size": 10, "sent": 10, "started": time.time()},
                    {"peer": "10.0.0.2:1000", "file": "fip.bin",
                     "size": 10, "sent": 1, "started": time.time()},
                ],
                "completed": {"10.0.0.1": ["oem_10_0_0_1.bin", "fip.bin"],
                              "10.0.0.2": []},
            }

    class FakeFlows:
        def list(self, limit=50):
            return [
                {"status": "running", "station_id": "10.0.0.1",
                 "params": {"device_ip": "10.0.0.1"},
                 "tftp_expected": ["oem_10_0_0_1.bin", "fip.bin"]},
                {"status": "running", "station_id": "10.0.0.2",
                 "params": {"device_ip": "10.0.0.2"},
                 "tftp_expected": ["oem_10_0_0_2.bin", "a.bin", "b.bin"]},
            ]

    class FakeTasks:
        def list(self):
            return []

    mocker.patch("backend.services.production.tftp_server.get_tftp_server",
                 return_value=FakeTftp())
    mocker.patch.object(production_api, "get_flow_manager", return_value=FakeFlows())
    mocker.patch.object(production_api, "get_station_task_manager",
                        return_value=FakeTasks())
    mocker.patch.object(production_api.station_config, "load",
                        return_value={"stations": []})

    out = production_api.tftp_status()
    by_ip = {s["peer_ip"]: s for s in out["stations"]}
    assert by_ip["10.0.0.1"]["files_total"] == 2
    assert by_ip["10.0.0.1"]["files_done"] == 2
    assert by_ip["10.0.0.2"]["files_total"] == 3
    assert by_ip["10.0.0.2"]["files_done"] == 0


def test_tftp_selftest_with_specific_bind(tmp_path):
    from backend.services.production.flow_manager import FlowManager

    root = tmp_path / "root"
    root.mkdir()
    (root / "oem_10_0_0_5.bin").write_bytes(b"\x00" * 512)
    (root / "boot.scr").write_bytes(b"script")
    srv = TFTPServer(root=root, bind="127.0.0.1", port=0)
    try:
        assert srv.start()
        port = srv._sock.getsockname()[1]
        fm = object.__new__(FlowManager)
        fm._log = lambda *a, **k: None
        flow = {"oem_file": "oem_10_0_0_5.bin"}
        # bind 不是 0.0.0.0 时也必须能自检，而不是硬连 127.0.0.1:69
        fm._tftp_selftest(flow, {"bind": "127.0.0.1", "port": port},
                          "pkg", True)
    finally:
        srv.stop()


def test_manual_sequence_uses_oem_merge_for_se13():
    from backend.services.production.flow_manager import adapt_oem_write_sequence
    seq = [
        "tftp ${ramdisk_addr_r} ${oem_file}",
        "cvi_oem_write ${ramdisk_addr_r} 0x200",
        "cvi_oem_write 0x10000000 0x200 0x0",
    ]
    out = adapt_oem_write_sequence(seq, "SE13")
    assert out[1] == "cvi_oem_merge ${ramdisk_addr_r} 0x200 0"
    assert out[2] == "cvi_oem_merge 0x10000000 0x200 0"
    assert adapt_oem_write_sequence(seq, "SM13") == seq


def test_tftp_peer_root_routing(tmp_path):
    from backend.services.production.tftp_server import TFTPServer

    default = tmp_path / "default"
    se13 = tmp_path / "SE13"
    sm13 = tmp_path / "SM13"
    pkg = tmp_path / "pkg"
    for d in (default, se13, sm13, pkg):
        d.mkdir()
    (default / "oem_default.bin").write_bytes(b"d")
    # 共享目录误放了别的工位 OEM：映射客户端不能通过回退拿到
    (default / "oem_192_168_66_83.bin").write_bytes(b"x")
    (se13 / "oem_192_168_66_82.bin").write_bytes(b"s")
    (sm13 / "oem_192_168_66_83.bin").write_bytes(b"m")
    (pkg / "boot.scr").write_bytes(b"boot")

    srv = TFTPServer(root=default)
    srv.set_extra_root(pkg)
    srv.set_peer_roots({"192.168.66.82": se13, "192.168.66.83": sm13})

    assert srv._resolve("oem_192_168_66_82.bin", "192.168.66.82") == \
        se13 / "oem_192_168_66_82.bin"
    assert srv._resolve("oem_192_168_66_83.bin", "192.168.66.83") == \
        sm13 / "oem_192_168_66_83.bin"
    assert srv._resolve("oem_default.bin", "192.168.66.99") == \
        default / "oem_default.bin"
    # 映射客户端只能拿自己的 OEM，不能回退共享目录取别家 OEM
    assert srv._resolve("oem_192_168_66_83.bin", "192.168.66.82") is None
    # 严格映射：产品目录没有的 boot 文件也不再回退共享/固件包
    assert srv._resolve("boot.scr", "192.168.66.82") is None
    # 未映射客户端仍走共享 root + 固件包
    assert srv._resolve("boot.scr", "192.168.66.99") == pkg / "boot.scr"


def test_load_peer_roots_from_config(tmp_path):
    from backend.services.production.flow_manager import load_peer_roots
    cfg = {"tftp": {"peer_roots": [
        {"ip": "192.168.66.82", "root": str(tmp_path / "SE13"), "enabled": True},
        {"ip": "192.168.66.83", "root": str(tmp_path / "SM13"), "enabled": False},
        {"ip": "bad-ip", "root": str(tmp_path / "bad"), "enabled": True},
    ]}}
    mapping = load_peer_roots(cfg)
    assert list(mapping) == ["192.168.66.82"]
    assert (tmp_path / "SE13").is_dir()


def test_sync_tftp_root_links_package_but_keeps_dynamic_files(tmp_path):
    from backend.services.production.tftp_server import sync_tftp_root

    pkg = tmp_path / "pkg"
    root = tmp_path / "SE13"
    pkg.mkdir()
    root.mkdir()
    (pkg / "boot.scr").write_bytes(b"boot")
    (pkg / "fip.bin").write_bytes(b"fip")
    (pkg / "config.txt").write_bytes(b"pkg-config")
    (pkg / "oem_1.2.3.4.bin").write_bytes(b"pkg-oem")
    (root / "config.txt").write_bytes(b"product-config")
    (root / "oem_1.2.3.4.bin").write_bytes(b"product-oem")

    n = sync_tftp_root(root, pkg)

    assert n == 2
    assert (root / "boot.scr").read_bytes() == b"boot"
    assert (root / "fip.bin").read_bytes() == b"fip"
    # 动态文件不被固件包覆盖
    assert (root / "config.txt").read_bytes() == b"product-config"
    assert (root / "oem_1.2.3.4.bin").read_bytes() == b"product-oem"
    # 同文件系统优先硬链接
    assert (root / "boot.scr").stat().st_ino == (pkg / "boot.scr").stat().st_ino
