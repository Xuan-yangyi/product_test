"""Only run extracted, read-only parsing/preflight functions on synthetic fixtures."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


DATA = Path(__file__).resolve().parents[2] / "data"
pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="Bash is required")


@pytest.mark.parametrize("tool", ["xxd", "od"])
@pytest.mark.parametrize("valid", [True, False])
def test_edid_base_block(tool, valid, tmp_path):
    if not shutil.which(tool):
        pytest.skip(f"{tool} unavailable")
    source = (DATA / "SE13_test_files/test_hdmi_resolution.sh").read_text()
    function = source[source.index("test_edid() {"):source.index("test_current_mode() {")]
    fixture = tmp_path / "display data"
    fixture.mkdir()
    block = bytearray(128)
    block[:12] = bytes.fromhex("00ffffffffffff0004433412")
    block[17] = 34
    block[127] = (-sum(block) + int(not valid)) % 256
    (fixture / "edid").write_bytes(block)
    # Exercise each available decoder independently.
    for name in (tool, "wc", "tr"):
        (tmp_path / name).symlink_to(shutil.which(name))
    script = """
set -o pipefail
log_info() { echo "$*"; }
log_pass() { echo "$*"; }
log_warn() { echo "$*"; }
add_result() { echo "$*"; }
""" + function + "\ntest_edid"
    result = subprocess.run([shutil.which("bash"), "-c", script], text=True, capture_output=True,
                            env={"HDMI_SYSFS": str(fixture), "PATH": str(tmp_path)}, timeout=5)
    assert result.returncode == 0, result.stderr
    assert "厂商: ABC" in result.stdout
    assert "产品代码: 0x1234" in result.stdout and "制造年份: 2024" in result.stdout
    assert ("EDID PASS" if valid else "EDID WARN") in result.stdout


@pytest.mark.parametrize("relative,kind", [
    ("SE9_test_files/test_drive.sh", "0"), ("SE9_test_files/test_usb.sh", "1"),
    ("EVB_test_files/test_sata_drive.sh", "0"), ("EVB_test_files/test_usb.sh", "1"),
    ("EVB_test_files/test_nvme_drive.sh", None),
])
def test_disk_preflight_requires_exact_device_count(relative, kind, tmp_path):
    source = (DATA / relative).read_text()
    # Never invoke a complete disk test. Supply only a list of fake names and removable flags.
    preflight = source[:source.index('echo "Current device:')]
    preflight = preflight[:preflight.rindex("for device in")]
    assert not any(token in preflight for token in ("sudo ", "mount ", "mkfs", "fdisk"))
    names = "sda sdb" if kind else "nvme0 nvme1"
    mock = 'ls() { printf "%s\\n" $NAMES; }\ncat() { echo "$FLAG"; }\n'
    script = mock + preflight + '\nprintf "%s\\n" "${all_disk[@]}"'

    def run(count, flag=kind):
        return subprocess.run(["bash", "-c", script, "test", str(count)], text=True,
                              env={**os.environ, "NAMES": names, "FLAG": flag or ""},
                              capture_output=True, cwd=tmp_path, timeout=3)

    assert run(1).returncode != 0
    assert run(2).stdout.splitlines()[-2:] == names.split()
    if kind is not None:
        assert run(2, "").returncode != 0


@pytest.mark.parametrize("disk,partitions", [
    ("/dev/mmcblk2", ["/dev/mmcblk2p1", "/dev/mmcblk2p12"]),
    ("/dev/sda", ["/dev/sda1", "/dev/sda12"]),
])
def test_partition_filter_selects_only_the_given_disk(disk, partitions):
    source = (DATA / "EVB_test_files/test_sdcard.sh").read_text()
    selector = next(line for line in source.splitlines() if line.startswith("mapfile -t all_part "))
    assert "fdisk -l " in selector and "sudo " not in selector
    names = [disk, "/dev/mmcblk20p1", "/dev/sdaa1", *partitions]
    script = 'fdisk() { cat; }\n' + selector + '\nprintf "%s\\n" "${all_part[@]}"'
    result = subprocess.run(["bash", "-c", script], text=True, input="\n".join(names),
                            env={**os.environ, "addr": disk}, capture_output=True, timeout=3)
    assert result.stdout.splitlines() == partitions
