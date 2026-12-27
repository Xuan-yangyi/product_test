"""Exercise the transport adapter using in-memory channels only."""
import threading
from unittest.mock import Mock

import pytest

from backend.engine.ssh_client import SSHClient


class Channel:
    def __init__(self, hang=False):
        self.out = bytearray("产测".encode() * 400000)
        self.err = bytearray(b"warning\n" * 10000)
        self.status_event = threading.Event()
        self.hang = hang
        self.closed = False

    def settimeout(self, timeout):
        self.timeout = timeout

    def close(self):
        self.closed = True

    def recv_ready(self):
        return bool(self.out)

    def recv_stderr_ready(self):
        return bool(self.err)

    def recv(self, n):
        return self._read(self.out, n)

    def recv_stderr(self, n):
        return self._read(self.err, n)

    def _read(self, buffer, n):
        chunk = buffer[:n]
        del buffer[:n]
        # A full receive window blocks exit until both streams have been consumed.
        if not self.out and not self.err and not self.hang:
            self.status_event.set()
        return bytes(chunk)

    def exit_status_ready(self):
        return self.status_event.is_set()

    def recv_exit_status(self):
        assert self.exit_status_ready(), "blocking exit wait before output was drained"
        return 7


@pytest.fixture
def transport():
    client = SSHClient()
    client._client = Mock()
    channel = Channel()
    client._client.exec_command.return_value = (Mock(), Mock(channel=channel), Mock())
    return client, channel


@pytest.mark.parametrize("raw", [True, False])
def test_command_drains_both_streams_before_waiting_for_exit(transport, raw):
    client, channel = transport
    expected = bytes(channel.out)
    errors = channel.err.decode()
    result = client.exec_cmd("fixture", timeout=0.5, raw_stdout=raw)
    assert result[2] == 7
    assert result[:2] == (expected if raw else expected.decode(), errors)


@pytest.mark.parametrize("hang", [True, False])
def test_pipe_wait_is_bounded_and_preserves_output(transport, tmp_path, hang):
    client, channel = transport
    channel.hang = hang
    path = tmp_path / "fixture"
    path.write_bytes(b"sample")
    out, err, code = client.pipe_file_to_cmd(str(path), "fixture", timeout=0.5)
    if hang:
        assert code == -1 and "超时" in err and channel.closed
    else:
        assert code == 7 and len(out) == 800000 and err.endswith("warning\n")


def test_file_transfer_has_an_io_timeout_and_close_releases_transport(transport):
    client, _ = transport
    connection = client._client
    sftp = client.open_sftp()
    sftp.get_channel.return_value.settimeout.assert_called_once()
    sftp.close.side_effect = OSError("connection lost")
    client.close()
    connection.close.assert_called_once()
    assert not client.is_connected
