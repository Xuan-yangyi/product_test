"""老化日志增量读取/包版本解析单元测试。"""
import io
import tarfile
from pathlib import Path

from backend.services.config_service import (
    aging_package_version,
    consume_complete_log_lines,
)


def test_consume_partial_line_waits_for_next_chunk():
    lines, consumed, partial = consume_complete_log_lines("", "Aging: 2s Temp: 36.4")
    assert lines == []
    assert consumed == 0
    assert partial == "Aging: 2s Temp: 36.4"

    lines, consumed, partial = consume_complete_log_lines(
        partial, "°C\rAging: 4s Temp: 37.2°C\r")
    assert lines == ["Aging: 2s Temp: 36.4°C", "Aging: 4s Temp: 37.2°C"]
    assert consumed == len("Aging: 2s Temp: 36.4°C\rAging: 4s Temp: 37.2°C\r".encode())
    assert partial == ""


def test_consume_empty_lines_advances_without_emitting():
    lines, consumed, partial = consume_complete_log_lines("", "a\n\n\r\nb\n")
    assert lines == ["a", "b"]
    assert consumed == len(b"a\n\n\r\nb\n")
    assert partial == ""


def test_consume_keeps_last_half_line_and_crlf():
    lines, consumed, partial = consume_complete_log_lines("", "a\r\nb\r\nhalf")
    assert lines == ["a", "b"]
    assert consumed == len(b"a\r\nb\r\n")
    assert partial == "half"


def test_aging_package_version_reads_tar_member(tmp_path):
    pkg = tmp_path / "cv84x6_soc_aging.tgz"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = b"\n20261009-104241\n"
        info = tarfile.TarInfo("cv84x6_soc_aging/version")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    pkg.write_bytes(buf.getvalue())
    assert aging_package_version(str(pkg)) == "20261009-104241"
    # 不能从 cv84x6 文件名误匹配成 v84
    assert aging_package_version(str(tmp_path / "cv84x6_soc_aging.tgz")) == "20261009-104241"


def test_aging_package_version_does_not_match_cv84x6(tmp_path):
    pkg = tmp_path / "cv84x6_soc_aging.tgz"
    pkg.write_bytes(b"no-version")
    assert aging_package_version(str(pkg)) == "unknown"
