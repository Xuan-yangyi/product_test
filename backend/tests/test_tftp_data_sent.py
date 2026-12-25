"""TFTP DATA 发送计数：error 时能区分“未发出 DATA”和“DATA 已发出但 ACK 丢失”。"""
import socket
import threading

from backend.services.production import tftp_server


class _FakeSock:
    def __init__(self):
        self.sent = []

    def sendto(self, pkt, addr):
        self.sent.append(pkt)

    def recvfrom(self, n):
        raise socket.timeout()


def test_send_window_counts_real_data_sent(monkeypatch):
    monkeypatch.setattr(tftp_server, "ACK_TIMEOUT", 0.0)
    monkeypatch.setattr(tftp_server, "MAX_RETRY", 2)
    srv = object.__new__(tftp_server.TFTPServer)
    srv._lock = threading.Lock()
    xfer = {"data_sent": 0}
    sock = _FakeSock()

    ok = srv._send_window(sock, ("192.0.2.1", 69),
                          [(1, b"x" * 512)], 1, xfer=xfer)

    assert ok is False
    # 重试 2 次，每次真实发出 512B；sent/ACK 计数仍为 0
    assert xfer["data_sent"] == 1024
    assert xfer.get("sent", 0) == 0
    assert len(sock.sent) == 2
